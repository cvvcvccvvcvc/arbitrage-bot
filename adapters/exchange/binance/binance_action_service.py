"""
Action-side Binance service: order execution and withdrawals.
"""

from decimal import Decimal

from loguru import logger

from core.binance_planner import (
    build_market_order_request,
    plan_market_sell_route,
    plan_spot_hedge_sell,
    plan_withdraw_for_rebalance,
    plan_withdraw_for_policy_sync,
)
from core.binance_types import (
    HedgeSellDecision,
    OrderFill,
    RebalanceWithdrawDecision,
    RebalanceWithdrawExecutionResult,
    SellExecutionResult,
    SpotHedgeSellExecutionResult,
    WithdrawDecision,
)


class BinanceActionService:
    def _init_action_service(self, *, gateway, order_executor) -> None:
        self.gateway = gateway
        self.order_executor = order_executor

    def market_sell(self, quantity) -> SellExecutionResult:
        route_plan = plan_market_sell_route(
            symbol=self.symbol,
            paired_token_name=self.paired_token_name,
            additional_pair=self.additional_pair,
            main_pair=self.main_pair,
            additional_token_name=getattr(self, "additional_token_name", None),
            taker_fee_main=getattr(self, "taker_fee_main", 0.0),
            taker_fee_additional=getattr(self, "taker_fee_additional", 0.0),
        )

        deal_results: list[OrderFill] = []
        for leg in route_plan.legs:
            if leg.amount_source == "input":
                leg_amount = quantity * leg.amount_multiplier
            elif leg.amount_source == "previous_received":
                if not deal_results:
                    raise RuntimeError("Route leg requires previous result, but none exists")
                leg_amount = deal_results[-1].received * leg.amount_multiplier
            else:
                raise ValueError(f"Unknown route leg amount_source: {leg.amount_source}")

            deal_result = self.deal_on_binance(
                symbol=leg.symbol,
                quantity=leg_amount,
                asset_to_sell=leg.asset_to_sell,
            )
            deal_results.append(deal_result)
            logger.info(
                f"Продал на бинансе {deal_result.sold:.4f} {deal_result.sold_asset} "
                f"за {deal_result.received:.4f} {deal_result.received_asset}"
            )

        if len(deal_results) == 1:
            leg = deal_results[0]
            return SellExecutionResult(
                sold=leg.sold,
                received=leg.received,
                sold_asset=leg.sold_asset,
                received_asset=leg.received_asset,
                raw=leg.raw,
                raw1=None,
            )

        first_leg = deal_results[0]
        last_leg = deal_results[-1]
        return SellExecutionResult(
            sold=first_leg.sold,
            received=last_leg.received,
            sold_asset=self.paired_token_name,
            received_asset=last_leg.received_asset,
            raw=first_leg.raw,
            raw1=last_leg.raw,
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

    def withdraw_asset(self, coin, amount, address=None, network=None):
        return self.gateway.withdraw(
            coin=coin,
            address=address or self.MY_ADDRESS,
            amount=amount,
            network=network or self.network,
        )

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
        deposit_is_not_stable = (
            deposit_or_paired == "deposit" and self.deposit_token_name not in ["USDT", "USDC"]
        )
        if deposit_is_not_stable:
            token_price_usd = self.get_price(specific_symbol=f"{self.deposit_token_name}USDT")
            if token_price_usd <= 0:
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
            min_withdraw_usd=11.0,
            precision=6,
        )

    def execute_rebalance_withdraw(
        self,
        *,
        deposit_or_paired,
        decision: RebalanceWithdrawDecision,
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

    def withdraw_token_from_binance(
        self,
        deposit_or_paired,
        wallet_balance,
        max_deposit_amnt=None,
    ) -> RebalanceWithdrawExecutionResult:
        decision = self.plan_rebalance_withdraw(
            deposit_or_paired=deposit_or_paired,
            wallet_balance=wallet_balance,
            max_deposit_amnt=max_deposit_amnt,
        )
        return self.execute_rebalance_withdraw(
            deposit_or_paired=deposit_or_paired,
            decision=decision,
        )

    def withdraw_for_rebalance(
        self,
        deposit_or_paired,
        wallet_balance,
        max_deposit_amnt=None,
    ) -> RebalanceWithdrawExecutionResult:
        return self.withdraw_token_from_binance(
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
        if self.deposit_token_name not in ["USDT", "USDC"]:
            price = self.get_price(specific_symbol=f"{self.deposit_token_name}USDT")

        return plan_withdraw_for_policy_sync(
            wallet_balance=wallet_balance,
            target_usd=target_usd,
            binance_balance=balance_binance,
            price_usd=price,
            deadband_usd=deadband_usd,
            min_withdraw_usd=min_withdraw_usd,
            precision=6,
        )

    def execute_policy_sync_withdraw(self, decision: WithdrawDecision) -> dict:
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
            self.withdraw_asset(
                coin=self.deposit_token_name,
                amount=token_amount,
            )
            return {
                "action": decision.action,
                "reason": decision.reason,
                "token_amount": token_amount,
                "usd_amount": usd_amount,
            }
        except Exception as e:
            logger.warning(f"[Capital Sync] Withdraw failed: {e}")
            return {
                "action": "skip",
                "reason": f"withdraw_failed:{e}",
                "token_amount": token_amount,
                "usd_amount": usd_amount,
            }

    def withdraw_token_for_policy_sync(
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

    def withdraw_for_policy_sync(
        self,
        deposit_or_paired,
        wallet_balance,
        target_usd,
        deadband_usd=100,
        min_withdraw_usd=100,
    ):
        return self.withdraw_token_for_policy_sync(
            deposit_or_paired=deposit_or_paired,
            wallet_balance=wallet_balance,
            target_usd=target_usd,
            deadband_usd=deadband_usd,
            min_withdraw_usd=min_withdraw_usd,
        )

    def plan_spot_hedge_sell_if_needed(self, wallet_paired_balance) -> HedgeSellDecision:
        spot_price = self.get_price()
        spot_paired_balance = self.get_balance("paired")
        futures_paired_balance = self.get_balance("paired", spot_or_futures="futures")
        decision = plan_spot_hedge_sell(
            wallet_paired_balance=wallet_paired_balance,
            spot_paired_balance=spot_paired_balance,
            futures_paired_balance=futures_paired_balance,
            spot_price=spot_price,
            min_notional_usd=6.0,
            precision=4,
        )
        position_diff = spot_paired_balance + wallet_paired_balance + futures_paired_balance
        logger.debug(
            f"spot + wallet {spot_paired_balance + wallet_paired_balance:.2f} "
            f"({spot_paired_balance:.0f} + {wallet_paired_balance:.0f}), "
            f"futures {futures_paired_balance:.2f}. diff {position_diff:.2f}. "
            f"usdt_diff {decision.notional_usd:2f}"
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
                sell_result=None,
            )

        logger.debug(f"{decision.notional_usd:.2f} {self.deposit_token_name} > 6")
        try:
            sell_result = self.market_sell(quantity=decision.quantity)
            return SpotHedgeSellExecutionResult(
                action="sell",
                reason=decision.reason,
                quantity=decision.quantity,
                notional_usd=decision.notional_usd,
                submitted=True,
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
                sell_result=None,
            )

    def sell_spot_if_needed(self, wallet_paired_balance) -> SpotHedgeSellExecutionResult:
        decision = self.plan_spot_hedge_sell_if_needed(wallet_paired_balance)
        return self.execute_spot_hedge_sell(decision)

    def hedge_spot_if_needed(self, wallet_paired_balance) -> SpotHedgeSellExecutionResult:
        return self.sell_spot_if_needed(wallet_paired_balance)
