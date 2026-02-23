"""
Action service for executing reserve-recovery plans.
"""

from domain.models.reserve_recovery import (
    ReserveRecoveryExecutionResult,
    ReserveRecoveryPlan,
)


class ReserveRecoveryActionService:
    def __init__(self, *, rebalance_fn):
        self.rebalance_fn = rebalance_fn

    def execute(self, plan: ReserveRecoveryPlan) -> ReserveRecoveryExecutionResult:
        if plan.action == "ok":
            return ReserveRecoveryExecutionResult(
                action="ok",
                reason=plan.reason,
                submitted=False,
                state="ok",
            )

        if plan.action != "rebalance":
            raise ValueError(f"Unknown reserve recovery action: {plan.action}")

        try:
            submitted = bool(self.rebalance_fn())
            return ReserveRecoveryExecutionResult(
                action="rebalance",
                reason="ok" if submitted else "rebalance_returned_false",
                submitted=submitted,
                state="ok" if submitted else False,
            )
        except Exception as e:
            return ReserveRecoveryExecutionResult(
                action="rebalance",
                reason=f"rebalance_exception:{e}",
                submitted=False,
                state=False,
            )
