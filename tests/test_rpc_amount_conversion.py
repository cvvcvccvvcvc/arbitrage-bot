import os
import sys

import pytest

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.chain.evm.rpcClient import rpcClient


class _CaptureDeposit(Exception):
    pass


def _make_rpc_with_capture():
    rpc = rpcClient.__new__(rpcClient)
    rpc.deposit_token_decimals = 18

    def fake_deposit(amount_with_decimals):
        raise _CaptureDeposit(amount_with_decimals)

    rpc._deposit = fake_deposit
    return rpc


def test_trade_with_decimal_false_uses_decimal_floor_and_int_base_units():
    rpc = _make_rpc_with_capture()

    with pytest.raises(_CaptureDeposit) as exc:
        rpc.trade(225.39405098337297, with_decimal=False)

    # Rounded down to 6 decimal places first, then converted to 18-decimal base units.
    assert exc.value.args[0] == 225394050000000000000


def test_trade_with_decimal_true_casts_to_int_base_units():
    rpc = _make_rpc_with_capture()

    with pytest.raises(_CaptureDeposit) as exc:
        rpc.trade(12345.9, with_decimal=True)

    assert exc.value.args[0] == 12345
