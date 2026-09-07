import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from web3.exceptions import TransactionNotFound
from adapters.persistence.action_guard import FileActionGuard
from app.ports.action_guard import ActionBlockedError

from adapters.chain.evm.tx_sender import EvmTxSender


class _Signed:
    def __init__(self, hash_val):
        self.raw_transaction = b"raw"
        self.hash = hash_val


class _FuncTx:
    def __init__(self, *, gas=100_000, side_effects=None):
        self.gas = gas
        self.side_effects = list(side_effects or [])
        self.calls = []

    def build_transaction(self, tx_dict):
        self.calls.append(dict(tx_dict))
        if self.side_effects:
            outcome = self.side_effects.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return {**tx_dict, "gas": outcome}
        return {**tx_dict, "gas": self.gas}


def _make_sender(w3, *, time_fn=None, sleep_fn=None):
    return EvmTxSender(
        w3=w3,
        private_key="0x" + "ab" * 32,
        sender_address="0x" + "11" * 20,
        chain_id=1,
        time_fn=time_fn if time_fn is not None else time.time,
        sleep_fn=sleep_fn if sleep_fn is not None else time.sleep,
    )


def test_send_with_nonce_retry_returns_signed_hash_for_already_known():
    w3 = MagicMock()
    signed = _Signed(hash_val=b"\xaa" * 32)
    w3.eth.account.sign_transaction.return_value = signed
    w3.eth.send_raw_transaction.side_effect = Exception("transaction already known")
    sender = _make_sender(w3)

    tx = {"nonce": 5, "gas": 100000}
    result = sender.send_with_nonce_retry(tx)

    assert result == signed.hash
    assert w3.eth.send_raw_transaction.call_count == 1


@pytest.mark.parametrize("lookup_error", [TimeoutError("lookup timeout"), TransactionNotFound("not visible")])
def test_nonce_error_with_unconfirmed_lookup_cannot_duplicate_an_external_effect(lookup_error):
    w3 = MagicMock()
    signed = _Signed(hash_val=b"\xab" * 32)
    w3.eth.account.sign_transaction.return_value = signed
    effects = []

    def broadcast(_raw):
        effects.append("deposit")  # Broadcast succeeded before its response was lost.
        if len(effects) == 1:
            raise ValueError("nonce too low")
        return b"\xcd" * 32

    w3.eth.send_raw_transaction.side_effect = broadcast
    w3.eth.get_transaction.side_effect = lookup_error
    w3.eth.get_transaction_count.return_value = 6
    sender = _make_sender(w3, sleep_fn=lambda _: None)
    tx = {"nonce": 5, "gas": 100000}

    with pytest.raises(RuntimeError, match="unresolved") as error:
        sender.send_with_nonce_retry(tx)

    assert signed.hash.hex() in str(error.value)
    assert effects == ["deposit"]
    assert tx["nonce"] == 5
    w3.eth.get_transaction_count.assert_not_called()


def test_nonce_lookup_without_transaction_cannot_be_treated_as_confirmation():
    w3 = MagicMock()
    w3.eth.account.sign_transaction.return_value = _Signed(hash_val=b"\xab" * 32)
    w3.eth.send_raw_transaction.side_effect = ValueError("nonce too low")
    w3.eth.get_transaction.return_value = None
    sender = _make_sender(w3, sleep_fn=lambda _: None)

    with pytest.raises(RuntimeError, match="unresolved"):
        sender.send_with_nonce_retry({"nonce": 5, "gas": 100000})

    w3.eth.send_raw_transaction.assert_called_once()
    w3.eth.get_transaction_count.assert_not_called()


def test_build_sign_send_happy_path_sets_gas_multiplier():
    w3 = MagicMock()
    signed = _Signed(hash_val=b"\xbb" * 32)
    w3.eth.account.sign_transaction.return_value = signed
    w3.eth.send_raw_transaction.return_value = signed.hash
    w3.eth.get_transaction_receipt.return_value = SimpleNamespace(blockNumber=123, status=1, transactionHash=signed.hash)
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = None
    w3.eth.gas_price = 77
    sender = _make_sender(w3)
    func_tx = _FuncTx()

    receipt = sender.build_sign_send(func_tx)

    assert receipt.status == 1
    tx_sent = w3.eth.account.sign_transaction.call_args[0][0]
    assert tx_sent["nonce"] == 9
    assert tx_sent["gasPrice"] == 77
    assert tx_sent["gas"] == 150_000
    assert len(func_tx.calls) == 1
    w3.eth.estimate_gas.assert_not_called()


def test_build_sign_send_uses_fallback_gas_on_non_revert_estimation_error():
    w3 = MagicMock()
    signed = _Signed(hash_val=b"\xdd" * 32)
    w3.eth.account.sign_transaction.return_value = signed
    w3.eth.send_raw_transaction.return_value = signed.hash
    w3.eth.get_transaction_receipt.return_value = SimpleNamespace(blockNumber=123, status=1, transactionHash=signed.hash)
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = 1
    sender = _make_sender(w3)
    func_tx = _FuncTx(side_effects=[Exception("rpc timeout")])

    sender.build_sign_send(func_tx)

    tx_sent = w3.eth.account.sign_transaction.call_args[0][0]
    assert tx_sent["gas"] == 900_000
    assert func_tx.calls[-1]["gas"] == 900_000
    w3.eth.estimate_gas.assert_not_called()


def test_build_sign_send_raises_when_estimation_reverts():
    w3 = MagicMock()
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = 1
    sender = _make_sender(w3)
    func_tx = _FuncTx(side_effects=[Exception("execution reverted: bad")])

    with pytest.raises(Exception, match="execution reverted"):
        sender.build_sign_send(func_tx)

    w3.eth.send_raw_transaction.assert_not_called()


def test_build_sign_send_retries_panic_0x11_and_then_succeeds():
    w3 = MagicMock()
    signed = _Signed(hash_val=b"\x12" * 32)
    w3.eth.account.sign_transaction.return_value = signed
    w3.eth.send_raw_transaction.return_value = signed.hash
    w3.eth.get_transaction_receipt.return_value = SimpleNamespace(blockNumber=123, status=1, transactionHash=signed.hash)
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = 1
    func_tx = _FuncTx(
        side_effects=[Exception(
            "('Panic error 0x11: Arithmetic operation results in underflow or overflow.', "
            "'0x4e487b710000000000000000000000000000000000000000000000000000000000000011')"
        ),
        100_000,
    ])
    sleep_mock = MagicMock()
    sender = _make_sender(w3, sleep_fn=sleep_mock)

    receipt = sender.build_sign_send(func_tx)

    assert receipt.status == 1
    assert len(func_tx.calls) == 2
    w3.eth.estimate_gas.assert_not_called()
    sleep_mock.assert_called_once_with(1.0)
    w3.eth.send_raw_transaction.assert_called_once()


def test_build_sign_send_raises_after_panic_0x11_retries_without_send():
    w3 = MagicMock()
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = 1
    func_tx = _FuncTx(side_effects=[Exception(
        "Panic error 0x11: Arithmetic operation results in underflow or overflow."
    )] * 3)
    sleep_mock = MagicMock()
    sender = _make_sender(w3, sleep_fn=sleep_mock)

    with pytest.raises(Exception, match="Panic error 0x11"):
        sender.build_sign_send(func_tx)

    assert len(func_tx.calls) == 3
    w3.eth.estimate_gas.assert_not_called()
    assert sleep_mock.call_count == 2
    w3.eth.send_raw_transaction.assert_not_called()


def test_wait_for_inclusion_times_out():
    w3 = MagicMock()
    w3.eth.get_transaction_receipt.return_value = None

    clock = {"now": 0.0, "sleeps": 0}

    def _time():
        return clock["now"]

    def _sleep(sec):
        clock["sleeps"] += 1
        clock["now"] += sec

    sender = _make_sender(w3, time_fn=_time, sleep_fn=_sleep)

    with pytest.raises(TimeoutError):
        sender.wait_for_inclusion(b"\x01" * 32, timeout=3, poll=1)

    assert clock["sleeps"] == 3


def test_wait_for_inclusion_uses_fast_initial_polling():
    w3 = MagicMock()
    receipt = SimpleNamespace(blockNumber=1)
    w3.eth.get_transaction_receipt.side_effect = [None, receipt]
    clock = {"now": 0.0}
    sleeps = []

    def _sleep(seconds):
        sleeps.append(seconds)
        clock["now"] += seconds

    sender = _make_sender(
        w3,
        time_fn=lambda: clock["now"],
        sleep_fn=_sleep,
    )

    assert sender.wait_for_inclusion(b"\x01" * 32) is receipt
    assert sleeps == [0.5]


def test_build_sign_send_applies_tx_overrides():
    w3 = MagicMock()
    signed = _Signed(hash_val=b"\xaa" * 32)
    w3.eth.account.sign_transaction.return_value = signed
    w3.eth.send_raw_transaction.return_value = signed.hash
    w3.eth.get_transaction_receipt.return_value = SimpleNamespace(blockNumber=123, status=1, transactionHash=signed.hash)
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = 1
    sender = _make_sender(w3)

    receipt = sender.build_sign_send(_FuncTx(gas=21_000), tx_overrides={"value": 42})

    assert receipt.status == 1
    tx_sent = w3.eth.account.sign_transaction.call_args[0][0]
    assert tx_sent["value"] == 42


@pytest.mark.parametrize("mismatch", ["broadcast_hash", "receipt_hash"])
def test_mismatched_remote_identity_leaves_original_transaction_blocked(mismatch):
    w3 = MagicMock()
    signed = _Signed(hash_val=b"\xaa" * 32)
    w3.eth.account.sign_transaction.return_value = signed
    w3.eth.send_raw_transaction.return_value = b"\xbb" * 32 if mismatch == "broadcast_hash" else signed.hash
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = 1
    w3.eth.get_transaction_receipt.return_value = SimpleNamespace(blockNumber=123, status=1, transactionHash=b"\xcc" * 32)
    sender = _make_sender(w3)
    with pytest.raises(ActionBlockedError):
        sender.build_sign_send(_FuncTx(gas=21_000))
    assert FileActionGuard.from_env().pending()["operation_id"] == "0x" + signed.hash.hex()
    with pytest.raises(ActionBlockedError):
        FileActionGuard.from_env().ensure_clear()
    w3.eth.send_raw_transaction.assert_called_once()
