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
        _ = self.rebalance_fn(only_deposit=True)
        self._wait_for_exchange_paired_balance(trade_amount)
        try:
            return self.exchange_client.market_sell(quantity=round(trade_amount, 4))
        except Exception as e:
            logger.warning(
                f"Вторая продажа FAILED: {e}. Похоже, сделка слишком мала. Считаю её нулевой."
            )
            return self._empty_sell_result()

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
