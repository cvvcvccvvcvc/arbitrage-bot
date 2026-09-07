"""
Action service for executing rebalance plan.
"""

from numbers import Real
from typing import Callable

from app.ports.exchange import ExchangePort
from app.ports.rpc import RpcPort
from domain.models.rebalance import RebalanceExecutionResult, RebalancePlan


class RebalanceActionService:
    def __init__(
        self,
        *,
        rpc: RpcPort,
        exchange: ExchangePort,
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
        if plan.action == "paired_and_deposit" and not callable(self.exchange.withdraw_for_rebalance):
            raise TypeError("withdraw_for_rebalance must be callable")
        wrapped_native_deposit = getattr(
            self.rpc,
            "is_wrapped_native_deposit_token",
            lambda: False,
        )()
        if wrapped_native_deposit and not callable(
            getattr(self.exchange, "confirm_withdrawal_action", None)
        ):
            raise TypeError("confirm_withdrawal_action must be callable")

        deposit_token_price_usd = (
            self.resolve_deposit_token_price_usd_fn() if plan.requires_deposit_price_usd else None
        )
        paired_transfer_kwargs = dict(
            deposit_or_paired="paired",
            deposit_token_price_usd=deposit_token_price_usd,
        )
        if getattr(self.rpc, "is_wrapped_native_paired_token", lambda: False)():
            paired_transfer_kwargs["paired_token_price_in_deposit"] = self.exchange.get_price()
        paired_transfer_result = self.rpc.execute_deposit_to_binance(
            **paired_transfer_kwargs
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

        native_balance_before = self.rpc.get_native_gas_balance() if wrapped_native_deposit else None
        withdraw_result = self.exchange.withdraw_for_rebalance(
            deposit_or_paired="deposit",
            wallet_balance=plan.wallet_balance_token,
            max_deposit_amnt=plan.max_deposit_amnt,
            retain_until_destination=wrapped_native_deposit,
        )
        if getattr(withdraw_result, "submitted", False) and wrapped_native_deposit:
            raw = getattr(withdraw_result, "raw", None)
            operation_id = raw.get("action_operation_id") if isinstance(raw, dict) else None
            if not isinstance(operation_id, str) or not operation_id:
                raise RuntimeError("Accepted withdrawal is missing its durable action identity")
            sync_result = self.rpc.execute_sync_wrapped_native_deposit(
                native_balance_before_with_decimals=native_balance_before,
                wait_for_incoming=True,
                on_incoming_observed=lambda: self.exchange.confirm_withdrawal_action(
                    operation_id
                ),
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
