"""Typed contracts for stale orphan spot cleanup planning."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class OrphanSpotCleanupSnapshot:
    enabled: bool
    spot_balance: float
    spot_price_usd: float
    now: float
    candidate_amount: float | None
    candidate_first_seen_at: float | None
    min_notional_usd: float
    stale_seconds: float
    change_abs_threshold: float
    change_rel_threshold: float
    precision: int = 4


@dataclass(frozen=True)
class OrphanSpotCleanupPlan:
    action: Literal["skip", "track", "sell"]
    reason: str
    quantity: float
    notional_usd: float
    candidate_amount: float | None
    candidate_first_seen_at: float | None
    should_stop: bool
    set_short_wait: bool | None
