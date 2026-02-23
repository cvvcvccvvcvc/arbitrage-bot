"""
Action service for executing spot hedge plan.
"""

from domain.models.spot_hedge import SpotHedgeExecutionResult, SpotHedgePlan


class SpotHedgeActionService:
    def __init__(
        self,
        *,
        exchange,
        rebalance_fn,
        sleep_fn,
        retry_sleep_sec: float,
    ):
        self.exchange = exchange
        self.rebalance_fn = rebalance_fn
        self.sleep_fn = sleep_fn
        self.retry_sleep_sec = retry_sleep_sec

    def execute(self, plan: SpotHedgePlan) -> SpotHedgeExecutionResult:
        if plan.action == "skip":
            return SpotHedgeExecutionResult(
                action="skip",
                reason=plan.reason,
                submitted=False,
                state="ok",
            )

        if plan.action != "hedge":
            raise ValueError(f"Unknown spot hedge action: {plan.action}")

        try:
            hedge_spot_if_needed = getattr(self.exchange, "sell_spot_if_needed", None)
            if hedge_spot_if_needed is None:
                hedge_spot_if_needed = self.exchange.hedge_spot_if_needed

            hedge_exec = hedge_spot_if_needed(plan.wallet_paired_balance)
            if (
                hedge_exec is not None
                and hasattr(hedge_exec, "submitted")
                and not hedge_exec.submitted
                and str(getattr(hedge_exec, "reason", "")).startswith("sell_failed:")
            ):
                raise RuntimeError(hedge_exec.reason)
            return SpotHedgeExecutionResult(
                action="hedge",
                reason="ok",
                submitted=True,
                state="ok",
            )
        except Exception as e:
            self.rebalance_fn()
            self.sleep_fn(self.retry_sleep_sec)
            return SpotHedgeExecutionResult(
                action="hedge",
                reason=f"hedge_failed:{e}",
                submitted=False,
                state="changed",
            )
