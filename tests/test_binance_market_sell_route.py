import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.exchange.binance.binance_action_service import BinanceActionService
from domain.models.exchange import OrderFill


def test_market_sell_direct_pair_uses_single_leg_plan():
    client = BinanceActionService.__new__(BinanceActionService)
    client.symbol = "theusdc"
    client.paired_token_name = "THE"
    client.deposit_token_name = "USDC"
    client.additional_pair = False
    client.main_pair = False
    client.additional_token_name = ""
    client.taker_fee = 0.001
    calls = []

    def _deal(symbol, quantity, asset_to_sell):
        calls.append((symbol, quantity, asset_to_sell))
        return OrderFill(
            sold=quantity,
            received=quantity * 10.0,
            sold_asset=asset_to_sell,
            received_asset="USDC",
            raw={"leg": 1},
        )

    client.deal_on_binance = _deal

    result = client.market_sell(quantity=2.5)

    assert calls == [("THEUSDC", 2.5, "THE")]
    assert result.sold == pytest.approx(2.5)
    assert result.received == pytest.approx(25.0)
    assert result.raw == {"leg": 1}


def _two_leg_client(
    *,
    free_usdt: float,
    symbol: str = "THEBNB",
    deposit_token_name: str = "BNB",
    additional_pair: str = "BNBUSDT",
    second_leg_received_asset: str = "BNB",
    second_leg_received: float = 1.7,
):
    client = BinanceActionService.__new__(BinanceActionService)
    client.symbol = symbol
    client.paired_token_name = "THE"
    client.deposit_token_name = deposit_token_name
    client.additional_pair = additional_pair
    client.main_pair = "THEUSDT"
    client.additional_token_name = "USDT"
    client.taker_fee_main = 0.001
    client.taker_fee_additional = 0.001
    client.calls = []

    def _get_balance(deposit_or_paired=None, spot_or_futures="spot", specific_symbol=None):
        if specific_symbol == "USDT":
            return free_usdt
        raise AssertionError("unexpected balance lookup")

    def _deal(symbol, quantity, asset_to_sell):
        client.calls.append(
            SimpleNamespace(
                symbol=symbol,
                quantity=quantity,
                asset_to_sell=asset_to_sell,
            )
        )
        if symbol == "THEUSDT":
            return OrderFill(
                sold=quantity,
                received=1000.0,
                sold_asset="THE",
                received_asset="USDT",
                raw={"symbol": symbol},
            )
        if symbol == additional_pair:
            return OrderFill(
                sold=quantity,
                received=second_leg_received,
                sold_asset="USDT",
                received_asset=second_leg_received_asset,
                raw={"symbol": symbol},
            )
        raise AssertionError(f"unexpected symbol {symbol}")

    client.get_balance = _get_balance
    client.deal_on_binance = _deal
    return client


def test_two_leg_market_sell_uses_99_9_percent_of_previous_received_amount():
    client = _two_leg_client(free_usdt=2000.0)

    result = client.market_sell(quantity=12345.0)

    assert [call.symbol for call in client.calls] == ["THEUSDT", "BNBUSDT"]
    assert client.calls[0].quantity == pytest.approx(12345.0)
    assert client.calls[1].quantity == pytest.approx(999.0)
    assert result.sold == pytest.approx(12345.0)
    assert result.received == pytest.approx(1.7)
    assert result.received_asset == "BNB"
    assert result.raw == {"symbol": "THEUSDT"}
    assert result.raw1 == {"symbol": "BNBUSDT"}


def test_two_leg_market_sell_applies_buffer_to_eth_route():
    client = _two_leg_client(
        free_usdt=2000.0,
        symbol="THEETH",
        deposit_token_name="ETH",
        additional_pair="ETHUSDT",
        second_leg_received_asset="ETH",
        second_leg_received=0.25,
    )

    result = client.market_sell(quantity=12345.0)

    assert [call.symbol for call in client.calls] == ["THEUSDT", "ETHUSDT"]
    assert client.calls[1].quantity == pytest.approx(999.0)
    assert result.received == pytest.approx(0.25)
    assert result.received_asset == "ETH"


def test_two_leg_market_sell_caps_second_leg_to_available_intermediate_balance():
    client = _two_leg_client(free_usdt=990.0)

    client.market_sell(quantity=12345.0)

    assert client.calls[1].quantity == pytest.approx(989.99)
