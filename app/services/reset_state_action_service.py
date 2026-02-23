"""
Action service for executing reset-state flow from a prepared plan.
"""

from domain.models.reset_state import ResetStateExecutionResult, ResetStatePlan


class ResetStateActionService:
    def __init__(
        self,
        *,
        top_up_gas_fn,
        unwind_lp_fn,
        hedge_spot_fn,
        ensure_reserves_state_fn,
    ):
        self.top_up_gas_fn = top_up_gas_fn
        self.unwind_lp_fn = unwind_lp_fn
        self.hedge_spot_fn = hedge_spot_fn
        self.ensure_reserves_state_fn = ensure_reserves_state_fn

    def execute(self, plan: ResetStatePlan) -> ResetStateExecutionResult:
        if plan.action != "run":
            raise ValueError(f"Unknown reset-state action: {plan.action}")

        if plan.should_top_up_gas:
            self.top_up_gas_fn()

        if not self.unwind_lp_fn():
            return ResetStateExecutionResult(
                action="run",
                reason="lp_unwind_failed",
                submitted=False,
                state=False,
            )

        hedge_result = self.hedge_spot_fn()
        if hedge_result == "changed":
            return ResetStateExecutionResult(
                action="run",
                reason="hedge_changed_state",
                submitted=True,
                state="changed",
            )

        state = self.ensure_reserves_state_fn()
        return ResetStateExecutionResult(
            action="run",
            reason="ok",
            submitted=state == "ok",
            state=state,
        )

