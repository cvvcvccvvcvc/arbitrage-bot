import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.models.orphan_spot_cleanup import OrphanSpotCleanupSnapshot
from domain.planners.orphan_spot_cleanup import plan_orphan_spot_cleanup


def _snapshot(**overrides):
    values = dict(
        enabled=True,
        spot_balance=1000.0,
        spot_price_usd=0.05,
        now=0.0,
        candidate_amount=None,
        candidate_first_seen_at=None,
        min_notional_usd=6.0,
        stale_seconds=59.0,
        change_abs_threshold=100.0,
        change_rel_threshold=0.05,
        precision=4,
    )
    values.update(overrides)
    return OrphanSpotCleanupSnapshot(**values)


def test_plan_tracks_first_seen_spot_balance():
    plan = plan_orphan_spot_cleanup(_snapshot(now=10.0))

    assert plan.action == "track"
    assert plan.reason == "first_seen"
    assert plan.should_stop is True
    assert plan.set_short_wait is True
    assert plan.candidate_amount == pytest.approx(1000.0)
    assert plan.candidate_first_seen_at == pytest.approx(10.0)


def test_plan_keeps_tracking_stable_candidate_before_stale_threshold():
    plan = plan_orphan_spot_cleanup(
        _snapshot(
            now=68.0,
            spot_balance=1040.0,
            candidate_amount=1000.0,
            candidate_first_seen_at=10.0,
        )
    )

    assert plan.action == "track"
    assert plan.reason == "waiting_for_stale"
    assert plan.candidate_amount == pytest.approx(1000.0)
    assert plan.candidate_first_seen_at == pytest.approx(10.0)


def test_plan_sells_stable_candidate_at_59_seconds():
    plan = plan_orphan_spot_cleanup(
        _snapshot(
            now=69.0,
            spot_balance=1040.0,
            candidate_amount=1000.0,
            candidate_first_seen_at=10.0,
        )
    )

    assert plan.action == "sell"
    assert plan.reason == "stale"
    assert plan.quantity == pytest.approx(1040.0)
    assert plan.candidate_amount is None
    assert plan.candidate_first_seen_at is None


def test_plan_resets_candidate_when_balance_changes_by_more_than_100_the():
    plan = plan_orphan_spot_cleanup(
        _snapshot(
            now=69.0,
            spot_balance=1101.0,
            candidate_amount=1000.0,
            candidate_first_seen_at=10.0,
        )
    )

    assert plan.action == "track"
    assert plan.reason == "balance_changed"
    assert plan.candidate_amount == pytest.approx(1101.0)
    assert plan.candidate_first_seen_at == pytest.approx(69.0)


def test_plan_resets_candidate_when_balance_changes_by_more_than_five_percent():
    plan = plan_orphan_spot_cleanup(
        _snapshot(
            now=69.0,
            spot_balance=5260.0,
            candidate_amount=5000.0,
            candidate_first_seen_at=10.0,
        )
    )

    assert plan.action == "track"
    assert plan.reason == "balance_changed"
    assert plan.candidate_amount == pytest.approx(5260.0)


def test_plan_clears_candidate_when_balance_is_below_min_notional():
    plan = plan_orphan_spot_cleanup(
        _snapshot(
            spot_balance=10.0,
            candidate_amount=1000.0,
            candidate_first_seen_at=10.0,
        )
    )

    assert plan.action == "skip"
    assert plan.reason == "below_min_notional"
    assert plan.should_stop is False
    assert plan.candidate_amount is None
    assert plan.candidate_first_seen_at is None
