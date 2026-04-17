"""
Action-phase executor for selling paired asset on an exchange.
"""

import time

from loguru import logger

from domain.models.exchange import SellExecutionResult
from domain.planners.sell_execution import plan_orders
from app.ports.exchange import ExchangeSellExecutionPort


class ExchangeSellPlanExecutor:
    def __init__(
        self,
        *,
        exchange_client: ExchangeSellExecutionPort | None = None,
        binance_client: ExchangeSellExecutionPort | None = None,
        scheduler,
        stop_event,
        rebalance_fn,
        min_notional_usd: float = 6.0,
        split_rebalance_wait_sec: int = 5,
        balance_poll_sec: int = 10,
        balance_wait_timeout_sec: int = 3600,
        rebalance_arrival_ratio: float = 0.95,
        rebalance_overshoot_ratio: float = 1.05,
        rebalance_overshoot_grace_sec: int = 10,
        time_fn=time.monotonic,
    ):
        if exchange_client is None:
            exchange_client = binance_client
        if exchange_client is None:
            raise ValueError("exchange_client is required")

        self.exchange_client = exchange_client
        self.scheduler = scheduler
        self.stop_event = stop_event
        self.rebalance_fn = rebalance_fn
        self.min_notional_usd = min_notional_usd
        self.split_rebalance_wait_sec = split_rebalance_wait_sec
        self.balance_poll_sec = balance_poll_sec
        self.balance_wait_timeout_sec = balance_wait_timeout_sec
        self.rebalance_arrival_ratio = rebalance_arrival_ratio
        self.rebalance_overshoot_ratio = rebalance_overshoot_ratio
        self.rebalance_overshoot_grace_sec = rebalance_overshoot_grace_sec
        self.time_fn = time_fn

    @property
    def binance_client(self):
        """Compatibility alias for legacy callers/tests."""
        return self.exchange_client

    @binance_client.setter
    def binance_client(self, value):
        self.exchange_client = value

    def _empty_sell_result(self) -> SellExecutionResult:
        return SellExecutionResult(
            sold=0.0,
            received=0.0,
            sold_asset=self.exchange_client.paired_token_name,
            received_asset=self.exchange_client.deposit_token_name,
            raw=None,
            raw1=None,
            executed=False,
            skip_reason="sell_not_executed",
        )

    def _wait_for_exchange_paired_balance(self, needed_amount: float):
        start_ts = self.time_fn()
        paired_amount_exchange = 0.0
        while needed_amount > paired_amount_exchange:
            if self.stop_event.is_set():
                raise RuntimeError(
                    "Stop requested while waiting for exchange paired balance"
                )
            paired_amount_exchange = self.exchange_client.get_balance("paired")
            elapsed_sec = self.time_fn() - start_ts
            logger.info(
                f"Ждем пополнения биржи. Сейчас там {paired_amount_exchange:.3f}. "
                f"Нужно как минимум {needed_amount:.3f}"
            )
            if needed_amount > paired_amount_exchange:
                if elapsed_sec >= self.balance_wait_timeout_sec:
                    raise TimeoutError(
                        "Timed out waiting for exchange paired balance: "
                        f"needed={needed_amount:.6f}, available={paired_amount_exchange:.6f}, "
                        f"waited={elapsed_sec:.1f}s, timeout={self.balance_wait_timeout_sec}s"
                    )
                sleep_seconds = min(
                    self.balance_poll_sec,
                    self.balance_wait_timeout_sec - elapsed_sec,
                )
                self.scheduler.sleep_stepped(
                    seconds=sleep_seconds,
                    stop_event=self.stop_event,
                )

    def _wait_for_exchange_paired_balance_after_rebalance(
        self,
        *,
        needed_amount: float,
        balance_before: float,
        expected_increase: float,
    ) -> bool:
        expected_increase = max(float(expected_increase), 0.0)
        if expected_increase <= 0:
            logger.warning(
                "Ребаланс не отправил paired на Binance. Продажу пропускаем."
            )
            return False

        start_ts = self.time_fn()
        arrival_growth_min = expected_increase * self.rebalance_arrival_ratio
        overshoot_growth_limit = expected_increase * self.rebalance_overshoot_ratio
        overshoot_grace_started_at = None

        while True:
            if self.stop_event.is_set():
                raise RuntimeError(
                    "Stop requested while waiting for exchange paired balance"
                )

            paired_amount_exchange = self.exchange_client.get_balance("paired")
            elapsed_sec = self.time_fn() - start_ts
            growth_from_before = paired_amount_exchange - balance_before
            logger.info(
                "Ждем пополнения биржи после ребаланса. "
                f"Сейчас там {paired_amount_exchange:.3f}. "
                f"Для продажи нужно {needed_amount:.3f}. "
                f"Отправили {expected_increase:.3f}, ждем рост >= {arrival_growth_min:.3f}"
            )

            if overshoot_grace_started_at is not None:
                grace_elapsed_sec = self.time_fn() - overshoot_grace_started_at
                if grace_elapsed_sec >= self.rebalance_overshoot_grace_sec:
                    if paired_amount_exchange >= needed_amount:
                        return True
                    logger.warning(
                        "Пополнение paired после ребаланса подтверждено, "
                        "но баланса на продажу все еще недостаточно. Продажу пропускаем."
                    )
                    return False
            elif growth_from_before >= arrival_growth_min:
                if growth_from_before > overshoot_growth_limit:
                    overshoot_grace_started_at = self.time_fn()
                    logger.warning(
                        "Пополнение paired после ребаланса пришло больше ожидаемого. "
                        f"Рост {growth_from_before:.3f} при отправке {expected_increase:.3f}. "
                        f"Подождем еще {self.rebalance_overshoot_grace_sec} сек перед продажей."
                    )
                elif paired_amount_exchange >= needed_amount:
                    return True
                else:
                    logger.warning(
                        "Пополнение paired после ребаланса подтверждено, "
                        "но баланса на продажу все еще недостаточно. Продажу пропускаем."
                    )
                    return False

            if elapsed_sec >= self.balance_wait_timeout_sec:
                raise TimeoutError(
                    "Timed out waiting for exchange paired balance: "
                    f"needed={needed_amount:.6f}, available={paired_amount_exchange:.6f}, "
                    f"waited={elapsed_sec:.1f}s, timeout={self.balance_wait_timeout_sec}s"
                )

            sleep_seconds = min(self.balance_poll_sec, self.balance_wait_timeout_sec - elapsed_sec)
            if overshoot_grace_started_at is not None:
                grace_elapsed_sec = self.time_fn() - overshoot_grace_started_at
                grace_remaining_sec = max(
                    self.rebalance_overshoot_grace_sec - grace_elapsed_sec,
                    0.0,
                )
                sleep_seconds = min(sleep_seconds, grace_remaining_sec)
            self.scheduler.sleep_stepped(
                seconds=sleep_seconds,
                stop_event=self.stop_event,
            )

    @staticmethod
    def _extract_expected_rebalance_topup(rebalance_result, fallback_amount: float) -> float:
        if isinstance(rebalance_result, bool):
            if not rebalance_result:
                return 0.0
            return max(float(fallback_amount), 0.0)

        if getattr(rebalance_result, "submitted", True) is False:
            return 0.0

        sent_amount = getattr(rebalance_result, "paired_sent_amount_token", None)
        if sent_amount is None:
            return max(float(fallback_amount), 0.0)
        try:
            return max(float(sent_amount), 0.0)
        except (TypeError, ValueError):
            return max(float(fallback_amount), 0.0)

    def _wait_for_binance_paired_balance(self, needed_amount: float):
        """Compatibility alias for legacy tests/callers."""
        self._wait_for_exchange_paired_balance(needed_amount)

    def plan_sell_execution(self, paired_needed: float, paired_available: float):
        needed_with_buffer = paired_needed * (1 + self.exchange_client.taker_fee)
        if needed_with_buffer <= paired_available:
            return plan_orders(
                paired_needed=paired_needed,
                paired_available=paired_available,
                taker_fee=self.exchange_client.taker_fee,
                min_notional=0.0,
                price=1.0,
            )

        return plan_orders(
            paired_needed=paired_needed,
            paired_available=paired_available,
            taker_fee=self.exchange_client.taker_fee,
            min_notional=self.min_notional_usd,
            price=self.exchange_client.get_price(),
        )

    def _sell_with_rebalance_and_wait(self, trade_amount: float) -> SellExecutionResult:
        paired_balance_before = self.exchange_client.get_balance("paired")
        rebalance_result = self.rebalance_fn(only_deposit=True)
        has_expected_topup = self._wait_for_exchange_paired_balance_after_rebalance(
            needed_amount=trade_amount,
            balance_before=paired_balance_before,
            expected_increase=self._extract_expected_rebalance_topup(
                rebalance_result,
                trade_amount,
            ),
        )
        if not has_expected_topup:
            return SellExecutionResult(
                sold=0.0,
                received=0.0,
                sold_asset=self.exchange_client.paired_token_name,
                received_asset=self.exchange_client.deposit_token_name,
                raw=None,
                raw1=None,
                executed=False,
                skip_reason="expected_topup_not_confirmed",
            )
        try:
            return self.exchange_client.market_sell(quantity=round(trade_amount, 4))
        except Exception as e:
            logger.warning(
                f"Продажа после ребаланса не исполнена: {e}. "
                "Считаю сделку незакрытой на бирже."
            )
            return SellExecutionResult(
                sold=0.0,
                received=0.0,
                sold_asset=self.exchange_client.paired_token_name,
                received_asset=self.exchange_client.deposit_token_name,
                raw=None,
                raw1=None,
                executed=False,
                skip_reason=f"sell_after_rebalance_failed:{e}",
            )

    def _execute_split_sell(
        self,
        paired_amnt_returned: float,
        first_trade_amount: float,
    ) -> SellExecutionResult:
        first_sell = self._empty_sell_result()
        paired_amnt_remains_to_trade = paired_amnt_returned

        try:
            first_sell = self.exchange_client.market_sell(quantity=first_trade_amount)
            paired_amnt_remains_to_trade = paired_amnt_returned - first_trade_amount
        except Exception:
            logger.warning(
                "Ошибка в первой сделке. Наверное, недостаточный баланс. "
                "Сделаем полную сделку во второй"
            )
            paired_amnt_remains_to_trade = paired_amnt_returned

        self.scheduler.sleep_stepped(
            seconds=self.split_rebalance_wait_sec,
            stop_event=self.stop_event,
        )
        second_sell = self._sell_with_rebalance_and_wait(paired_amnt_remains_to_trade)

        return SellExecutionResult(
            sold=first_sell.sold + second_sell.sold,
            received=first_sell.received + second_sell.received,
            sold_asset=first_sell.sold_asset,
            received_asset=first_sell.received_asset,
            raw=first_sell.raw,
            raw1=second_sell.raw,
            executed=(first_sell.sold + second_sell.sold) > 0,
            skip_reason=(
                None
                if (first_sell.sold + second_sell.sold) > 0
                else (second_sell.skip_reason or first_sell.skip_reason or "sell_not_executed")
            ),
        )

    def execute_sell_plan(
        self,
        paired_amnt_returned: float,
        sell_plan,
    ) -> SellExecutionResult:
        if sell_plan.order_type == "single":
            logger.debug("Резервов хватает. продаю")
            return self.exchange_client.market_sell(quantity=round(sell_plan.quantities[0], 4))

        if sell_plan.order_type == "split":
            first_trade_amount = round(sell_plan.quantities[0], 4)
            second_trade_amount = round(paired_amnt_returned - first_trade_amount, 4)
            logger.debug(
                f"Резервов не хватает. Разобьем сделку на {first_trade_amount:.4f} + "
                f"{second_trade_amount:.4f} {self.exchange_client.paired_token_name}"
            )
            logger.debug("Обе сделки больше минимального объема. Сделаем")
            return self._execute_split_sell(paired_amnt_returned, first_trade_amount)

        if sell_plan.order_type == "wait_then_single":
            logger.debug("Одна из сделок меньше мин объема. Делаем ребаланс и продаем все")
            return self._sell_with_rebalance_and_wait(paired_amnt_returned)

        raise ValueError(f"Unknown sell plan order_type: {sell_plan.order_type}")


# Canonical class name.
BinanceSellPlanExecutor = ExchangeSellPlanExecutor

# Legacy aliases.
BinanceSellExecutor = ExchangeSellPlanExecutor
