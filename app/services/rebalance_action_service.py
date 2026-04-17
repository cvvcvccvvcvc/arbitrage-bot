"""
Action service for executing rebalance plan.
"""

from numbers import Real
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

    @staticmethod
    def _extract_paired_sent_amount(transfer_result) -> float:
        amount_token = getattr(transfer_result, "amount_token", 0.0)
        if not isinstance(amount_token, Real):
            return 0.0
        return max(float(amount_token), 0.0)

    def execute(self, plan: RebalancePlan) -> RebalanceExecutionResult:
        if plan.action not in {"paired_only", "paired_and_deposit"}:
            raise ValueError(f"Unknown rebalance action: {plan.action}")
        wrapped_native_deposit = getattr(
            self.rpc,
            "is_wrapped_native_deposit_token",
            lambda: False,
        )()

        deposit_token_price_usd = (
            self.resolve_deposit_token_price_usd_fn() if plan.requires_deposit_price_usd else None
        )
        paired_transfer_result = self.rpc.deposit_to_binance(
            deposit_or_paired="paired",
            deposit_token_price_usd=deposit_token_price_usd,
        )
        paired_sent_amount_token = self._extract_paired_sent_amount(
            paired_transfer_result
        )

        if plan.action == "paired_only":
            return RebalanceExecutionResult(
                action="paired_only",
                reason="paired_rebalanced",
                submitted=True,
                paired_sent_amount_token=paired_sent_amount_token,
            )

        withdraw_for_rebalance = getattr(self.exchange, "withdraw_token_from_binance", None)
        if withdraw_for_rebalance is None:
            withdraw_for_rebalance = self.exchange.withdraw_for_rebalance
        native_balance_before = self.rpc.get_native_gas_balance() if wrapped_native_deposit else None
        withdraw_result = withdraw_for_rebalance(
            deposit_or_paired="deposit",
            wallet_balance=plan.wallet_balance_token,
            max_deposit_amnt=plan.max_deposit_amnt,
        )
        if getattr(withdraw_result, "submitted", False) and wrapped_native_deposit:
            sync_result = self.rpc.execute_sync_wrapped_native_deposit(
                native_balance_before_with_decimals=native_balance_before,
                wait_for_incoming=True,
            )
            if not sync_result.submitted:
                return RebalanceExecutionResult(
                    action="paired_and_deposit",
                    reason=f"deposit_sync_failed:{sync_result.reason}",
                    submitted=False,
                )
        return RebalanceExecutionResult(
            action="paired_and_deposit",
            reason="full_rebalanced",
            submitted=True,
            paired_sent_amount_token=paired_sent_amount_token,
        )
