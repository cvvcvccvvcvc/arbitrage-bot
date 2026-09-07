"""
Action service for executing capital sync plans.
"""

from loguru import logger

from app.ports.exchange import ExchangePort
from app.ports.rpc import RpcPort
from domain.models.capital_sync import CapitalSyncExecutionResult, CapitalSyncPlan
from domain.models.exchange import DepositFundingExecutionResult, WithdrawDecision
from domain.planners.capital_sync import plan_deposit_token_funding


AUTO_FUND_DEPOSIT_SYMBOLS = {"THEETH", "THEBNB"}
AUTO_FUND_DEPOSIT_TOKENS = {"ETH", "BNB"}
FUNDABLE_WITHDRAW_REASONS = {"insufficient_binance_balance", "below_min_withdraw"}


class CapitalSyncActionService:
    def __init__(self, *, rpc: RpcPort, exchange: ExchangePort):
        self.rpc = rpc
        self.exchange = exchange

    def _can_auto_fund_deposit(self, plan: CapitalSyncPlan) -> bool:
        symbol = str(getattr(self.exchange, "symbol", "") or "").upper()
        deposit_token = str(getattr(self.exchange, "deposit_token_name", "") or "").upper()
        return (
            symbol in AUTO_FUND_DEPOSIT_SYMBOLS
            and deposit_token in AUTO_FUND_DEPOSIT_TOKENS
            and not plan.is_stable_deposit_token
        )

    def _plan_policy_sync_withdraw(self, plan: CapitalSyncPlan) -> WithdrawDecision:
        decision = self.exchange.plan_policy_sync_withdraw(
            deposit_or_paired="deposit",
            wallet_balance=plan.wallet_balance_token,
            target_usd=plan.target_usd,
            deadband_usd=plan.deadband_usd,
            min_withdraw_usd=plan.deadband_usd,
        )
        if not isinstance(decision, WithdrawDecision):
            raise TypeError("plan_policy_sync_withdraw must return WithdrawDecision")
        return decision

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

        fund_deposit = self.exchange.fund_deposit_token_for_policy_sync
        if not callable(fund_deposit):
            raise TypeError("fund_deposit_token_for_policy_sync must be callable")

        try:
            result = fund_deposit(amount_usd=funding_plan.amount_usd)
        except Exception as e:
            logger.warning(f"[Capital Sync] Deposit funding failed: {e}")
            return decision

        if not isinstance(result, DepositFundingExecutionResult):
            raise TypeError("fund_deposit_token_for_policy_sync must return DepositFundingExecutionResult")
        if not result.submitted:
            logger.info(
                f"[Capital Sync] Deposit funding skipped: "
                f"reason={result.reason}"
            )
            return decision

        logger.info(
            f"[Capital Sync] Bought {result.token_amount:.6f} "
            f"{self.exchange.deposit_token_name} "
            f"for ${result.usd_amount:.2f}. Replanning withdraw."
        )
        return self._plan_policy_sync_withdraw(plan)

    def _execute_policy_sync_withdraw(
        self,
        plan: CapitalSyncPlan,
        *,
        retain_until_destination: bool,
    ) -> dict:
        execute_withdraw = self.exchange.execute_policy_sync_withdraw
        if not callable(execute_withdraw):
            raise TypeError("execute_policy_sync_withdraw must be callable")
        decision = self._plan_policy_sync_withdraw(plan)
        decision = self._maybe_fund_deposit_before_withdraw(
            plan=plan,
            decision=decision,
        )
        return execute_withdraw(
            decision,
            retain_until_destination=retain_until_destination,
        )

    def _destination_confirmation(self, sync_result: dict):
        complete = getattr(self.exchange, "confirm_withdrawal_action", None)
        if not callable(complete):
            raise TypeError("confirm_withdrawal_action must be callable")
        raw = sync_result.get("raw")
        operation_id = raw.get("action_operation_id") if isinstance(raw, dict) else None
        if not isinstance(operation_id, str) or not operation_id:
            raise RuntimeError("Accepted withdrawal is missing its durable action identity")
        return lambda: complete(operation_id)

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
            if wrapped_native_deposit and not callable(
                getattr(self.exchange, "confirm_withdrawal_action", None)
            ):
                raise TypeError("confirm_withdrawal_action must be callable")
            sync_result = self._execute_policy_sync_withdraw(
                plan,
                retain_until_destination=wrapped_native_deposit,
            )
            action = str(sync_result.get("action", "skip"))
            reason = str(sync_result.get("reason", "unknown"))
            submitted = action == "withdraw"
            if submitted and wrapped_native_deposit:
                confirm_destination = self._destination_confirmation(sync_result)
                wrap_result = self.rpc.execute_sync_wrapped_native_deposit(
                    native_balance_before_with_decimals=native_balance_before,
                    wait_for_incoming=True,
                    on_incoming_observed=confirm_destination,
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
