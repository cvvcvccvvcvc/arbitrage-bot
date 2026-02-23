"""
Action service for executing hourly capital sync plans.
"""

from domain.models.capital_sync import CapitalSyncExecutionResult, CapitalSyncPlan


class CapitalSyncActionService:
    def __init__(self, *, rpc, exchange):
        self.rpc = rpc
        self.exchange = exchange

    def execute(self, plan: CapitalSyncPlan) -> CapitalSyncExecutionResult:
        if plan.action == "skip":
            return CapitalSyncExecutionResult(
                action="skip",
                reason=plan.reason,
                submitted=False,
                token_amount=0.0,
                usd_amount=0.0,
            )

        if plan.action == "send_excess":
            deposit_price_for_send = (
                None if plan.is_stable_deposit_token else plan.deposit_price_usd
            )
            transfer_result = self.rpc.execute_excess_deposit_transfer(
                max_deposit_amnt=plan.target_usd,
                deposit_token_price_usd=deposit_price_for_send,
                threshold_usd=plan.deadband_usd,
                flush_tail_below_threshold=plan.flush_tail_below_threshold,
            )
            return CapitalSyncExecutionResult(
                action="send" if transfer_result.submitted else "skip",
                reason=transfer_result.reason,
                submitted=bool(transfer_result.submitted),
                token_amount=float(transfer_result.amount_with_decimals),
                usd_amount=float(transfer_result.sent_usd),
            )

        if plan.action == "withdraw_from_exchange":
            withdraw_for_policy_sync = getattr(
                self.exchange,
                "withdraw_token_for_policy_sync",
                None,
            )
            if withdraw_for_policy_sync is None:
                withdraw_for_policy_sync = self.exchange.withdraw_for_policy_sync
            sync_result = withdraw_for_policy_sync(
                deposit_or_paired="deposit",
                wallet_balance=plan.wallet_balance_token,
                target_usd=plan.target_usd,
                deadband_usd=plan.deadband_usd,
                min_withdraw_usd=plan.deadband_usd,
            )
            action = str(sync_result.get("action", "skip"))
            return CapitalSyncExecutionResult(
                action=action,
                reason=str(sync_result.get("reason", "unknown")),
                submitted=action == "withdraw",
                token_amount=float(sync_result.get("token_amount", 0.0)),
                usd_amount=float(sync_result.get("usd_amount", 0.0)),
            )

        raise ValueError(f"Unknown capital sync action: {plan.action}")

