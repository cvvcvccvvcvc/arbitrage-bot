"""
Action service for executing capital sync plans.
"""

from loguru import logger

from domain.models.capital_sync import CapitalSyncExecutionResult, CapitalSyncPlan
from domain.models.exchange import WithdrawDecision
from domain.planners.capital_sync import plan_deposit_token_funding


AUTO_FUND_DEPOSIT_SYMBOLS = {"THEETH", "THEBNB"}
AUTO_FUND_DEPOSIT_TOKENS = {"ETH", "BNB"}
FUNDABLE_WITHDRAW_REASONS = {"insufficient_binance_balance", "below_min_withdraw"}


class CapitalSyncActionService:
    def __init__(self, *, rpc, exchange):
        self.rpc = rpc
        self.exchange = exchange

    @staticmethod
    def _get_explicit_callable(obj, name: str):
        if name in getattr(obj, "__dict__", {}):
            candidate = getattr(obj, name)
            return candidate if callable(candidate) else None

        for cls in type(obj).__mro__:
            if name in getattr(cls, "__dict__", {}):
                candidate = getattr(obj, name)
                return candidate if callable(candidate) else None

        return None

    def _can_auto_fund_deposit(self, plan: CapitalSyncPlan) -> bool:
        symbol = str(getattr(self.exchange, "symbol", "") or "").upper()
        deposit_token = str(getattr(self.exchange, "deposit_token_name", "") or "").upper()
        return (
            symbol in AUTO_FUND_DEPOSIT_SYMBOLS
            and deposit_token in AUTO_FUND_DEPOSIT_TOKENS
            and not plan.is_stable_deposit_token
        )

    def _plan_policy_sync_withdraw(self, plan: CapitalSyncPlan) -> WithdrawDecision:
        return self.exchange.plan_policy_sync_withdraw(
            deposit_or_paired="deposit",
            wallet_balance=plan.wallet_balance_token,
            target_usd=plan.target_usd,
            deadband_usd=plan.deadband_usd,
            min_withdraw_usd=plan.deadband_usd,
        )

    def _maybe_fund_deposit_before_withdraw(
        self,
        *,
        plan: CapitalSyncPlan,
        decision: WithdrawDecision,
    ) -> WithdrawDecision:
        if decision.action != "withdraw" and decision.reason not in FUNDABLE_WITHDRAW_REASONS:
            return decision

        funding_plan = plan_deposit_token_funding(
            enabled=self._can_auto_fund_deposit(plan),
            target_usd=plan.target_usd,
            wallet_usd=plan.wallet_usd,
            exchange_deposit_usd=decision.usd_amount,
            deadband_usd=plan.deadband_usd,
        )
        if funding_plan.action != "buy":
            return decision

        fund_deposit = self._get_explicit_callable(
            self.exchange,
            "fund_deposit_token_for_policy_sync",
        )
        if fund_deposit is None:
            return decision

        try:
            result = fund_deposit(amount_usd=funding_plan.amount_usd)
        except Exception as e:
            logger.warning(f"[Capital Sync] Deposit funding failed: {e}")
            return decision

        if not bool(getattr(result, "submitted", False)):
            logger.info(
                f"[Capital Sync] Deposit funding skipped: "
                f"reason={getattr(result, 'reason', 'unknown')}"
            )
            return decision

        logger.info(
            f"[Capital Sync] Bought {getattr(result, 'token_amount', 0.0):.6f} "
            f"{getattr(self.exchange, 'deposit_token_name', 'deposit')} "
            f"for ${getattr(result, 'usd_amount', 0.0):.2f}. Replanning withdraw."
        )
        return self._plan_policy_sync_withdraw(plan)

    def _execute_policy_sync_withdraw(self, plan: CapitalSyncPlan) -> dict:
        plan_withdraw = self._get_explicit_callable(
            self.exchange,
            "plan_policy_sync_withdraw",
        )
        execute_withdraw = self._get_explicit_callable(
            self.exchange,
            "execute_policy_sync_withdraw",
        )
        if callable(plan_withdraw) and callable(execute_withdraw):
            decision = self._plan_policy_sync_withdraw(plan)
            decision = self._maybe_fund_deposit_before_withdraw(
                plan=plan,
                decision=decision,
            )
            return execute_withdraw(decision)

        withdraw_for_policy_sync = getattr(
            self.exchange,
            "withdraw_token_for_policy_sync",
            None,
        )
        if withdraw_for_policy_sync is None:
            withdraw_for_policy_sync = self.exchange.withdraw_for_policy_sync
        return withdraw_for_policy_sync(
            deposit_or_paired="deposit",
            wallet_balance=plan.wallet_balance_token,
            target_usd=plan.target_usd,
            deadband_usd=plan.deadband_usd,
            min_withdraw_usd=plan.deadband_usd,
        )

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
            native_balance_before = self.rpc.get_native_gas_balance() if wrapped_native_deposit else None
            sync_result = self._execute_policy_sync_withdraw(plan)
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
