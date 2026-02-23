import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.token_price_resolver import TokenPriceResolver


def test_resolve_usd_price_returns_one_for_stable_tokens():
    exchange = SimpleNamespace(get_price=lambda **kwargs: (_ for _ in ()).throw(AssertionError("must not call")))
    resolver = TokenPriceResolver(
        exchange=exchange,
        is_stable_token_fn=lambda token: token in {"USDT", "USDC"},
    )

    assert resolver.resolve_usd_price("usdt") == 1.0
    assert resolver.resolve_usd_price("USDC") == 1.0


def test_resolve_usd_price_uses_usdc_fallback_when_usdt_fails():
    calls = []

    def _get_price(specific_symbol=None):
        calls.append(specific_symbol)
        if specific_symbol == "ETHUSDT":
            raise RuntimeError("ETHUSDT unavailable")
        if specific_symbol == "ETHUSDC":
            return 1800.0
        return 0.0

    exchange = SimpleNamespace(get_price=_get_price)
    resolver = TokenPriceResolver(
        exchange=exchange,
        is_stable_token_fn=lambda token: token in {"USDT", "USDC"},
    )

    price = resolver.resolve_usd_price("ETH")

    assert price == 1800.0
    assert calls == ["ETHUSDT", "ETHUSDC"]


def test_resolve_usd_price_raises_when_no_valid_pair_found():
    def _get_price(specific_symbol=None):
        if specific_symbol == "ABCUSDT":
            return 0.0
        if specific_symbol == "ABCUSDC":
            raise RuntimeError("ABCUSDC unavailable")
        return 0.0

    exchange = SimpleNamespace(get_price=_get_price)
    resolver = TokenPriceResolver(
        exchange=exchange,
        is_stable_token_fn=lambda token: token in {"USDT", "USDC"},
    )

    with pytest.raises(RuntimeError, match="Unable to resolve USD price for token ABC"):
        resolver.resolve_usd_price("ABC")
