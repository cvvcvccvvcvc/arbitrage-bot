"""
Action service for executing rebalance plan.
"""

from typing import Callable

from domain.models.rebalance import RebalanceExecutionResult, RebalancePlan


class RebalanceActionService:
    def __init__(
        self,
        *,
        rpc,
        exchange,
        resolve_deposit_token_price_usd_fn: Callable[[], float],
    ):
        self.rpc = rpc
        self.exchange = exchange
        self.resolve_deposit_token_price_usd_fn = resolve_deposit_token_price_usd_fn

    def execute(self, plan: RebalancePlan) -> RebalanceExecutionResult:
        if plan.action not in {"paired_only", "paired_and_deposit"}:
            raise ValueError(f"Unknown rebalance action: {plan.action}")

        deposit_token_price_usd = (
            self.resolve_deposit_token_price_usd_fn() if plan.requires_deposit_price_usd else None
        )
        self.rpc.deposit_to_binance(
            deposit_or_paired="paired",
            deposit_token_price_usd=deposit_token_price_usd,
        )

        if plan.action == "paired_only":
            return RebalanceExecutionResult(
                action="paired_only",
                reason="paired_rebalanced",
                submitted=True,
            )

        withdraw_for_rebalance = getattr(self.exchange, "withdraw_token_from_binance", None)
        if withdraw_for_rebalance is None:
            withdraw_for_rebalance = self.exchange.withdraw_for_rebalance
        withdraw_for_rebalance(
            deposit_or_paired="deposit",
            wallet_balance=plan.wallet_balance_token,
            max_deposit_amnt=plan.max_deposit_amnt,
        )
        return RebalanceExecutionResult(
            action="paired_and_deposit",
            reason="full_rebalanced",
            submitted=True,
        )
