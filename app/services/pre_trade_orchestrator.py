"""
Pre-trade orchestration service.

Coordinates pre-trade guards while keeping decisions in pure planners/callbacks.
"""

from dataclasses import dataclass
from typing import Callable

from loguru import logger

from domain.planners.pre_trade import plan_deposit_ratio_guard


@dataclass(frozen=True)
class PreTradeOrchestrationResult:
    should_stop: bool
    balance_state: str | bool | None


class PreTradeOrchestrator:
    def __init__(
        self,
        *,
        get_balance_state_fn: Callable[[], str | bool | None],
        set_balance_state_fn: Callable[[str | bool | None], None],
        run_volatility_gate_fn: Callable[[], bool],
        reset_state_fn: Callable[[], str | bool],
        get_current_deposit_ratio_fn: Callable[[], float],
        sleep_fn: Callable[[float], None],
        ensure_wallet_deposit_minimum_fn: Callable[[], bool],
        try_recover_unhealthy_balance_state_fn: Callable[[], bool],
        deposit_ratio_threshold: float,
        deposit_ratio_sleep_sec: int,
    ):
        self.get_balance_state_fn = get_balance_state_fn
        self.set_balance_state_fn = set_balance_state_fn
        self.run_volatility_gate_fn = run_volatility_gate_fn
        self.reset_state_fn = reset_state_fn
        self.get_current_deposit_ratio_fn = get_current_deposit_ratio_fn
        self.sleep_fn = sleep_fn
        self.ensure_wallet_deposit_minimum_fn = ensure_wallet_deposit_minimum_fn
        self.try_recover_unhealthy_balance_state_fn = (
            try_recover_unhealthy_balance_state_fn
        )
        self.deposit_ratio_threshold = deposit_ratio_threshold
        self.deposit_ratio_sleep_sec = deposit_ratio_sleep_sec

    def run(self) -> PreTradeOrchestrationResult:
        balance_state = self.get_balance_state_fn()

        if balance_state is None or balance_state == "changed":
            balance_state = self.reset_state_fn()
            self.set_balance_state_fn(balance_state)
            if balance_state != "ok":
                logger.warning(
                    f"Pre-trade recovery is incomplete (state={balance_state}); "
                    "skipping new trade"
                )
                return PreTradeOrchestrationResult(
                    should_stop=True,
                    balance_state=balance_state,
                )

        if self.run_volatility_gate_fn():
            return PreTradeOrchestrationResult(
                should_stop=True,
                balance_state=balance_state,
            )

        deposit_ratio = self.get_current_deposit_ratio_fn()
        ratio_decision = plan_deposit_ratio_guard(
            deposit_ratio=deposit_ratio,
            threshold=self.deposit_ratio_threshold,
            sleep_seconds=self.deposit_ratio_sleep_sec,
        )
        if ratio_decision.action == "sleep_and_skip":
            logger.info(f"Deposit ratio {deposit_ratio * 100:.4f}% is above threshold")
            self.sleep_fn(ratio_decision.sleep_seconds)
            return PreTradeOrchestrationResult(
                should_stop=True,
                balance_state=self.get_balance_state_fn(),
            )

        if self.ensure_wallet_deposit_minimum_fn():
            return PreTradeOrchestrationResult(
                should_stop=True,
                balance_state=self.get_balance_state_fn(),
            )

        if self.try_recover_unhealthy_balance_state_fn():
            return PreTradeOrchestrationResult(
                should_stop=True,
                balance_state=self.get_balance_state_fn(),
            )

        return PreTradeOrchestrationResult(
            should_stop=False,
            balance_state=self.get_balance_state_fn(),
        )
