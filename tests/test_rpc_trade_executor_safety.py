import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.chain.evm.rpcClient import rpcClient


class _CallResult:
    def __init__(self, value):
        self._value = value

    def call(self):
        return self._value


def _make_rpc_trade_stub():
    rpc = rpcClient.__new__(rpcClient)
    rpc.MY_ADDRESS = "0xabc"
    rpc.deposit_token_decimals = 18
    rpc.paired_token_decimals = 18
    rpc.lp_token_decimals = 18
    rpc.deposit_token_adress = "0xdep"
    rpc.paired_token_adress = "0xpair"
    rpc.get_price = lambda: 1.0
    rpc._deposit = lambda _amount: {"status": 1}
    return rpc


def test_trade_raises_when_lp_balance_remains_zero(monkeypatch):
    rpc = _make_rpc_trade_stub()
    rpc.lp_contract = SimpleNamespace(
        functions=SimpleNamespace(balanceOf=lambda _addr: _CallResult(0))
    )
    rpc._withdraw = MagicMock()

    monkeypatch.setattr(
        "adapters.chain.evm.rpc_trade_executor.time.sleep",
        lambda *_args, **_kwargs: None,
    )

    with pytest.raises(RuntimeError, match="LP balance is zero"):
        rpc.trade(1, with_decimal=True)

    rpc._withdraw.assert_not_called()


def test_trade_raises_when_withdraw_outputs_cannot_be_resolved(monkeypatch):
    rpc = _make_rpc_trade_stub()
    rpc.lp_contract = SimpleNamespace(
        functions=SimpleNamespace(balanceOf=lambda _addr: _CallResult(10))
    )
    rpc._withdraw = MagicMock(return_value=SimpleNamespace(logs=[]))
    rpc.fetch_output = lambda _receipt: {}

    def _get_balance(deposit_or_paired):
        if deposit_or_paired == "deposit":
            return 1000
        if deposit_or_paired == "paired":
            return 2000
        raise ValueError("unexpected asset")

    rpc.get_balance = _get_balance

    monkeypatch.setattr(
        "adapters.chain.evm.rpc_trade_executor.time.sleep",
        lambda *_args, **_kwargs: None,
    )

    with pytest.raises(RuntimeError, match="Unable to resolve withdraw outputs"):
        rpc.trade(1, with_decimal=True)

    rpc._withdraw.assert_called_once_with(10)
