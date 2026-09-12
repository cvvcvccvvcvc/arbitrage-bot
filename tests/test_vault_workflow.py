"""Real RPC facade, ABIs, signing and receipt decoding at a controlled RPC boundary.

The transport models only this vault cycle, not contract bytecode, fees or a
chain. Values/receipts are synthetic; no external service or funded key is used.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import rlp
from eth_abi import decode, encode
from eth_account import Account
from hexbytes import HexBytes
from web3 import HTTPProvider, Web3

from adapters.chain.evm.rpcClient import rpcClient
from app.services.lp_unwind_action_service import LpUnwindActionService
from app.services.lp_unwind_orchestrator import LpUnwindOrchestrator
from adapters.persistence.action_guard import FileActionGuard
from app.ports.action_guard import ActionBlockedError


ROOT = Path(__file__).resolve().parents[1]
KEY = "0x" + "01" * 32
DEPOSIT = 10 * 10**18 + 123
DEPOSIT_OUT = 4 * 10**18 + 7
PAIRED_OUT = 25_000_003
LP = 3 * 10**18 + 11


def _selector(signature):
    return Web3.keccak(text=signature)[:4]


class _VaultTransport:
    def __init__(
        self,
        config,
        *,
        token0=True,
        events=True,
        withdraw_transfers=True,
        failure=None,
    ):
        self.config = config
        self.token0 = token0
        self.events = events
        self.withdraw_transfers = withdraw_transfers
        self.failure = failure
        self.now = 0.0
        self.sent = []
        self.calls = []
        self.violations = []
        self.balances = {"deposit": 2 * DEPOSIT, "paired": 7_000_000, "lp": 0}
        self.lp_visible_at = float("inf")
        self.outputs_visible_at = float("inf")
        self.before_withdraw = None
        self.assets = {
            config.deposit_token_adress.lower(): ("deposit", 18),
            config.paired_token_adress.lower(): ("paired", 6),
            config.vault_address.lower(): ("lp", 18),
        }

    def sleep(self, seconds):
        assert seconds > 0
        self.now += seconds

    def request(self, method, params):
        self.calls.append((method, params, self.now))
        try:
            assert len(self.calls) < 1000, "Unbounded RPC activity"
            if method == "web3_clientVersion":
                result = "offline-vault-fixture"
            elif method == "eth_chainId":
                result = hex(self.config.CHAIN_ID)
            elif method == "eth_gasPrice":
                result = hex(1_000_000_000)
            elif method == "eth_getTransactionCount":
                assert params == [self.config.MY_ADDRESS, "pending"]
                if self.failure == "stale_nonce_after_confirmed_deposit" and self.sent:
                    result = hex(11)
                else:
                    result = hex(11 + len(self.sent))
            elif method == "eth_estimateGas":
                result = hex(100_000)
            elif method == "eth_call":
                result = self.read_contract(params[0])
            elif method == "eth_sendRawTransaction":
                result = self.send(HexBytes(params[0]))
                if self.failure in {"nonce_lookup_timeout", "nonce_lookup_missing"}:
                    self.sleep(2)
                    self.receipt(result)  # The node executes before returning an error.
                    return {"jsonrpc": "2.0", "id": len(self.calls), "error": {"code": -32000, "message": "nonce too low"}}
            elif method == "eth_getTransactionReceipt":
                result = self.receipt(params[0])
            elif method == "eth_getTransactionByHash":
                assert params == [self.sent[0]["hash"]]
                if self.failure == "nonce_lookup_timeout":
                    raise TimeoutError("RPC lookup unavailable")
                assert self.failure == "nonce_lookup_missing"
                result = None
            else:
                raise AssertionError(f"Unexpected RPC method: {method}")
        except AssertionError as exc:
            # The real sender catches read/estimate errors: do not lose failures.
            self.violations.append(str(exc))
            raise
        return {"jsonrpc": "2.0", "id": len(self.calls), "result": result}

    def read_contract(self, tx):
        address, data = tx["to"].lower(), HexBytes(tx["data"])
        if data[:4] == _selector("decimals()"):
            types, values = ["uint8"], [self.assets[address][1]]
        elif data[:4] == _selector("balanceOf(address)"):
            assert decode(["address"], data[4:])[0].lower() == self.config.MY_ADDRESS.lower()
            asset = self.assets[address][0]
            balance = self.balances[asset]
            if asset == "lp" and self.now < self.lp_visible_at:
                balance = 0
            elif asset != "lp" and self.before_withdraw and self.now < self.outputs_visible_at:
                balance = self.before_withdraw[asset]
            types, values = ["uint256"], [balance]
        elif address == self.config.vault_address.lower() and data[:4] == _selector("allowToken0()"):
            types, values = ["bool"], [self.token0]
        elif address == self.config.pool_id.lower() and data[:4] == _selector("globalState()"):
            types = ["uint160", "int24", "uint16", "uint16", "uint16", "uint16", "bool"]
            values = [2**96, 0, 100, 0, 0, 0, True]
        else:
            raise AssertionError(f"Unexpected contract read: {address} {data.hex()}")
        return "0x" + encode(types, values).hex()

    def send(self, raw):
        # Decode the signed wire transaction independently of the adapter's builder.
        nonce, gas_price, gas, to, value, data, v, _r, _s = rlp.decode(raw)
        assert Account.recover_transaction(raw) == self.config.MY_ADDRESS
        assert Web3.to_checksum_address(to) == self.config.vault_address
        assert (int.from_bytes(v, "big") - 35) // 2 == self.config.CHAIN_ID
        assert int.from_bytes(gas, "big") == 150_000
        assert int.from_bytes(gas_price, "big") == 1_000_000_000
        assert int.from_bytes(value, "big") == 0
        assert int.from_bytes(nonce, "big") == 11 + len(self.sent)
        if data[:4] == _selector("deposit(uint256,uint256,address)"):
            name, args = "deposit", decode(["uint256", "uint256", "address"], data[4:])
        else:
            assert data[:4] == _selector("withdraw(uint256,address)")
            name, args = "withdraw", decode(["uint256", "address"], data[4:])
        tx_hash = Web3.to_hex(Web3.keccak(raw))
        self.sent.append({
            "name": name,
            "args": args,
            "hash": tx_hash,
            "nonce": int.from_bytes(nonce, "big"),
            "at": self.now,
            "applied": False,
        })
        return tx_hash

    def receipt(self, tx_hash):
        tx = next(tx for tx in self.sent if tx["hash"] == tx_hash)
        if self.now < tx["at"] + 2:
            return None
        status = int(self.failure != tx["name"] + "_revert")
        if status and not tx["applied"]:
            if tx["name"] == "deposit":
                self.balances["deposit"] -= tx["args"][0 if self.token0 else 1]
                self.balances["lp"] = LP
                self.lp_visible_at = float("inf") if self.failure == "lp_hidden" else self.now + 6
            else:
                assert tx["args"][0] == self.balances["lp"] > 0
                self.before_withdraw = dict(self.balances)
                self.balances["lp"] = 0
                self.balances["deposit"] += DEPOSIT_OUT
                self.balances["paired"] += PAIRED_OUT
                self.outputs_visible_at = self.now + 4
            tx["applied"] = True
        if self.failure == "deposit_receipt_lost" and tx["name"] == "deposit":
            return None  # The external effect occurred; its receipt stays unavailable.
        logs = []
        if status and self.events and tx["name"] == "deposit":
            amount0, amount1 = tx["args"][:2]
            if self.failure == "deposit_event_wrong_amount":
                amount0 += 1
            shares = 0 if self.failure == "deposit_event_zero_shares" else LP
            logs = [
                self.vault_event(
                    tx_hash,
                    "Deposit",
                    shares,
                    amount0,
                    amount1,
                    tx["args"][2],
                    0,
                )
            ]
        elif status and self.events and tx["name"] == "withdraw":
            amount0, amount1 = (
                (DEPOSIT_OUT, PAIRED_OUT)
                if self.token0
                else (PAIRED_OUT, DEPOSIT_OUT)
            )
            shares = LP + 1 if self.failure == "withdraw_event_wrong_shares" else LP
            logs = [
                self.vault_event(
                    tx_hash,
                    "Withdraw",
                    shares,
                    amount0,
                    amount1,
                    tx["args"][1],
                    0,
                )
            ]
            if self.withdraw_transfers:
                logs.extend([
                    self.transfer(tx_hash, self.config.deposit_token_adress, DEPOSIT_OUT, self.config.MY_ADDRESS, 1),
                    self.transfer(tx_hash, self.config.paired_token_adress, PAIRED_OUT - 3, self.config.MY_ADDRESS, 2),
                    self.transfer(tx_hash, self.config.paired_token_adress, 3, self.config.MY_ADDRESS, 3),
                    self.transfer(tx_hash, self.config.paired_token_adress, 999, self.config.DEPOSIT_ADDRESS, 4),
                ])
        return {
            "transactionHash": tx_hash, "transactionIndex": "0x0", "blockNumber": "0x64",
            "blockHash": "0x" + "22" * 32, "from": self.config.MY_ADDRESS,
            "to": self.config.vault_address, "status": hex(status), "gasUsed": "0x10000",
            "cumulativeGasUsed": "0x10000", "logs": logs, "logsBloom": "0x" + "00" * 256,
        }

    def vault_event(self, tx_hash, name, shares, amount0, amount1, recipient, index):
        return {
            "address": self.config.vault_address,
            "transactionHash": tx_hash,
            "transactionIndex": "0x0",
            "blockNumber": "0x64",
            "blockHash": "0x" + "22" * 32,
            "logIndex": hex(index),
            "removed": False,
            "topics": [
                Web3.to_hex(Web3.keccak(text=f"{name}(address,address,uint256,uint256,uint256)")),
                "0x" + "00" * 12 + self.config.MY_ADDRESS[2:],
                "0x" + "00" * 12 + recipient[2:],
            ],
            "data": "0x" + encode(
                ["uint256", "uint256", "uint256"],
                [shares, amount0, amount1],
            ).hex(),
        }

    def transfer(self, tx_hash, token, amount, recipient, index):
        return {
            "address": token, "transactionHash": tx_hash, "transactionIndex": "0x0",
            "blockNumber": "0x64", "blockHash": "0x" + "22" * 32,
            "logIndex": hex(index), "removed": False,
            "topics": [
                Web3.to_hex(Web3.keccak(text="Transfer(address,address,uint256)")),
                "0x" + "00" * 12 + self.config.vault_address[2:],
                "0x" + "00" * 12 + recipient[2:],
            ],
            "data": "0x" + amount.to_bytes(32, "big").hex(),
        }


@pytest.fixture
def vault(monkeypatch):
    config = json.loads((ROOT / "configs/params_THEUSDC.json").read_text())
    for key in ("vault_abi_path", "token_abi_path", "pool_abi_path"):
        config[key] = str(ROOT / config[key])
    config.update(MY_ADDRESS=Account.from_key(KEY).address, SECOND_ADDRESS="", DEPOSIT_ADDRESS="0x" + "33" * 20)
    config = SimpleNamespace(**config)
    monkeypatch.setenv("PRIVATE_KEY", KEY)
    monkeypatch.setenv("BSC_RPC", "https://vault.invalid")
    transports = []

    def make(*, transport=None, **scenario):
        transport = transport or _VaultTransport(config, **scenario)
        transports.append(transport)
        monkeypatch.setattr(HTTPProvider, "make_request", lambda self, method, params: transport.request(method, params))
        monkeypatch.setattr("adapters.chain.evm.rpc_trade_executor.time.sleep", transport.sleep)
        rpc = rpcClient(config)
        rpc.tx_sender.time_fn = lambda: transport.now
        rpc.tx_sender.sleep_fn = transport.sleep
        return rpc, transport

    yield make
    for transport in transports:
        assert transport.violations == []


@pytest.mark.parametrize("token0", [True, False])
def test_vault_cycle_uses_confirmed_events_without_balance_reads(vault, token0):
    rpc, transport = vault(token0=token0, withdraw_transfers=False)
    trade_call_start = len(transport.calls)
    result = rpc.trade(DEPOSIT, with_decimal=True)

    amounts = (DEPOSIT, 0) if token0 else (0, DEPOSIT)
    assert [(tx["name"], tx["args"]) for tx in transport.sent] == [
        ("deposit", (*amounts, rpc.MY_ADDRESS.lower())),
        ("withdraw", (LP, rpc.MY_ADDRESS.lower())),
    ]
    assert result.deposit_returned == DEPOSIT_OUT
    assert result.paired_returned == PAIRED_OUT
    assert result.realized_price == pytest.approx(6 / 25.000003)
    assert result.deposit_receipt["transactionHash"].hex() == transport.sent[0]["hash"][2:]
    assert result.withdraw_receipt["status"] == 1
    assert transport.balances == {"deposit": DEPOSIT + DEPOSIT_OUT, "paired": 7_000_000 + PAIRED_OUT, "lp": 0}
    trade_calls = transport.calls[trade_call_start:]
    balance_selector = Web3.to_hex(_selector("balanceOf(address)"))
    assert not [
        call
        for method, params, _now in trade_calls
        if method == "eth_call"
        for call in [params[0]]
        if call["data"].startswith(balance_selector)
    ]
    assert transport.sent[1]["at"] == 2
    assert transport.now == 4


def test_vault_cycle_never_reuses_confirmed_nonce_when_rpc_pending_state_lags(vault):
    rpc, transport = vault(failure="stale_nonce_after_confirmed_deposit")

    result = rpc.trade(DEPOSIT, with_decimal=True)

    assert (result.deposit_returned, result.paired_returned) == (DEPOSIT_OUT, PAIRED_OUT)
    assert [tx["name"] for tx in transport.sent] == ["deposit", "withdraw"]
    assert [tx["nonce"] for tx in transport.sent] == [11, 12]


def test_vault_cycle_waits_for_balance_deltas_when_receipt_has_no_outputs(vault):
    rpc, transport = vault(events=False)
    result = rpc.trade(DEPOSIT, with_decimal=True)

    assert (result.deposit_returned, result.paired_returned) == (DEPOSIT_OUT, PAIRED_OUT)
    assert transport.now == 14
    assert [tx["name"] for tx in transport.sent] == ["deposit", "withdraw"]


def test_non_positive_deposit_event_shares_never_submit_withdraw(vault):
    rpc, transport = vault(failure="deposit_event_zero_shares")

    with pytest.raises(RuntimeError, match="non-positive shares"):
        rpc.trade(DEPOSIT, with_decimal=True)

    assert [tx["name"] for tx in transport.sent] == ["deposit"]
    assert transport.balances["lp"] == LP


def test_mismatched_deposit_event_amount_never_submits_withdraw(vault):
    rpc, transport = vault(failure="deposit_event_wrong_amount")

    with pytest.raises(RuntimeError, match="amounts do not match"):
        rpc.trade(DEPOSIT, with_decimal=True)

    assert [tx["name"] for tx in transport.sent] == ["deposit"]
    assert transport.balances["lp"] == LP


def test_mismatched_withdraw_event_shares_fail_for_inventory_recovery(vault):
    rpc, transport = vault(failure="withdraw_event_wrong_shares")

    with pytest.raises(RuntimeError, match="do not match"):
        rpc.trade(DEPOSIT, with_decimal=True)

    assert [tx["name"] for tx in transport.sent] == ["deposit", "withdraw"]
    assert transport.balances["lp"] == 0


@pytest.mark.parametrize("failure, error, deposited", [
    ("deposit_revert", "TX reverted", False),
    ("lp_hidden", "LP balance is zero", True),
    ("deposit_receipt_lost", "TX not included", True),
])
def test_deposit_failure_or_unconfirmed_state_never_submits_withdraw(vault, failure, error, deposited):
    rpc, transport = vault(failure=failure, events=failure != "lp_hidden")
    with pytest.raises((RuntimeError, TimeoutError), match=error):
        rpc.trade(DEPOSIT, with_decimal=True)

    assert [tx["name"] for tx in transport.sent] == ["deposit"]
    assert transport.balances == {
        "deposit": DEPOSIT if deposited else 2 * DEPOSIT,
        "paired": 7_000_000,
        "lp": LP if deposited else 0,
    }
    assert transport.now <= 600


def test_fresh_rpc_and_lp_recovery_after_confirmed_withdraw_revert(vault):
    rpc, transport = vault(failure="withdraw_revert")
    with pytest.raises(RuntimeError, match="TX reverted"):
        rpc.trade(DEPOSIT, with_decimal=True)
    assert transport.balances == {"deposit": DEPOSIT, "paired": 7_000_000, "lp": LP}

    transport.sleep(4)  # The independent balance-read fallback has caught up.
    transport.failure = None
    fresh_rpc, _ = vault(transport=transport)
    # This is the actual next LP-recovery owner, with persisted external balances.
    # No exchange operation belongs to this recovery step.
    exchange = object()
    recovery = LpUnwindOrchestrator(
        rpc=fresh_rpc, exchange=exchange,
        action_service=LpUnwindActionService(rpc=fresh_rpc, exchange=exchange),
        min_lp_balance_with_decimals=0,
    )
    assert recovery.run() is True
    assert recovery.run() is True  # Already unwound: no second submission.
    assert [tx["name"] for tx in transport.sent] == ["deposit", "withdraw", "withdraw"]
    assert transport.sent[-1]["args"] == (LP, fresh_rpc.MY_ADDRESS.lower())
    assert transport.balances == {"deposit": DEPOSIT + DEPOSIT_OUT, "paired": 7_000_000 + PAIRED_OUT, "lp": 0}


@pytest.mark.parametrize("failure", ["nonce_lookup_timeout", "nonce_lookup_missing"])
def test_accepted_vault_deposit_with_nonce_error_cannot_trigger_new_nonce_submission(vault, failure):
    rpc, transport = vault(failure=failure)
    with pytest.raises(RuntimeError, match="unresolved") as error:
        rpc.trade(DEPOSIT, with_decimal=True)

    assert [tx["name"] for tx in transport.sent] == ["deposit"]
    assert transport.sent[0]["hash"][2:] in str(error.value)
    assert transport.balances == {"deposit": DEPOSIT, "paired": 7_000_000, "lp": LP}
    assert len([call for call in transport.calls if call[0] == "eth_getTransactionCount"]) == 1


@pytest.mark.parametrize("failure", ["deposit_receipt_lost", "nonce_lookup_timeout", "nonce_lookup_missing"])
def test_unknown_vault_deposit_blocks_a_fresh_adapter_before_another_broadcast(vault, failure):
    rpc, transport = vault(failure=failure)
    with pytest.raises((RuntimeError, TimeoutError)):
        rpc.trade(DEPOSIT, with_decimal=True)
    pending = FileActionGuard.from_env().pending()
    assert pending["operation_id"] == transport.sent[0]["hash"]
    original_balances = dict(transport.balances)

    fresh_rpc, _ = vault(transport=transport)
    with pytest.raises(ActionBlockedError, match="Unresolved"):
        fresh_rpc.trade(DEPOSIT, with_decimal=True)
    assert [tx["name"] for tx in transport.sent] == ["deposit"]
    assert transport.balances == original_balances
