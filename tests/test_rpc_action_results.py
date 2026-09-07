import pytest

from adapters.chain.evm.rpcClient import rpcClient
from app.ports.rpc_models import (
    ApproveDepositTokenExecutionResult,
    DepositToBinanceExecutionResult,
)


class _TransferApproveFunctions:
    def __init__(self, calls):
        self.calls = calls

    def transfer(self, address, amount):
        self.calls.append(("transfer", address, amount))
        return ("transfer", address, amount)

    def approve(self, address, amount):
        self.calls.append(("approve", address, amount))
        return ("approve", address, amount)


class _Contract:
    def __init__(self, calls):
        self.functions = _TransferApproveFunctions(calls)


def _make_rpc_for_wallet_transfer():
    rpc = rpcClient.__new__(rpcClient)
    rpc.deposit_token_name = "USDT"
    rpc.paired_token_name = "THE"
    rpc.deposit_token_decimals = 18
    rpc.paired_token_decimals = 18
    rpc.DEPOSIT_ADDRESS = "0xdeposit"
    rpc.vault_address = "0x" + "12" * 20
    rpc.last_price = 2.0

    calls = []
    rpc.deposit_token_contract = _Contract(calls)
    rpc.paired_token_contract = _Contract(calls)
    rpc._build_sign_send = lambda _: {"status": 1}
    rpc.is_wrapped_native_paired_token = lambda: False
    return rpc, calls


def test_execute_deposit_to_binance_returns_typed_send_result_for_deposit():
    rpc, calls = _make_rpc_for_wallet_transfer()
    rpc.get_balance = lambda asset: 5 * 10**18 if asset == "deposit" else 0

    result = rpc.execute_deposit_to_binance("deposit")

    assert isinstance(result, DepositToBinanceExecutionResult)
    assert result.action == "send"
    assert result.submitted is True
    assert result.amount_with_decimals == 5 * 10**18
    assert calls[-1] == ("transfer", "0xdeposit", 5 * 10**18)


def test_execute_deposit_to_binance_returns_typed_skip_result_below_threshold():
    rpc, calls = _make_rpc_for_wallet_transfer()
    rpc.get_balance = lambda asset: 1 * 10**18 if asset == "deposit" else 0

    result = rpc.execute_deposit_to_binance("deposit")

    assert isinstance(result, DepositToBinanceExecutionResult)
    assert result.action == "skip"
    assert result.reason == "below_min_notional"
    assert result.submitted is False
    assert calls == []


def test_execute_deposit_to_binance_paired_uses_fresh_price_not_stale_cache():
    rpc, calls = _make_rpc_for_wallet_transfer()
    rpc.last_price = 0.0
    price_calls = {"count": 0}

    def _fresh_price():
        price_calls["count"] += 1
        return 2.0

    rpc.get_price = _fresh_price
    rpc.get_balance = lambda asset: 3 * 10**18 if asset == "paired" else 0

    result = rpc.execute_deposit_to_binance("paired")

    assert isinstance(result, DepositToBinanceExecutionResult)
    assert result.action == "send"
    assert result.reason == "ok"
    assert result.submitted is True
    assert result.amount_with_decimals == 3 * 10**18
    assert result.notional_in_deposit == pytest.approx(6.0)
    assert price_calls["count"] == 1
    assert calls[-1] == ("transfer", "0xdeposit", 3 * 10**18)


def test_transferable_native_paired_balance_matches_transfer_reserve_policy():
    rpc, _ = _make_rpc_for_wallet_transfer()
    rpc.is_wrapped_native_paired_token = lambda: True
    rpc.get_native_gas_balance = lambda: 110 * 10**18

    amount = rpc.get_transferable_native_paired_balance(0.03)

    assert amount == pytest.approx(10.0)


def test_execute_deposit_to_binance_non_stable_requires_deposit_price_usd():
    rpc, calls = _make_rpc_for_wallet_transfer()
    rpc.deposit_token_name = "ETH"
    rpc.get_balance = lambda asset: 1 * 10**18 if asset == "deposit" else 0

    with pytest.raises(ValueError, match="deposit_token_price_usd required"):
        rpc.execute_deposit_to_binance("deposit")

    assert calls == []


def test_execute_deposit_to_binance_non_stable_pair_uses_usd_threshold_conversion():
    rpc, calls = _make_rpc_for_wallet_transfer()
    rpc.deposit_token_name = "ETH"
    rpc.get_price = lambda: 0.0002
    rpc.get_balance = lambda asset: 6 * 10**18 if asset == "paired" else 0

    result = rpc.execute_deposit_to_binance("paired", deposit_token_price_usd=2000.0)

    assert isinstance(result, DepositToBinanceExecutionResult)
    assert result.action == "send"
    assert result.submitted is True
    assert result.amount_with_decimals == 6 * 10**18
    assert calls[-1] == ("transfer", "0xdeposit", 6 * 10**18)


def test_execute_deposit_to_binance_non_stable_deposit_uses_usd_threshold_conversion():
    rpc, calls = _make_rpc_for_wallet_transfer()
    rpc.deposit_token_name = "ETH"
    rpc.get_balance = lambda asset: int(0.0005 * 10**18) if asset == "deposit" else 0

    result = rpc.execute_deposit_to_binance("deposit", deposit_token_price_usd=2000.0)

    assert isinstance(result, DepositToBinanceExecutionResult)
    assert result.action == "skip"
    assert result.reason == "below_min_notional"
    assert result.submitted is False
    assert calls == []


def test_approve_deposit_token_returns_typed_result():
    rpc, calls = _make_rpc_for_wallet_transfer()

    result = rpc.approve_deposit_token(amount=3 * 10**18)

    assert isinstance(result, ApproveDepositTokenExecutionResult)
    assert result.action == "approve"
    assert result.submitted is True
    assert result.amount_with_decimals == 3 * 10**18
    assert calls[-1] == ("approve", "0x" + "12" * 20, 3 * 10**18)
