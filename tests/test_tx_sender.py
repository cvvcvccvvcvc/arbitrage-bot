import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.chain.evm.tx_sender import EvmTxSender


class _Signed:
    def __init__(self, hash_val):
        self.raw_transaction = b"raw"
        self.hash = hash_val


class _FuncTx:
    def build_transaction(self, tx_dict):
        return dict(tx_dict)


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


def test_build_sign_send_happy_path_sets_gas_multiplier():
    w3 = MagicMock()
    signed = _Signed(hash_val=b"\xbb" * 32)
    w3.eth.account.sign_transaction.return_value = signed
    w3.eth.send_raw_transaction.return_value = b"\xcc" * 32
    w3.eth.get_transaction_receipt.return_value = SimpleNamespace(blockNumber=123, status=1)
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = None
    w3.eth.gas_price = 77
    w3.eth.estimate_gas.return_value = 100_000
    sender = _make_sender(w3)

    receipt = sender.build_sign_send(_FuncTx())

    assert receipt.status == 1
    tx_sent = w3.eth.account.sign_transaction.call_args[0][0]
    assert tx_sent["nonce"] == 9
    assert tx_sent["gasPrice"] == 77
    assert tx_sent["gas"] == 150_000


def test_build_sign_send_uses_fallback_gas_on_non_revert_estimation_error():
    w3 = MagicMock()
    signed = _Signed(hash_val=b"\xdd" * 32)
    w3.eth.account.sign_transaction.return_value = signed
    w3.eth.send_raw_transaction.return_value = b"\xee" * 32
    w3.eth.get_transaction_receipt.return_value = SimpleNamespace(blockNumber=123, status=1)
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = 1
    w3.eth.estimate_gas.side_effect = Exception("rpc timeout")
    sender = _make_sender(w3)

    sender.build_sign_send(_FuncTx())

    tx_sent = w3.eth.account.sign_transaction.call_args[0][0]
    assert tx_sent["gas"] == 900_000


def test_build_sign_send_raises_when_estimation_reverts():
    w3 = MagicMock()
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = 1
    w3.eth.estimate_gas.side_effect = Exception("execution reverted: bad")
    sender = _make_sender(w3)

    with pytest.raises(Exception, match="execution reverted"):
        sender.build_sign_send(_FuncTx())

    w3.eth.send_raw_transaction.assert_not_called()


def test_build_sign_send_retries_panic_0x11_and_then_succeeds():
    w3 = MagicMock()
    signed = _Signed(hash_val=b"\x12" * 32)
    w3.eth.account.sign_transaction.return_value = signed
    w3.eth.send_raw_transaction.return_value = b"\x34" * 32
    w3.eth.get_transaction_receipt.return_value = SimpleNamespace(blockNumber=123, status=1)
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = 1
    w3.eth.estimate_gas.side_effect = [
        Exception(
            "('Panic error 0x11: Arithmetic operation results in underflow or overflow.', "
            "'0x4e487b710000000000000000000000000000000000000000000000000000000000000011')"
        ),
        100_000,
    ]
    sleep_mock = MagicMock()
    sender = _make_sender(w3, sleep_fn=sleep_mock)

    receipt = sender.build_sign_send(_FuncTx())

    assert receipt.status == 1
    assert w3.eth.estimate_gas.call_count == 2
    sleep_mock.assert_called_once_with(1.0)
    w3.eth.send_raw_transaction.assert_called_once()


def test_build_sign_send_raises_after_panic_0x11_retries_without_send():
    w3 = MagicMock()
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = 1
    w3.eth.estimate_gas.side_effect = Exception(
        "Panic error 0x11: Arithmetic operation results in underflow or overflow."
    )
    sleep_mock = MagicMock()
    sender = _make_sender(w3, sleep_fn=sleep_mock)

    with pytest.raises(Exception, match="Panic error 0x11"):
        sender.build_sign_send(_FuncTx())

    assert w3.eth.estimate_gas.call_count == 3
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


def test_build_sign_send_applies_tx_overrides():
    w3 = MagicMock()
    signed = _Signed(hash_val=b"\xaa" * 32)
    w3.eth.account.sign_transaction.return_value = signed
    w3.eth.send_raw_transaction.return_value = b"\xbb" * 32
    w3.eth.get_transaction_receipt.return_value = SimpleNamespace(blockNumber=123, status=1)
    w3.eth.get_transaction_count.return_value = 9
    w3.eth.generate_gas_price.return_value = 1
    w3.eth.estimate_gas.return_value = 21_000
    sender = _make_sender(w3)

    receipt = sender.build_sign_send(_FuncTx(), tx_overrides={"value": 42})

    assert receipt.status == 1
    tx_sent = w3.eth.account.sign_transaction.call_args[0][0]
    assert tx_sent["value"] == 42
