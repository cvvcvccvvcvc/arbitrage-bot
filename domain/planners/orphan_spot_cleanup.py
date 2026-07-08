"""Pure planner for stale orphan paired spot cleanup."""

import math

from domain.models.orphan_spot_cleanup import (
    OrphanSpotCleanupPlan,
    OrphanSpotCleanupSnapshot,
)


def _significant_balance_change(
    *,
    current_balance: float,
    candidate_amount: float,
    abs_threshold: float,
    rel_threshold: float,
) -> bool:
    threshold = max(float(abs_threshold), abs(float(candidate_amount)) * float(rel_threshold))
    return abs(float(current_balance) - float(candidate_amount)) > threshold


def _floor_quantity(value: float, precision: int) -> float:
    return math.floor(max(float(value), 0.0) * 10**precision) / 10**precision


def plan_orphan_spot_cleanup(
    snapshot: OrphanSpotCleanupSnapshot,
) -> OrphanSpotCleanupPlan:
    quantity = _floor_quantity(snapshot.spot_balance, snapshot.precision)
    notional_usd = quantity * snapshot.spot_price_usd

    if not snapshot.enabled:
        return OrphanSpotCleanupPlan(
            action="skip",
            reason="disabled",
            quantity=0.0,
            notional_usd=0.0,
            candidate_amount=None,
            candidate_first_seen_at=None,
            should_stop=False,
            set_short_wait=None,
        )

    if snapshot.spot_price_usd <= 0:
        return OrphanSpotCleanupPlan(
            action="skip",
            reason="invalid_price",
            quantity=0.0,
            notional_usd=0.0,
            candidate_amount=None,
            candidate_first_seen_at=None,
            should_stop=False,
            set_short_wait=None,
        )

    if quantity <= 0 or notional_usd <= snapshot.min_notional_usd:
        return OrphanSpotCleanupPlan(
            action="skip",
            reason="below_min_notional",
            quantity=quantity,
            notional_usd=notional_usd,
            candidate_amount=None,
            candidate_first_seen_at=None,
            should_stop=False,
            set_short_wait=None,
        )

    if snapshot.candidate_amount is None or snapshot.candidate_first_seen_at is None:
        return OrphanSpotCleanupPlan(
            action="track",
            reason="first_seen",
            quantity=quantity,
            notional_usd=notional_usd,
            candidate_amount=quantity,
            candidate_first_seen_at=snapshot.now,
            should_stop=True,
            set_short_wait=True,
        )

    if _significant_balance_change(
        current_balance=quantity,
        candidate_amount=snapshot.candidate_amount,
        abs_threshold=snapshot.change_abs_threshold,
        rel_threshold=snapshot.change_rel_threshold,
    ):
        return OrphanSpotCleanupPlan(
            action="track",
            reason="balance_changed",
            quantity=quantity,
            notional_usd=notional_usd,
            candidate_amount=quantity,
            candidate_first_seen_at=snapshot.now,
            should_stop=True,
            set_short_wait=True,
        )

    elapsed_seconds = snapshot.now - snapshot.candidate_first_seen_at
    if elapsed_seconds >= snapshot.stale_seconds:
        return OrphanSpotCleanupPlan(
            action="sell",
            reason="stale",
            quantity=quantity,
            notional_usd=notional_usd,
            candidate_amount=None,
            candidate_first_seen_at=None,
            should_stop=True,
            set_short_wait=False,
        )

    return OrphanSpotCleanupPlan(
        action="track",
        reason="waiting_for_stale",
        quantity=quantity,
        notional_usd=notional_usd,
        candidate_amount=snapshot.candidate_amount,
        candidate_first_seen_at=snapshot.candidate_first_seen_at,
        should_stop=True,
        set_short_wait=True,
    )
