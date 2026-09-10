"""
Trading step orchestration service.
"""

from dataclasses import dataclass
from typing import Callable, Literal

from loguru import logger

from domain.models.trade_plan import TradePlanDecision

ECONOMIC_RETRY_REASONS = frozenset(
    {
        "below_discrepancy_threshold",
        "below_min_expected_pnl",
        "insufficient_ready_reserve",
        "no_executable_size",
    }
)


@dataclass(frozen=True)
class TradingStepInput:
    enable_action_execution: bool


@dataclass(frozen=True)
class TradingStepResult:
    action: Literal[
        "stopped_in_pretrade",
        "planning_failed",
        "plan_rejected",
        "action_disabled",
        "trade_executed",
    ]
    set_long_wait: bool | None
    reason: str | None = None


class TradingStepOrchestrator:
    def __init__(
        self,
        *,
        run_capital_control_fn: Callable[[], None],
        pre_trade_fn: Callable[[], bool],
        get_wallet_deposit_balance_with_decimals_fn: Callable[[], int],
        build_trade_plan_fn: Callable[[int], TradePlanDecision],
        execute_trade_fn: Callable[[TradePlanDecision], None],
    ):
        self.run_capital_control_fn = run_capital_control_fn
        self.pre_trade_fn = pre_trade_fn
        self.get_wallet_deposit_balance_with_decimals_fn = (
            get_wallet_deposit_balance_with_decimals_fn
        )
        self.build_trade_plan_fn = build_trade_plan_fn
        self.execute_trade_fn = execute_trade_fn

    def run(self, step_input: TradingStepInput) -> TradingStepResult:
        self.run_capital_control_fn()

        if self.pre_trade_fn():
            return TradingStepResult(
                action="stopped_in_pretrade",
                set_long_wait=None,
                reason="pre_trade_stop",
            )

        wallet_deposit_with_decimals = int(
            self.get_wallet_deposit_balance_with_decimals_fn()
        )
        try:
            plan = self.build_trade_plan_fn(wallet_deposit_with_decimals)
        except Exception as e:
            logger.warning(f"Planning failed: {e}")
            return TradingStepResult(
                action="planning_failed",
                set_long_wait=True,
                reason=f"{type(e).__name__}:{e}",
            )

        if not plan.accepted:
            return TradingStepResult(
                action="plan_rejected",
                set_long_wait=plan.skip_reason not in ECONOMIC_RETRY_REASONS,
                reason=plan.skip_reason,
            )

        if not step_input.enable_action_execution:
            logger.info("[PLAN RESULT]\n  accepted=true\n  reason=action_disabled")
            return TradingStepResult(
                action="action_disabled",
                set_long_wait=False,
                reason="action_disabled",
            )

        self.execute_trade_fn(plan)
        return TradingStepResult(
            action="trade_executed",
            set_long_wait=False,
            reason=None,
        )
