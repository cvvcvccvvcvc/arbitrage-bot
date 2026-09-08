from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from adapters.exchange.binance.binance_read_service import BinanceReadService
from domain.models.exchange import SymbolMeta


def _service(symbol_info):
    service = BinanceReadService()
    service.gateway = SimpleNamespace(get_symbol_info=Mock(return_value=symbol_info))
    return service


def test_symbol_metadata_is_read_once_and_preserves_decimal_step():
    service = _service({
        "baseAsset": "THE",
        "quoteAsset": "USDC",
        "quoteAssetPrecision": 8,
        "filters": [
            {"filterType": "NOTIONAL", "minNotional": "5"},
            {"filterType": "LOT_SIZE", "stepSize": "0.001"},
        ],
    })

    meta = service.get_symbol_meta("THEUSDC")

    assert meta == SymbolMeta("THEUSDC", "THE", "USDC", Decimal("0.001"), 8)
    service.gateway.get_symbol_info.assert_called_once_with("THEUSDC")


@pytest.mark.parametrize("symbol_info", [None, {}])
def test_missing_symbol_metadata_fails_explicitly(symbol_info):
    service = _service(symbol_info)

    with pytest.raises(ValueError, match="Symbol info not found: THEUSDC"):
        service.get_symbol_meta("THEUSDC")

    service.gateway.get_symbol_info.assert_called_once_with("THEUSDC")


def test_missing_lot_filter_fails_explicitly():
    service = _service({"filters": [{"filterType": "NOTIONAL"}]})

    with pytest.raises(ValueError, match="LOT_SIZE filter not found: THEUSDC"):
        service.get_symbol_meta("THEUSDC")


@pytest.mark.parametrize("token", ["usdt", "USDC"])
def test_usd_price_for_stable_tokens_does_not_read_ticker(token):
    service = BinanceReadService()
    service.get_price = Mock(side_effect=AssertionError("must not read ticker"))

    assert service.get_token_price_usd(token) == 1.0
    service.get_price.assert_not_called()


def test_usd_price_prefers_usdt_and_normalizes_token_name():
    service = BinanceReadService()
    service.get_price = Mock(return_value=1800.0)

    assert service.get_token_price_usd("eth") == 1800.0
    service.get_price.assert_called_once_with(specific_symbol="ETHUSDT")


@pytest.mark.parametrize("first_result", [0.0, -1.0, RuntimeError("unavailable")])
def test_usd_price_falls_back_to_usdc(first_result):
    service = BinanceReadService()
    service.get_price = Mock(side_effect=[first_result, 1800.0])

    assert service.get_token_price_usd("ETH") == 1800.0
    assert service.get_price.call_args_list == [
        call(specific_symbol="ETHUSDT"),
        call(specific_symbol="ETHUSDC"),
    ]


def test_usd_price_raises_when_no_pair_is_valid():
    service = BinanceReadService()
    last_error = RuntimeError("ABCUSDC unavailable")
    service.get_price = Mock(side_effect=[0.0, last_error])

    with pytest.raises(RuntimeError, match="Unable to resolve USD price for token ABC") as error:
        service.get_token_price_usd("ABC")

    assert error.value.__cause__ is last_error
    assert service.get_price.call_count == 2


def _direct_quote_service(*, free_bnb="1", commission_payload=None):
    payload = commission_payload or {
        "standardCommission": {
            "maker": "0.001",
            "taker": "0.00095",
            "buyer": "0",
            "seller": "0",
        },
        "specialCommission": {
            "maker": "0",
            "taker": "0",
            "buyer": "0",
            "seller": "0",
        },
        "taxCommission": {
            "maker": "0",
            "taker": "0",
            "buyer": "0",
            "seller": "0",
        },
        "discount": {
            "enabledForAccount": True,
            "enabledForSymbol": True,
            "discountAsset": "BNB",
            "discount": "0.75",
        },
    }
    service = BinanceReadService()
    service.symbol = "SUSDC"
    service.paired_token_name = "S"
    service.additional_pair = False
    service.taker_fee = 0.00095
    service.gateway = SimpleNamespace(
        get_symbol_info=Mock(
            return_value={
                "baseAsset": "S",
                "quoteAsset": "USDC",
                "quoteAssetPrecision": 8,
                "filters": [{"filterType": "LOT_SIZE", "stepSize": "0.1"}],
            }
        ),
        get_order_book=Mock(
            side_effect=lambda *, symbol, limit: (
                {"bids": [["600", "10"]]}
                if symbol == "BNBUSDC"
                else {"bids": [["1.00", "1"], ["0.99", "10"]]}
            )
        ),
        get_account_commission=Mock(return_value=payload),
        get_asset_balance=Mock(return_value={"free": free_bnb}),
    )
    return service


def test_market_sell_quote_uses_normalized_quantity_depth_and_discounted_rate():
    service = _direct_quote_service()

    quote = service.get_market_sell_quote(3.27)

    assert quote.executable_quantity == Decimal("3.2")
    assert quote.gross_quote == Decimal("3.178")
    assert quote.commission_rate == Decimal("0.0007125")
    assert quote.expected_commission == Decimal("0.0022643250")
    assert quote.commission_discount_applied is True
    assert service.gateway.get_order_book.call_args_list == [
        call(symbol="BNBUSDC", limit=5),
        call(symbol="SUSDC", limit=100),
    ]


def test_market_sell_quote_ignores_discount_when_bnb_cannot_cover_fee_safely():
    service = _direct_quote_service(free_bnb="0.000001")

    quote = service.get_market_sell_quote(3.27)

    assert quote.commission_rate == Decimal("0.00095")
    assert quote.commission_discount_applied is False


def test_market_sell_quote_fails_closed_when_exact_commission_is_unavailable():
    service = _direct_quote_service()
    service.gateway.get_account_commission.side_effect = RuntimeError("endpoint unavailable")

    with pytest.raises(RuntimeError, match="Exact Binance account commission is unavailable"):
        service.get_market_sell_quote(3.27)

    service.gateway.get_asset_balance.assert_not_called()
    service.gateway.get_order_book.assert_not_called()


def test_recent_price_points_parse_one_second_kline_time_and_close():
    service = BinanceReadService()
    service.symbol = "SUSDC"
    service.additional_pair = False
    service.gateway = SimpleNamespace(
        get_klines=Mock(
            return_value=[
                [1_000, "1", "2", "0.5", "1.25"],
                [2_000, "1", "2", "0.5", "1.50"],
            ]
        )
    )

    assert service.get_recent_1s_price_points(900) == (
        (1.0, 1.25),
        (2.0, 1.5),
    )
    service.gateway.get_klines.assert_called_once_with(
        symbol="SUSDC", interval="1s", limit=900
    )
