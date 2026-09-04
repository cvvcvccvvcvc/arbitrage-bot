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
