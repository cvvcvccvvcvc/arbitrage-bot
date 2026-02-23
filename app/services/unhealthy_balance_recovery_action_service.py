"""
Action service for recovering unhealthy balance state.
"""

from domain.models.pre_trade import (
    UnhealthyBalanceRecoveryDecision,
    UnhealthyBalanceRecoveryExecutionResult,
)


class UnhealthyBalanceRecoveryActionService:
    def __init__(self, *, rebalance_fn):
        self.rebalance_fn = rebalance_fn

    def execute(
        self,
        decision: UnhealthyBalanceRecoveryDecision,
    ) -> UnhealthyBalanceRecoveryExecutionResult:
        if decision.action == "continue":
            return UnhealthyBalanceRecoveryExecutionResult(
                action="continue",
                reason=decision.reason,
                should_stop=False,
                set_long_wait=False,
                new_balance_state=None,
            )

        if decision.action != "retry_rebalance":
            raise ValueError(f"Unknown unhealthy balance action: {decision.action}")

        try:
            rebalance_result = self.rebalance_fn()
        except Exception as e:
            return UnhealthyBalanceRecoveryExecutionResult(
                action="retry_rebalance",
                reason=f"rebalance_exception:{e}",
                should_stop=True,
                set_long_wait=True,
                new_balance_state=None,
            )

        if rebalance_result:
            return UnhealthyBalanceRecoveryExecutionResult(
                action="retry_rebalance",
                reason="rebalance_success",
                should_stop=False,
                set_long_wait=True,
                new_balance_state="ok",
            )

        return UnhealthyBalanceRecoveryExecutionResult(
            action="retry_rebalance",
            reason="rebalance_failed",
            should_stop=True,
            set_long_wait=True,
            new_balance_state=None,
        )
