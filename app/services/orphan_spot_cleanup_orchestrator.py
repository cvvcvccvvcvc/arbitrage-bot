"""Orchestrates stale orphan paired spot cleanup."""

import time
from dataclasses import dataclass
from typing import Literal

from loguru import logger

from domain.models.orphan_spot_cleanup import OrphanSpotCleanupSnapshot
from domain.planners.orphan_spot_cleanup import plan_orphan_spot_cleanup


@dataclass(frozen=True)
class OrphanSpotCleanupResult:
    action: Literal["skip", "track", "sold", "failed"]
    reason: str
    submitted: bool
    should_stop: bool
    set_short_wait: bool | None
    set_long_wait: bool | None
    set_no_wait: bool | None
    new_balance_state: str | None
    quantity: float = 0.0
    notional_usd: float = 0.0


class OrphanSpotCleanupOrchestrator:
    def __init__(
        self,
        *,
        exchange,
        min_notional_usd: float = 6.0,
        stale_seconds: float = 59.0,
        change_abs_threshold: float = 100.0,
        change_rel_threshold: float = 0.05,
        precision: int = 4,
        get_wallet_paired_balance_fn=None,
        time_fn=None,
    ):
        self.exchange = exchange
        self.min_notional_usd = min_notional_usd
        self.stale_seconds = stale_seconds
        self.change_abs_threshold = change_abs_threshold
        self.change_rel_threshold = change_rel_threshold
        self.precision = precision
        self.get_wallet_paired_balance_fn = get_wallet_paired_balance_fn
        self.time_fn = time_fn or time.monotonic
        self.candidate_amount: float | None = None
        self.candidate_first_seen_at: float | None = None

    def _clear_candidate(self) -> None:
        self.candidate_amount = None
        self.candidate_first_seen_at = None

    def run(self, *, enabled: bool) -> OrphanSpotCleanupResult:
        if not enabled:
            self._clear_candidate()
            return OrphanSpotCleanupResult(
                action="skip",
                reason="disabled",
                submitted=False,
                should_stop=False,
                set_short_wait=None,
                set_long_wait=None,
                set_no_wait=None,
                new_balance_state=None,
            )

        try:
            spot_balance = float(self.exchange.get_balance("paired"))
            spot_price_usd = float(self.exchange.get_price())
        except Exception as e:
            logger.warning(f"Orphan spot cleanup check failed: {e}")
            self._clear_candidate()
            return OrphanSpotCleanupResult(
                action="skip",
                reason=f"check_failed:{e}",
                submitted=False,
                should_stop=False,
                set_short_wait=None,
                set_long_wait=None,
                set_no_wait=None,
                new_balance_state=None,
            )

        futures_paired_balance = 0.0
        try:
            futures_paired_balance = float(
                self.exchange.get_balance("paired", spot_or_futures="futures")
            )
        except Exception as e:
            logger.debug(f"Orphan spot cleanup futures balance check skipped: {e}")

        wallet_paired_balance = 0.0
        if self.get_wallet_paired_balance_fn is not None:
            try:
                wallet_paired_balance = float(self.get_wallet_paired_balance_fn())
            except Exception as e:
                logger.debug(f"Orphan spot cleanup wallet balance check skipped: {e}")

        unhedged_balance = min(
            max(spot_balance, 0.0),
            max(spot_balance + wallet_paired_balance + futures_paired_balance, 0.0),
        )
        plan = plan_orphan_spot_cleanup(
            OrphanSpotCleanupSnapshot(
                enabled=True,
                spot_balance=unhedged_balance,
                spot_price_usd=spot_price_usd,
                now=float(self.time_fn()),
                candidate_amount=self.candidate_amount,
                candidate_first_seen_at=self.candidate_first_seen_at,
                min_notional_usd=self.min_notional_usd,
                stale_seconds=self.stale_seconds,
                change_abs_threshold=self.change_abs_threshold,
                change_rel_threshold=self.change_rel_threshold,
                precision=self.precision,
            )
        )

        self.candidate_amount = plan.candidate_amount
        self.candidate_first_seen_at = plan.candidate_first_seen_at

        if plan.action == "skip":
            return OrphanSpotCleanupResult(
                action="skip",
                reason=plan.reason,
                submitted=False,
                should_stop=plan.should_stop,
                set_short_wait=plan.set_short_wait,
                set_long_wait=False if plan.should_stop else None,
                set_no_wait=None,
                new_balance_state=None,
                quantity=plan.quantity,
                notional_usd=plan.notional_usd,
            )

        if plan.action == "track":
            logger.warning(
                "Orphan spot cleanup is tracking stale paired spot. "
                f"balance={plan.quantity:.4f}, notional_usd={plan.notional_usd:.2f}, "
                f"reason={plan.reason}"
            )
            return OrphanSpotCleanupResult(
                action="track",
                reason=plan.reason,
                submitted=False,
                should_stop=True,
                set_short_wait=True,
                set_long_wait=False,
                set_no_wait=None,
                new_balance_state=None,
                quantity=plan.quantity,
                notional_usd=plan.notional_usd,
            )

        if plan.action != "sell":
            raise ValueError(f"Unknown orphan spot cleanup action: {plan.action}")

        try:
            sell_result = self.exchange.market_sell(quantity=plan.quantity)
        except Exception as e:
            logger.warning(
                "Orphan spot cleanup sell failed: "
                f"quantity={plan.quantity:.4f}, error={e}"
            )
            self.candidate_amount = plan.quantity
            self.candidate_first_seen_at = float(self.time_fn())
            return OrphanSpotCleanupResult(
                action="failed",
                reason=f"sell_failed:{e}",
                submitted=False,
                should_stop=True,
                set_short_wait=True,
                set_long_wait=False,
                set_no_wait=None,
                new_balance_state=None,
                quantity=plan.quantity,
                notional_usd=plan.notional_usd,
            )

        sold = float(getattr(sell_result, "sold", 0.0) or 0.0)
        if sold <= 0:
            self.candidate_amount = plan.quantity
            self.candidate_first_seen_at = float(self.time_fn())
            return OrphanSpotCleanupResult(
                action="failed",
                reason="sell_not_executed",
                submitted=False,
                should_stop=True,
                set_short_wait=True,
                set_long_wait=False,
                set_no_wait=None,
                new_balance_state=None,
                quantity=plan.quantity,
                notional_usd=plan.notional_usd,
            )

        logger.warning(
            "Orphan spot cleanup sold stale paired spot. "
            f"sold={sold:.4f}, target_quantity={plan.quantity:.4f}"
        )
        self._clear_candidate()
        return OrphanSpotCleanupResult(
            action="sold",
            reason="stale_spot_sold",
            submitted=True,
            should_stop=True,
            set_short_wait=False,
            set_long_wait=False,
            set_no_wait=True,
            new_balance_state="changed",
            quantity=plan.quantity,
            notional_usd=plan.notional_usd,
        )
