import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.orphan_spot_cleanup_orchestrator import (
    OrphanSpotCleanupOrchestrator,
)
from domain.models.exchange import SellExecutionResult


class _Clock:
    def __init__(self, now=0.0):
        self.now = now


def test_orchestrator_tracks_then_sells_stale_spot_balance():
    clock = _Clock(now=10.0)
    sell_calls = []
    exchange = SimpleNamespace(
        get_balance=lambda asset: 1000.0 if asset == "paired" else 0.0,
        get_price=lambda: 0.05,
        market_sell=lambda quantity: sell_calls.append(quantity)
        or SellExecutionResult(
            sold=quantity,
            received=quantity * 0.05,
            sold_asset="THE",
            received_asset="USDT",
            raw={"id": 1},
        ),
    )
    orchestrator = OrphanSpotCleanupOrchestrator(
        exchange=exchange,
        time_fn=lambda: clock.now,
    )

    first = orchestrator.run(enabled=True)
    assert first.action == "track"
    assert first.should_stop is True
    assert first.set_short_wait is True
    assert sell_calls == []

    clock.now = 68.0
    second = orchestrator.run(enabled=True)
    assert second.action == "track"
    assert second.reason == "waiting_for_stale"
    assert sell_calls == []

    clock.now = 69.0
    third = orchestrator.run(enabled=True)
    assert third.action == "sold"
    assert third.submitted is True
    assert third.set_no_wait is True
    assert third.set_long_wait is False
    assert third.new_balance_state == "changed"
    assert sell_calls == [pytest.approx(1000.0)]


def test_orchestrator_resets_candidate_when_balance_changes_significantly():
    clock = _Clock(now=10.0)
    balances = iter([1000.0, 1101.0, 1101.0])
    sell_calls = []
    exchange = SimpleNamespace(
        get_balance=lambda asset: next(balances) if asset == "paired" else 0.0,
        get_price=lambda: 0.05,
        market_sell=lambda quantity: sell_calls.append(quantity)
        or SellExecutionResult(
            sold=quantity,
            received=quantity * 0.05,
            sold_asset="THE",
            received_asset="USDT",
            raw={"id": 1},
        ),
    )
    orchestrator = OrphanSpotCleanupOrchestrator(
        exchange=exchange,
        time_fn=lambda: clock.now,
    )

    assert orchestrator.run(enabled=True).reason == "first_seen"
    clock.now = 69.0
    changed = orchestrator.run(enabled=True)
    assert changed.reason == "balance_changed"
    assert sell_calls == []

    clock.now = 128.0
    sold = orchestrator.run(enabled=True)
    assert sold.action == "sold"
    assert sell_calls == [pytest.approx(1101.0)]


def test_orchestrator_does_not_sell_spot_that_is_offset_by_futures():
    sell_calls = []

    def _get_balance(asset, spot_or_futures="spot"):
        if asset == "paired" and spot_or_futures == "spot":
            return 1000.0
        if asset == "paired" and spot_or_futures == "futures":
            return -1000.0
        return 0.0

    exchange = SimpleNamespace(
        get_balance=_get_balance,
        get_price=lambda: 0.05,
        market_sell=lambda quantity: sell_calls.append(quantity),
    )
    orchestrator = OrphanSpotCleanupOrchestrator(
        exchange=exchange,
        time_fn=lambda: 100.0,
    )
    orchestrator.candidate_amount = 1000.0
    orchestrator.candidate_first_seen_at = 10.0

    result = orchestrator.run(enabled=True)

    assert result.action == "skip"
    assert result.reason == "below_min_notional"
    assert orchestrator.candidate_amount is None
    assert sell_calls == []


def test_orchestrator_disabled_clears_candidate_and_does_not_stop():
    exchange = SimpleNamespace(
        get_balance=lambda asset: (_ for _ in ()).throw(AssertionError("must not read")),
        get_price=lambda: (_ for _ in ()).throw(AssertionError("must not read")),
        market_sell=lambda quantity: (_ for _ in ()).throw(AssertionError("must not sell")),
    )
    orchestrator = OrphanSpotCleanupOrchestrator(exchange=exchange)
    orchestrator.candidate_amount = 1000.0
    orchestrator.candidate_first_seen_at = 10.0

    result = orchestrator.run(enabled=False)

    assert result.action == "skip"
    assert result.reason == "disabled"
    assert result.should_stop is False
    assert orchestrator.candidate_amount is None
    assert orchestrator.candidate_first_seen_at is None
