import os
import sys

import pytest

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.exchange.binance.binance_trading_service import BinanceTradingService
from adapters.chain.evm.rpcClient import rpcClient


class _CallResult:
    def __init__(self, value):
        self._value = value

    def call(self):
        return self._value


class _Functions:
    def __init__(self, balance_value):
        self._balance_value = balance_value

    def balanceOf(self, _address):
        return _CallResult(self._balance_value)


class _Contract:
    def __init__(self, balance_value):
        self.functions = _Functions(balance_value)


class _Gateway:
    def get_asset_balance(self, asset):
        if asset == "THE":
            return {"free": "10.0"}
        return {"free": "20.0"}

    def futures_position_information(self):
        return [{"symbol": "THEUSDT", "positionAmt": "-1.5"}]


def test_binance_get_balance_has_no_cache_side_effects():
    client = BinanceTradingService.__new__(BinanceTradingService)
    client.gateway = _Gateway()
    client.deposit_token_name = "USDC"
    client.paired_token_name = "THE"
    client.futures_symbol = "THEUSDT"

    client.paired_spot_last = 111.0
    client.paired_futures_last = 222.0
    client.deposit_spot_last = 333.0

    spot_paired = client.get_balance("paired", spot_or_futures="spot")
    assert spot_paired == 10.0
    assert client.paired_spot_last == 111.0
    assert client.paired_futures_last == 222.0
    assert client.deposit_spot_last == 333.0

    client.refresh_balance_cache()
    assert client.paired_spot_last == 10.0
    assert client.paired_futures_last == -1.5
    assert client.deposit_spot_last == 20.0


def test_binance_get_balance_rejects_invalid_balance_kind():
    client = BinanceTradingService.__new__(BinanceTradingService)
    client.gateway = _Gateway()
    client.deposit_token_name = "USDC"
    client.paired_token_name = "THE"
    client.futures_symbol = "THEUSDT"

    with pytest.raises(ValueError, match="deposit_or_paired"):
        client.get_balance("unexpected", spot_or_futures="spot")


def test_rpc_get_balance_has_no_paired_cache_side_effect():
    rpc = rpcClient.__new__(rpcClient)
    rpc.MY_ADDRESS = "0xabc"
    rpc.paired_token_decimals = 18
    rpc.paired_token_contract = _Contract(5 * 10**18)

    rpc.paired_last = 123.0
    raw_balance = rpc.get_balance("paired")
    assert raw_balance == 5 * 10**18
    assert rpc.paired_last == 123.0

    rpc.refresh_paired_cache()
    assert rpc.paired_last == 5.0
