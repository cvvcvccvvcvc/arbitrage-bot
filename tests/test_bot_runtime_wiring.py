import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.composition.bot_runtime_wiring import (
    init_runtime_state,
    resolve_exchange_service,
    validate_runtime_dependencies,
)


def test_resolve_exchange_service_precedence():
    explicit = object()
    binance = object()
    legacy = object()

    assert (
        resolve_exchange_service(
            exchange_service=explicit,
            binance_service=binance,
            BinanceClient=legacy,
        )
        is explicit
    )
    assert (
        resolve_exchange_service(
            exchange_service=None,
            binance_service=binance,
            BinanceClient=legacy,
        )
        is binance
    )
    assert (
        resolve_exchange_service(
            exchange_service=None,
            binance_service=None,
            BinanceClient=legacy,
        )
        is legacy
    )


def test_resolve_exchange_service_raises_when_missing():
    with pytest.raises(ValueError, match="exchange_service is required"):
        resolve_exchange_service(
            exchange_service=None,
            binance_service=None,
            BinanceClient=None,
        )


def test_validate_runtime_dependencies_requires_all():
    with pytest.raises(
        ValueError,
        match="price_stream, vol_service, TradeLogger, and scheduler are required",
    ):
        validate_runtime_dependencies(
            price_stream=None,
            vol_service=object(),
            TradeLogger=object(),
            scheduler=object(),
        )

    validate_runtime_dependencies(
        price_stream=object(),
        vol_service=object(),
        TradeLogger=object(),
        scheduler=object(),
    )


def test_init_runtime_state_sets_defaults():
    bot = SimpleNamespace()

    init_runtime_state(
        bot=bot,
        slot_rediscovery_interval_sec=300,
        slot_scan_max=200,
    )

    assert bot.balance_state is None
    assert bot.zero_discrep_counter == 0
    assert bot.long_wait is False
    assert bot.short_wait is False
    assert bot.no_wait is False
    assert bot.first_step is True
    assert bot._last_reserve_adjustment_time == 0.0
    assert bot.last_vol == 0.0
    assert bot.last_twap == 0.0
    assert bot._last_slot_discovery_attempt == 0.0
    assert bot._slot_rediscovery_interval_sec == 300
    assert bot._slot_scan_max == 200
    assert bot._supply_slot is None
    assert bot._balance_slot is None
