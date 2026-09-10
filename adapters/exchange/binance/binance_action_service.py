"""
Action-side Binance service: order execution and withdrawals.
"""

import math
from decimal import Decimal

from loguru import logger

from adapters.exchange.binance.planner import (
    build_market_order_request,
    plan_market_sell_route,
    plan_spot_hedge_sell,
    plan_withdraw_for_rebalance,
    plan_withdraw_for_policy_sync,
    round_quote,
)
from domain.models.exchange import (
    DepositFundingExecutionResult,
    ExchangeResidual,
    HedgeSellDecision,
    OrderFill,
    RebalanceWithdrawDecision,
    RebalanceWithdrawExecutionResult,
    SellExecutionResult,
    SellRoutePlan,
    SpotHedgeSellExecutionResult,
    WithdrawDecision,
)


class BinanceActionService:
    STABLE_DEPOSIT_TOKENS = {"USDT", "USDC"}
    POLICY_SYNC_FUNDING_QUOTES = ("USDT", "USDC")
    POLICY_SYNC_MIN_BUY_USD = 10.0
    def _init_action_service(self, *, gateway, order_executor) -> None:
        self.gateway = gateway
        self.order_executor = order_executor

    @classmethod
    def _is_stable_token(cls, token_name: str | None) -> bool:
        return str(token_name or "").upper() in cls.STABLE_DEPOSIT_TOKENS

    @staticmethod
    def _fill_amount(fill: OrderFill, *, received: bool) -> Decimal:
        raw = fill.raw or {}
        if raw.get("side") in {"BUY", "SELL"}:
            quote = received == (raw["side"] == "SELL")
            key = "cummulativeQuoteQty" if quote else "executedQty"
            return Decimal(str(raw[key]))
        return Decimal(str(fill.received if received else fill.sold))

    @staticmethod
    def _received_fee(fill: OrderFill) -> Decimal:
        raw_fills = (fill.raw or {}).get("fills")
        if raw_fills is not None:
            return sum((
                Decimal(str(row["commission"])) for row in raw_fills
                if row["commissionAsset"].upper() == fill.received_asset.upper()
            ), Decimal("0"))
        return sum((
            Decimal(str(fee.amount)) for fee in fill.fees
            if fee.asset.upper() == fill.received_asset.upper()
        ), Decimal("0"))

    def _resolve_sell_route_leg_amount(self, *, leg, input_quantity, deal_results) -> Decimal:
        if leg.amount_source == "input":
            return float(input_quantity) * float(leg.amount_multiplier)

        if leg.amount_source != "previous_received":
            raise ValueError(f"Unknown route leg amount_source: {leg.amount_source}")

        if not deal_results:
            raise RuntimeError("Route leg requires previous result, but none exists")

        previous = deal_results[-1]
        received_fee = self._received_fee(previous)
        planned_amount = max(
            (
                self._fill_amount(previous, received=True) - received_fee
            )
            * Decimal(str(leg.amount_multiplier)),
            Decimal("0"),
        )
        try:
            free_balance = Decimal(str(
                self.get_balance(
                    deposit_or_paired=None,
                    specific_symbol=leg.asset_to_sell,
                )
            ))
        except Exception as e:
            logger.warning(
                f"Failed to fetch intermediate {leg.asset_to_sell} balance before route leg: {e}"
            )
            return planned_amount
        if not free_balance.is_finite() or free_balance < 0:
            raise ValueError("Invalid intermediate free balance")
        return max(min(planned_amount, free_balance), Decimal("0"))

    def _validate_sell_route(self, route_plan: SellRoutePlan) -> None:
        legs = route_plan.legs
        if not 1 <= len(legs) <= 2:
            raise ValueError("Sell route must contain one or two legs")
        if (
            legs[0].amount_source != "input"
            or legs[0].asset_to_sell != self.paired_token_name
            or any(leg.amount_multiplier != 1.0 for leg in legs)
            or (len(legs) == 2 and legs[1].amount_source != "previous_received")
        ):
            raise ValueError("Invalid sell route funding contract")

        signatures = {
            ((str(self.symbol).upper(), self.paired_token_name.upper(), "input"),)
        }
        configured_routes = (
            (
                getattr(self, "main_pair", ""),
                getattr(self, "additional_pair", ""),
                getattr(self, "additional_token_name", ""),
            ),
            (
                getattr(self, "alternative_main_pair", ""),
                getattr(self, "alternative_additional_pair", ""),
                getattr(self, "alternative_token_name", ""),
            ),
        )
        for first_symbol, second_symbol, intermediate_asset in configured_routes:
            if first_symbol and second_symbol and intermediate_asset:
                signatures.add((
                    (str(first_symbol).upper(), self.paired_token_name.upper(), "input"),
                    (str(second_symbol).upper(), str(intermediate_asset).upper(), "previous_received"),
                ))
        actual = tuple(
            (leg.symbol.upper(), leg.asset_to_sell.upper(), leg.amount_source)
            for leg in legs
        )
        if actual not in signatures:
            raise ValueError("Sell route does not match a configured exchange route")

    def market_sell(
        self,
        quantity,
        route_plan: SellRoutePlan | None = None,
    ) -> SellExecutionResult:
        if route_plan is None:
            route_plan = plan_market_sell_route(
                symbol=self.symbol,
                paired_token_name=self.paired_token_name,
                additional_pair=self.additional_pair,
                main_pair=self.main_pair,
                additional_token_name=getattr(self, "additional_token_name", None),
                taker_fee_main=getattr(self, "taker_fee_main", 0.0),
                taker_fee_additional=getattr(self, "taker_fee_additional", 0.0),
            )

        self._validate_sell_route(route_plan)
        deal_results: list[OrderFill] = []
        skip_reason = None
        for leg_number, leg in enumerate(route_plan.legs, start=1):
            try:
                leg_amount = self._resolve_sell_route_leg_amount(
                    leg=leg,
                    input_quantity=quantity,
                    deal_results=deal_results,
                )
                deal_result = self.deal_on_binance(
                    symbol=leg.symbol,
                    quantity=leg_amount,
                    asset_to_sell=leg.asset_to_sell,
                )
                if not isinstance(deal_result, OrderFill):
                    raise TypeError("deal_on_binance must return OrderFill")
                expected_received_asset = (
                    route_plan.legs[leg_number].asset_to_sell
                    if leg_number < len(route_plan.legs)
                    else self.deposit_token_name
                )
                if (
                    deal_result.sold_asset != leg.asset_to_sell
                    or deal_result.received_asset != expected_received_asset
                ):
                    raise ValueError(f"Route leg {leg_number} returned mismatched fill assets")
            except Exception as error:
                if not deal_results:
                    raise
                # Preserve the confirmed first fill. The failed request may
                # still have executed, so do not submit another route leg.
                skip_reason = f"route_leg_{leg_number}_failed:{error}"
                logger.warning(skip_reason)
                break
            deal_results.append(deal_result)
            logger.info(
                f"Продал на бинансе {deal_result.sold:.4f} {deal_result.sold_asset} "
                f"за {deal_result.received:.4f} {deal_result.received_asset}"
            )
            if not deal_result.completed:
                skip_reason = f"route_leg_{leg_number}_incomplete"
                break

        first_leg = deal_results[0]
        last_leg = deal_results[-1]
        # Intermediate proceeds are retained in raw; only confirmed proceeds
        # in the final deposit asset may be added to a split sale's total.
        received = last_leg.received if last_leg.received_asset == self.deposit_token_name else 0.0
        fees_in_proceeds = ()
        residuals = ()
        if len(deal_results) == 2 and last_leg.sold > 0 and received > 0:
            fees_in_proceeds = tuple(
                fee for fee in first_leg.fees if fee.asset == first_leg.received_asset
            )
            residual = max(
                self._fill_amount(first_leg, received=True) - self._received_fee(first_leg)
                - self._fill_amount(last_leg, received=False), Decimal("0")
            )
            if residual > 0:
                residuals = (ExchangeResidual(
                    asset=first_leg.received_asset,
                    amount=float(residual),
                    deposit_value=float(residual * self._fill_amount(last_leg, received=True)
                                        / self._fill_amount(last_leg, received=False)),
                ),)
        return SellExecutionResult(
            sold=first_leg.sold,
            received=received,
            sold_asset=self.paired_token_name,
            received_asset=self.deposit_token_name,
            raw=first_leg.raw,
            raw1=last_leg.raw if len(deal_results) > 1 else None,
            executed=first_leg.sold > 0,
            skip_reason=skip_reason,
            fees=tuple(fee for result in deal_results for fee in result.fees),
            fees_in_proceeds=fees_in_proceeds,
            intermediate_residuals=residuals,
        )

    def deal_on_exchange(self, symbol, quantity, asset_to_sell) -> OrderFill:
        symbol_meta = self.get_symbol_meta(symbol)
        order_request = build_market_order_request(
            symbol_meta=symbol_meta,
            amount_to_sell=Decimal(str(quantity)),
            asset_to_sell=asset_to_sell,
        )
        normalized = self.order_executor.execute_market_order(order_request)
        logger.info(
            f"Swap {normalized.sold:.6f} {normalized.sold_asset} → "
            f"{normalized.received:.6f} {normalized.received_asset}"
        )
        return normalized

    def deal_on_binance(self, symbol, quantity, asset_to_sell) -> OrderFill:
        """Compatibility wrapper for legacy call sites."""
        return self.deal_on_exchange(symbol=symbol, quantity=quantity, asset_to_sell=asset_to_sell)

    def _safe_policy_sync_quote_amount(
        self,
        *,
        quote_asset: str,
        requested_quote_amount: float,
        symbol: str,
    ) -> Decimal:
        quote_free = Decimal(
            str(self.get_balance(deposit_or_paired=None, specific_symbol=quote_asset))
        )
        safe_quote_free = quote_free * Decimal("0.999") - Decimal("0.01")
        if safe_quote_free <= 0:
            return Decimal("0")

        requested = Decimal(str(max(float(requested_quote_amount), 0.0)))
        symbol_meta = self.get_symbol_meta(symbol)
        return round_quote(min(requested, safe_quote_free), symbol_meta.quote_precision)

    def fund_deposit_token_for_policy_sync(
        self,
        *,
        amount_usd: float,
        min_order_usd: float = POLICY_SYNC_MIN_BUY_USD,
    ) -> DepositFundingExecutionResult:
        deposit_token = str(self.deposit_token_name or "").upper()
        if self._is_stable_token(deposit_token):
            return DepositFundingExecutionResult(
                action="skip",
                reason="stable_deposit_token",
                submitted=False,
                token_amount=0.0,
                usd_amount=0.0,
            )

        remaining_usd = Decimal(str(max(float(amount_usd), 0.0)))
        min_order = Decimal(str(float(min_order_usd)))
        if remaining_usd < min_order:
            return DepositFundingExecutionResult(
                action="skip",
                reason="below_min_buy",
                submitted=False,
                token_amount=0.0,
                usd_amount=0.0,
            )

        total_spent = 0.0
        total_received = 0.0
        raw_orders = []
        used_quotes = []
        funding_failure = None

        for quote_asset in self.POLICY_SYNC_FUNDING_QUOTES:
            if remaining_usd < min_order:
                break

            symbol = f"{deposit_token}{quote_asset}"
            try:
                quote_amount = self._safe_policy_sync_quote_amount(
                    quote_asset=quote_asset,
                    requested_quote_amount=float(remaining_usd),
                    symbol=symbol,
                )
            except Exception as e:
                logger.warning(
                    f"[Capital Sync] Unable to prepare {symbol} buy for "
                    f"{deposit_token} funding: {e}"
                )
                continue

            if quote_amount < min_order:
                logger.info(
                    f"[Capital Sync] {quote_asset} balance too small for "
                    f"{deposit_token} funding: effective={float(quote_amount):.2f}, "
                    f"min={float(min_order_usd):.2f}"
                )
                continue

            try:
                fill = self.deal_on_exchange(
                    symbol=symbol,
                    quantity=float(quote_amount),
                    asset_to_sell=quote_asset,
                )
            except Exception as e:
                logger.warning(
                    f"[Capital Sync] Failed to buy {deposit_token} via {symbol}: {e}"
                )
                funding_failure = f"buy_failed:{e}"
                break

            total_spent += float(fill.sold)
            total_received += float(fill.received)
            raw_orders.append(fill.raw)
            used_quotes.append(quote_asset)
            remaining_usd = max(Decimal("0"), remaining_usd - Decimal(str(fill.sold)))
            if not fill.completed:
                funding_failure = "order_incomplete"
                break

        if total_spent <= 0:
            return DepositFundingExecutionResult(
                action="skip",
                reason=funding_failure or "insufficient_quote_balance",
                submitted=False,
                token_amount=0.0,
                usd_amount=0.0,
            )

        return DepositFundingExecutionResult(
            action="buy",
            reason=funding_failure or "ok",
            submitted=True,
            token_amount=total_received,
            usd_amount=total_spent,
            quote_asset="+".join(used_quotes),
            raw=raw_orders,
        )

    def withdraw_asset(
        self,
        coin,
        amount,
        address=None,
        network=None,
        retain_until_destination=False,
    ):
        return self.gateway.withdraw(
            coin=coin,
            address=address or self.MY_ADDRESS,
            amount=amount,
            network=network or self.network,
            retain_until_destination=retain_until_destination,
        )

    def confirm_withdrawal_action(self, operation_id):
        self.gateway.confirm_withdrawal(operation_id)

    def plan_rebalance_withdraw(
        self,
        *,
        deposit_or_paired,
        wallet_balance,
        max_deposit_amnt=None,
    ) -> RebalanceWithdrawDecision:
        if deposit_or_paired not in ["deposit", "paired"]:
            raise ValueError("deposit_or_paired должен быть 'deposit' или 'paired'")

        effective_max_deposit = (
            max_deposit_amnt if max_deposit_amnt is not None else self.config.max_deposit_amnt
        )
        token_price_usd = 1.0
        deposit_is_not_stable = deposit_or_paired == "deposit" and not self._is_stable_token(
            self.deposit_token_name
        )
        if deposit_is_not_stable:
            try:
                token_price_usd = self.get_token_price_usd(self.deposit_token_name)
            except Exception as e:
                logger.warning(f"Failed to resolve deposit token USD price for rebalance: {e}")
                return RebalanceWithdrawDecision(
                    action="skip",
                    reason="invalid_price",
                    token_amount=0.0,
                    usd_amount=0.0,
                    need_withdraw=0.0,
                    balance_binance=0.0,
                )
            effective_max_deposit = effective_max_deposit / token_price_usd

        return plan_withdraw_for_rebalance(
            wallet_balance=wallet_balance,
            target_token_balance=effective_max_deposit,
            binance_balance=self.get_balance(deposit_or_paired),
            token_price_usd=token_price_usd,
            min_withdraw_usd=500.0,
            precision=6,
        )

    def execute_rebalance_withdraw(
        self,
        *,
        deposit_or_paired,
        decision: RebalanceWithdrawDecision,
        retain_until_destination=False,
    ) -> RebalanceWithdrawExecutionResult:
        token_name = self.deposit_token_name if deposit_or_paired == "deposit" else self.paired_token_name

        logger.debug(
            f"На бинансе {decision.balance_binance:.3f}. "
            f"Надо вывести {decision.need_withdraw:.3f}. "
            f"Выводим только {decision.token_amount:.3f}"
        )

        if decision.action != "withdraw":
            logger.info("Нет токенов. Нечего выводить c Binance")
            return RebalanceWithdrawExecutionResult(
                action=decision.action,
                reason=decision.reason,
                token_amount=decision.token_amount,
                usd_amount=decision.usd_amount,
                submitted=False,
                raw=None,
            )

        logger.info(f"Withdraw {decision.token_amount:.2f} {token_name} from Binance")
        try:
            raw = self.withdraw_asset(
                coin=token_name,
                amount=decision.token_amount,
                retain_until_destination=retain_until_destination,
            )
            return RebalanceWithdrawExecutionResult(
                action="withdraw",
                reason=decision.reason,
                token_amount=decision.token_amount,
                usd_amount=decision.usd_amount,
                submitted=True,
                raw=raw,
            )
        except Exception as e:
            logger.warning(f"Withdraw failed: {e}")
            return RebalanceWithdrawExecutionResult(
                action="skip",
                reason=f"withdraw_failed:{e}",
                token_amount=decision.token_amount,
                usd_amount=decision.usd_amount,
                submitted=False,
                raw=None,
            )

    def withdraw_for_rebalance(
        self,
        deposit_or_paired,
        wallet_balance,
        max_deposit_amnt=None,
        retain_until_destination=False,
    ) -> RebalanceWithdrawExecutionResult:
        decision = self.plan_rebalance_withdraw(
            deposit_or_paired=deposit_or_paired,
            wallet_balance=wallet_balance,
            max_deposit_amnt=max_deposit_amnt,
        )
        return self.execute_rebalance_withdraw(
            deposit_or_paired=deposit_or_paired,
            decision=decision,
            retain_until_destination=retain_until_destination,
        )

    def withdraw_token_from_binance(
        self,
        deposit_or_paired,
        wallet_balance,
        max_deposit_amnt=None,
    ) -> RebalanceWithdrawExecutionResult:
        return self.withdraw_for_rebalance(
            deposit_or_paired=deposit_or_paired,
            wallet_balance=wallet_balance,
            max_deposit_amnt=max_deposit_amnt,
        )

    def plan_policy_sync_withdraw(
        self,
        *,
        deposit_or_paired,
        wallet_balance,
        target_usd,
        deadband_usd=100,
        min_withdraw_usd=100,
    ) -> WithdrawDecision:
        if deposit_or_paired != "deposit":
            return WithdrawDecision(
                action="skip",
                reason="unsupported_asset",
                token_amount=0.0,
                usd_amount=0.0,
            )

        balance_binance = self.get_balance(deposit_or_paired)
        price = 1.0
        if not self._is_stable_token(self.deposit_token_name):
            try:
                price = self.get_token_price_usd(self.deposit_token_name)
            except Exception as e:
                logger.warning(f"Failed to resolve deposit token USD price for policy sync: {e}")
                return WithdrawDecision(
                    action="skip",
                    reason="invalid_price",
                    token_amount=0.0,
                    usd_amount=0.0,
                )

        return plan_withdraw_for_policy_sync(
            wallet_balance=wallet_balance,
            target_usd=target_usd,
            binance_balance=balance_binance,
            price_usd=price,
            deadband_usd=deadband_usd,
            min_withdraw_usd=min_withdraw_usd,
            precision=6,
        )

    def execute_policy_sync_withdraw(
        self,
        decision: WithdrawDecision,
        retain_until_destination=False,
    ) -> dict:
        if decision.action != "withdraw":
            return {
                "action": decision.action,
                "reason": decision.reason,
                "token_amount": decision.token_amount,
                "usd_amount": decision.usd_amount,
            }

        token_amount = decision.token_amount
        usd_amount = decision.usd_amount
        try:
            logger.info(
                f"[Capital Sync] Withdraw {token_amount:.6f} {self.deposit_token_name} "
                f"(~${usd_amount:.2f}) from Binance"
            )
            raw = self.withdraw_asset(
                coin=self.deposit_token_name,
                amount=token_amount,
                retain_until_destination=retain_until_destination,
            )
            return {
                "action": decision.action,
                "reason": decision.reason,
                "token_amount": token_amount,
                "usd_amount": usd_amount,
                "raw": raw,
            }
        except Exception as e:
            logger.warning(f"[Capital Sync] Withdraw failed: {e}")
            return {
                "action": "skip",
                "reason": f"withdraw_failed:{e}",
                "token_amount": token_amount,
                "usd_amount": usd_amount,
                "raw": None,
            }

    def withdraw_for_policy_sync(
        self,
        deposit_or_paired,
        wallet_balance,
        target_usd,
        deadband_usd=100,
        min_withdraw_usd=100,
    ):
        decision = self.plan_policy_sync_withdraw(
            deposit_or_paired=deposit_or_paired,
            wallet_balance=wallet_balance,
            target_usd=target_usd,
            deadband_usd=deadband_usd,
            min_withdraw_usd=min_withdraw_usd,
        )
        return self.execute_policy_sync_withdraw(decision)

    def withdraw_token_for_policy_sync(
        self,
        deposit_or_paired,
        wallet_balance,
        target_usd,
        deadband_usd=100,
        min_withdraw_usd=100,
    ):
        return self.withdraw_for_policy_sync(
            deposit_or_paired=deposit_or_paired,
            wallet_balance=wallet_balance,
            target_usd=target_usd,
            deadband_usd=deadband_usd,
            min_withdraw_usd=min_withdraw_usd,
        )

    def plan_spot_hedge_sell_if_needed(self, wallet_paired_balance) -> HedgeSellDecision:
        spot_price_in_deposit = self.get_price()
        try:
            deposit_token_price_usd = self.get_token_price_usd(self.deposit_token_name)
        except Exception as e:
            logger.warning(f"Failed to resolve deposit token USD price for spot hedge: {e}")
            return HedgeSellDecision(
                action="skip",
                reason="invalid_price",
                quantity=0.0,
                notional_usd=0.0,
            )
        spot_price_usd = spot_price_in_deposit * deposit_token_price_usd
        spot_paired_balance = self.get_balance("paired")
        futures_paired_balance = self.get_balance("paired", spot_or_futures="futures")
        decision = plan_spot_hedge_sell(
            wallet_paired_balance=wallet_paired_balance,
            spot_paired_balance=spot_paired_balance,
            futures_paired_balance=futures_paired_balance,
            spot_price=spot_price_usd,
            min_notional_usd=6.0,
            precision=4,
        )
        position_diff = spot_paired_balance + wallet_paired_balance + futures_paired_balance
        logger.debug(
            f"spot + wallet {spot_paired_balance + wallet_paired_balance:.2f} "
            f"({spot_paired_balance:.0f} + {wallet_paired_balance:.0f}), "
            f"futures {futures_paired_balance:.2f}. diff {position_diff:.2f}. "
            f"usd_diff {decision.notional_usd:2f}"
        )
        return decision

    def execute_spot_hedge_sell(
        self,
        decision: HedgeSellDecision,
    ) -> SpotHedgeSellExecutionResult:
        if decision.action != "sell":
            return SpotHedgeSellExecutionResult(
                action=decision.action,
                reason=decision.reason,
                quantity=decision.quantity,
                notional_usd=decision.notional_usd,
                submitted=False,
                remaining_quantity=0.0,
                sell_result=None,
            )

        spot_paired_balance = max(float(self.get_balance("paired")), 0.0)
        sell_now = math.floor(min(decision.quantity, spot_paired_balance) * 10**4) / 10**4
        sell_now_notional_usd = (
            sell_now * decision.notional_usd / decision.quantity if decision.quantity > 0 else 0.0
        )

        if sell_now <= 0 or (
            sell_now_notional_usd <= 6.0 and sell_now < decision.quantity
        ):
            return SpotHedgeSellExecutionResult(
                action="skip",
                reason="rebalance_required",
                quantity=decision.quantity,
                notional_usd=decision.notional_usd,
                submitted=False,
                remaining_quantity=decision.quantity,
                sell_result=None,
            )

        logger.debug(
            f"${decision.notional_usd:.2f} > 6. "
            f"На spot есть {spot_paired_balance:.4f} {self.paired_token_name}, "
            f"сейчас продаем {sell_now:.4f}"
        )
        try:
            sell_result = self.market_sell(quantity=sell_now)
            remaining_quantity = max(decision.quantity - float(sell_result.sold), 0.0)
            if sell_result.skip_reason or not sell_result.executed:
                reason = f"sell_failed:{sell_result.skip_reason or 'sell_not_executed'}"
            else:
                reason = "ok" if remaining_quantity <= 0 else "partial_spot_only"
            return SpotHedgeSellExecutionResult(
                action="sell",
                reason=reason,
                quantity=decision.quantity,
                notional_usd=decision.notional_usd,
                submitted=sell_result.executed,
                remaining_quantity=remaining_quantity,
                sell_result=sell_result,
            )
        except Exception as e:
            logger.warning(f"Ошибка в sell_spot_if_needed {e}")
            return SpotHedgeSellExecutionResult(
                action="skip",
                reason=f"sell_failed:{e}",
                quantity=decision.quantity,
                notional_usd=decision.notional_usd,
                submitted=False,
                remaining_quantity=decision.quantity,
                sell_result=None,
            )

    def hedge_spot_if_needed(self, wallet_paired_balance) -> SpotHedgeSellExecutionResult:
        decision = self.plan_spot_hedge_sell_if_needed(wallet_paired_balance)
        return self.execute_spot_hedge_sell(decision)

    def sell_spot_if_needed(self, wallet_paired_balance) -> SpotHedgeSellExecutionResult:
        return self.hedge_spot_if_needed(wallet_paired_balance)
