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


def test_symbol_metadata_preserves_market_quantity_and_notional_filters():
    service = _service({
        "baseAsset": "S",
        "quoteAsset": "USDC",
        "quoteAssetPrecision": 8,
        "filters": [
            {
                "filterType": "LOT_SIZE",
                "minQty": "0.1",
                "maxQty": "1000",
                "stepSize": "0.1",
            },
            {
                "filterType": "MARKET_LOT_SIZE",
                "minQty": "1",
                "maxQty": "500",
                "stepSize": "0.5",
            },
            {
                "filterType": "NOTIONAL",
                "minNotional": "5",
                "maxNotional": "10000",
                "applyMinToMarket": True,
                "applyMaxToMarket": True,
                "avgPriceMins": 5,
            },
        ],
    })

    meta = service.get_symbol_meta("SUSDC")

    assert meta.min_qty == Decimal("0.1")
    assert meta.max_qty == Decimal("1000")
    assert meta.market_min_qty == Decimal("1")
    assert meta.market_max_qty == Decimal("500")
    assert meta.market_step_size == Decimal("0.5")
    assert meta.min_notional == Decimal("5")
    assert meta.max_notional == Decimal("10000")
    assert meta.notional_avg_price_mins == 5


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
        get_avg_price=Mock(return_value={"mins": 5, "price": "1.00"}),
        get_symbol_ticker=Mock(return_value={"price": "1.00"}),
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


def test_market_sell_quote_uses_reference_price_for_market_notional_filter():
    service = _direct_quote_service()
    service.gateway.get_symbol_info.return_value["filters"].append(
        {
            "filterType": "NOTIONAL",
            "minNotional": "5",
            "applyMinToMarket": True,
            "avgPriceMins": 5,
        }
    )
    service.gateway.get_avg_price.return_value = {"mins": 5, "price": "0.50"}

    with pytest.raises(ValueError, match="reference_notional"):
        service.get_market_sell_quote(9.9)

    service.gateway.get_avg_price.assert_called_once_with(symbol="SUSDC")


def test_market_sell_quote_uses_last_price_when_filter_average_period_is_zero():
    service = _direct_quote_service()
    service.gateway.get_symbol_info.return_value["filters"].append(
        {
            "filterType": "MIN_NOTIONAL",
            "minNotional": "5",
            "applyToMarket": True,
            "avgPriceMins": 0,
        }
    )
    service.gateway.get_symbol_ticker.return_value = {"price": "0.50"}

    with pytest.raises(ValueError, match="reference_notional"):
        service.get_market_sell_quote(9.9)

    service.gateway.get_symbol_ticker.assert_called_once_with(symbol="SUSDC")
    service.gateway.get_avg_price.assert_not_called()


def test_market_sell_quote_rejects_mismatched_average_price_interval():
    service = _direct_quote_service()
    service.gateway.get_symbol_info.return_value["filters"].append(
        {
            "filterType": "NOTIONAL",
            "minNotional": "5",
            "applyMinToMarket": True,
            "avgPriceMins": 1,
        }
    )

    with pytest.raises(RuntimeError, match="reference price is unavailable"):
        service.get_market_sell_quote(9.9)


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


def _symbol_info(symbol, base, quote):
    return {
        "symbol": symbol,
        "baseAsset": base,
        "quoteAsset": quote,
        "quoteAssetPrecision": 8,
        "filters": [
            {"filterType": "LOT_SIZE", "minQty": "0.0001", "stepSize": "0.0001"},
            {
                "filterType": "NOTIONAL",
                "minNotional": "5",
                "applyMinToMarket": True,
                "avgPriceMins": 5,
            },
        ],
    }


def test_market_exit_contexts_share_one_account_and_parallel_market_snapshot(monkeypatch):
    commission = {
        "standardCommission": {
            "maker": "0",
            "taker": "0.001",
            "buyer": "0",
            "seller": "0",
        },
        "specialCommission": {"maker": "0", "taker": "0", "buyer": "0", "seller": "0"},
        "taxCommission": {"maker": "0", "taker": "0", "buyer": "0", "seller": "0"},
        "discount": {
            "enabledForAccount": True,
            "enabledForSymbol": True,
            "discountAsset": "BNB",
            "discount": "0.75",
        },
    }
    market_data = {
        "SUSDC": {
            "book": {"bids": [["1.00", "100"]], "asks": [["1.01", "100"]]},
            "reference": {"mins": 5, "price": "1.00"},
        },
        "SUSDT": {
            "book": {"bids": [["1.01", "100"]], "asks": [["1.02", "100"]]},
            "reference": {"mins": 5, "price": "1.01"},
        },
        "USDCUSDT": {
            "book": {"bids": [["0.9999", "1000"]], "asks": [["1.0001", "1000"]]},
            "reference": {"mins": 5, "price": "1.00"},
        },
        "BNBUSDT": {
            "book": {"bids": [["600", "100"]], "asks": [["601", "100"]]},
            "reference": {"price": "600"},
        },
    }
    gateway = SimpleNamespace(
        get_exchange_info=Mock(
            return_value={
                "symbols": [
                    _symbol_info("SUSDC", "S", "USDC"),
                    _symbol_info("SUSDT", "S", "USDT"),
                    _symbol_info("USDCUSDT", "USDC", "USDT"),
                ]
            }
        ),
        get_account_commissions=Mock(
            return_value={symbol: commission for symbol in ("SUSDC", "SUSDT", "USDCUSDT")}
        ),
        get_account=Mock(
            return_value={
                "balances": [
                    {"asset": "S", "free": "500"},
                    {"asset": "BNB", "free": "2"},
                ]
            }
        ),
        get_parallel_market_data=Mock(return_value=market_data),
    )
    service = BinanceReadService()
    service.gateway = gateway
    service.symbol = "SUSDC"
    service.paired_token_name = "S"
    service.deposit_token_name = "USDC"
    service.alternative_main_pair = "SUSDT"
    service.alternative_additional_pair = "USDCUSDT"
    service.alternative_token_name = "USDT"
    service.taker_fee = 0.00095
    service._symbol_meta_cache = {}

    direct, routed = service.get_market_exit_contexts()
    refreshed = service.refresh_market_exit_contexts((direct, routed))

    assert direct.route.name == "direct"
    assert routed.route.name == "via_usdt"
    assert routed.buy.symbol_meta.symbol == "USDCUSDT"
    assert direct.sell.paired_available == Decimal("500")
    assert routed.sell.paired_available == Decimal("500")
    assert direct.discount_balance_deposit_value == Decimal("1200") / Decimal("1.0001")
    assert refreshed[1].sell.commission_schedule is routed.sell.commission_schedule
    gateway.get_account_commissions.assert_called_once_with(
        ("SUSDC", "SUSDT", "USDCUSDT")
    )
    assert gateway.get_account.call_count == 2
    assert gateway.get_parallel_market_data.call_count == 2
    # One delayed endpoint must not make an older book look freshly captured.
    monkeypatch.setattr("adapters.exchange.binance.binance_read_service.time.monotonic", lambda: 100.0)
    service._symbol_meta_cached_at = 100.0
    def delayed_account():
        monkeypatch.setattr("adapters.exchange.binance.binance_read_service.time.monotonic", lambda: 106.0)
        return gateway.get_account.return_value
    gateway.get_account.side_effect = delayed_account
    with pytest.raises(RuntimeError, match="snapshot is stale"):
        service.get_market_exit_contexts()


def test_best_market_exit_prefilter_compares_direct_with_routed_price():
    service = BinanceReadService()
    service.symbol = "SUSDC"
    service.alternative_main_pair = "SUSDT"
    service.alternative_additional_pair = "USDCUSDT"
    service.gateway = SimpleNamespace(
        get_orderbook_tickers=Mock(
            return_value=[
                {"symbol": "SUSDC", "bidPrice": "1.000", "askPrice": "1.001"},
                {"symbol": "SUSDT", "bidPrice": "1.010", "askPrice": "1.011"},
                {"symbol": "USDCUSDT", "bidPrice": "0.999", "askPrice": "1.001"},
            ]
        )
    )

    assert service.get_best_market_exit_price() == pytest.approx(1.010 / 1.001)
