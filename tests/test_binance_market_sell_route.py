import os
import sys

import pytest

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.models.exchange import OrderFill
from adapters.exchange.binance.binance_trading_service import BinanceTradingService


def test_market_sell_direct_pair_uses_single_leg_plan():
    client = BinanceTradingService.__new__(BinanceTradingService)
    client.symbol = "theusdc"
    client.paired_token_name = "THE"
    client.additional_pair = False
    client.main_pair = False

    calls = []

    def _deal_on_binance(symbol, quantity, asset_to_sell):
        calls.append((symbol, quantity, asset_to_sell))
        return OrderFill(
            sold=quantity,
            received=quantity * 10.0,
            sold_asset=asset_to_sell,
            received_asset="USDC",
            raw={"leg": 1},
        )

    client.deal_on_binance = _deal_on_binance

    result = client.market_sell(quantity=2.5)

    assert calls == [("THEUSDC", 2.5, "THE")]
    assert result.sold == pytest.approx(2.5)
    assert result.received == pytest.approx(25.0)
    assert result.raw == {"leg": 1}


def test_market_sell_additional_pair_executes_two_legs_and_merges_result():
    client = BinanceTradingService.__new__(BinanceTradingService)
    client.symbol = "THEETH"
    client.paired_token_name = "THE"
    client.additional_pair = "ETHUSDT"
    client.main_pair = "THEUSDT"
    client.additional_token_name = "USDT"
    client.taker_fee_main = 0.001
    client.taker_fee_additional = 0.002

    calls = []

    def _deal_on_binance(symbol, quantity, asset_to_sell):
        calls.append((symbol, quantity, asset_to_sell))
        if symbol == "THEUSDT":
            return OrderFill(
                sold=quantity,
                received=quantity * 100.0,
                sold_asset="THE",
                received_asset="USDT",
                raw={"leg": 1},
            )
        return OrderFill(
            sold=quantity,
            received=quantity / 1000.0,
            sold_asset="USDT",
            received_asset="ETH",
            raw={"leg": 2},
        )

    client.deal_on_binance = _deal_on_binance

    result = client.market_sell(quantity=10.0)

    assert len(calls) == 2
    first_symbol, first_qty, first_asset = calls[0]
    second_symbol, second_qty, second_asset = calls[1]

    assert first_symbol == "THEUSDT"
    assert first_asset == "THE"
    assert first_qty == pytest.approx(9.99)

    assert second_symbol == "ETHUSDT"
    assert second_asset == "USDT"
    assert second_qty == pytest.approx(997.002)

    assert result.sold == pytest.approx(9.99)
    assert result.received == pytest.approx(0.997002)
    assert result.sold_asset == "THE"
    assert result.received_asset == "ETH"
    assert result.raw == {"leg": 1}
    assert result.raw1 == {"leg": 2}
