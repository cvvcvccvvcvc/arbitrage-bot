"""
Action service for executing hourly capital sync plans.
"""

from domain.models.capital_sync import CapitalSyncExecutionResult, CapitalSyncPlan


class CapitalSyncActionService:
    def __init__(self, *, rpc, exchange):
        self.rpc = rpc
        self.exchange = exchange

    def execute(self, plan: CapitalSyncPlan) -> CapitalSyncExecutionResult:
        wrapped_native_deposit = getattr(
            self.rpc,
            "is_wrapped_native_deposit_token",
            lambda: False,
        )()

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
            native_balance_before = self.rpc.get_native_gas_balance() if wrapped_native_deposit else None
            sync_result = withdraw_for_policy_sync(
                deposit_or_paired="deposit",
                wallet_balance=plan.wallet_balance_token,
                target_usd=plan.target_usd,
                deadband_usd=plan.deadband_usd,
                min_withdraw_usd=plan.deadband_usd,
            )
            action = str(sync_result.get("action", "skip"))
            reason = str(sync_result.get("reason", "unknown"))
            submitted = action == "withdraw"
            if submitted and wrapped_native_deposit:
                wrap_result = self.rpc.execute_sync_wrapped_native_deposit(
                    native_balance_before_with_decimals=native_balance_before,
                    wait_for_incoming=True,
                )
                if not wrap_result.submitted:
                    reason = f"deposit_sync_failed:{wrap_result.reason}"
                    submitted = False
            return CapitalSyncExecutionResult(
                action=action,
                reason=reason,
                submitted=submitted,
                token_amount=float(sync_result.get("token_amount", 0.0)),
                usd_amount=float(sync_result.get("usd_amount", 0.0)),
            )

        raise ValueError(f"Unknown capital sync action: {plan.action}")
