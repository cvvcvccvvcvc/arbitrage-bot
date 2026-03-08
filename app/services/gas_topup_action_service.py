"""
Action service for executing a prepared gas top-up plan.
"""

from decimal import Decimal, ROUND_DOWN

from domain.models.gas_topup import GasTopUpExecutionResult, GasTopUpPlan


class GasTopUpActionService:
    def __init__(
        self,
        *,
        exchange,
        scheduler,
        stop_event,
        post_withdraw_sleep_sec: int = 120,
    ):
        self.exchange = exchange
        self.scheduler = scheduler
        self.stop_event = stop_event
        self.post_withdraw_sleep_sec = post_withdraw_sleep_sec

    @staticmethod
    def _extract_received_amount(deal_result) -> float:
        if hasattr(deal_result, "received"):
            return float(deal_result.received)
        return float(deal_result.get("received", 0.0))

    @staticmethod
    def _floor_amount(value: float | Decimal, precision: int = 4) -> float:
        quant = Decimal(f"1e-{precision}")
        normalized = Decimal(str(max(float(value), 0.0)))
        return float(normalized.quantize(quant, rounding=ROUND_DOWN))

    def execute(self, plan: GasTopUpPlan) -> GasTopUpExecutionResult:
        if plan.action == "skip":
            return GasTopUpExecutionResult(
                action="skip",
                reason=plan.reason,
                submitted=False,
                gas_token=plan.gas_token,
                buy_submitted=False,
                bought_amount=0.0,
                withdraw_amount=0.0,
                raw_buy=None,
                raw_withdraw=None,
            )

        if plan.action not in {"withdraw_only", "buy_then_withdraw"}:
            raise ValueError(f"Unknown gas top-up action: {plan.action}")

        if plan.gas_token is None:
            return GasTopUpExecutionResult(
                action="skip",
                reason="missing_gas_token",
                submitted=False,
                gas_token=None,
                buy_submitted=False,
                bought_amount=0.0,
                withdraw_amount=0.0,
                raw_buy=None,
                raw_withdraw=None,
            )

        buy_submitted = False
        bought_amount = 0.0
        raw_buy = None
        if plan.action == "buy_then_withdraw":
            deal_on_exchange = getattr(self.exchange, "deal_on_binance", None)
            if deal_on_exchange is None:
                deal_on_exchange = self.exchange.deal_on_exchange
            raw_buy = deal_on_exchange(
                symbol=plan.buy_symbol,
                quantity=plan.buy_quote_amount_usd,
                asset_to_sell=plan.buy_asset_to_sell,
            )
            bought_amount = self._extract_received_amount(raw_buy)
            buy_submitted = True

        actual_gas_balance = self.exchange.get_balance(
            deposit_or_paired="",
            specific_symbol=plan.gas_token,
        )
        if plan.action == "buy_then_withdraw":
            planned_withdraw_amount = Decimal(str(bought_amount)) * Decimal(
                str(plan.withdraw_share)
            )
        else:
            withdraw_cap = float(plan.withdraw_cap_token or 0.0)
            planned_withdraw_amount = (
                min(actual_gas_balance, withdraw_cap)
                if withdraw_cap > 0
                else actual_gas_balance
            )

        withdraw_amount = self._floor_amount(planned_withdraw_amount, precision=4)
        if withdraw_amount <= 0:
            return GasTopUpExecutionResult(
                action=plan.action,
                reason="zero_withdraw_amount",
                submitted=False,
                gas_token=plan.gas_token,
                buy_submitted=buy_submitted,
                bought_amount=bought_amount,
                withdraw_amount=0.0,
                raw_buy=raw_buy,
                raw_withdraw=None,
            )

        try:
            raw_withdraw = self.exchange.withdraw_asset(
                coin=plan.gas_token,
                amount=withdraw_amount,
            )
        except Exception as e:
            return GasTopUpExecutionResult(
                action=plan.action,
                reason=f"withdraw_failed:{e}",
                submitted=False,
                gas_token=plan.gas_token,
                buy_submitted=buy_submitted,
                bought_amount=bought_amount,
                withdraw_amount=withdraw_amount,
                raw_buy=raw_buy,
                raw_withdraw=None,
            )

        self.scheduler.sleep_stepped(
            self.post_withdraw_sleep_sec,
            self.stop_event,
        )

        return GasTopUpExecutionResult(
            action=plan.action,
            reason=plan.reason,
            submitted=True,
            gas_token=plan.gas_token,
            buy_submitted=buy_submitted,
            bought_amount=bought_amount,
            withdraw_amount=withdraw_amount,
            raw_buy=raw_buy,
            raw_withdraw=raw_withdraw,
        )
