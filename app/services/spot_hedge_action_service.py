"""
Action service for executing spot hedge plan.
"""

import time
from numbers import Real

from loguru import logger

from app.ports.exchange import ExchangePort
from domain.models.exchange import SpotHedgeSellExecutionResult
from domain.models.spot_hedge import SpotHedgeExecutionResult, SpotHedgePlan


class SpotHedgeActionService:
    def __init__(
        self,
        *,
        exchange: ExchangePort,
        rebalance_with_result_fn,
        sleep_fn,
        balance_wait_timeout_sec: float,
        get_wallet_paired_balance_fn=None,
        balance_poll_sec: float = 10.0,
        rebalance_arrival_ratio: float = 0.95,
        rebalance_overshoot_ratio: float = 1.05,
        rebalance_overshoot_grace_sec: float = 10.0,
        time_fn=None,
    ):
        self.exchange = exchange
        self.rebalance_with_result_fn = rebalance_with_result_fn
        self.sleep_fn = sleep_fn
        self.balance_wait_timeout_sec = balance_wait_timeout_sec
        self.get_wallet_paired_balance_fn = get_wallet_paired_balance_fn or (lambda: 0.0)
        self.balance_poll_sec = balance_poll_sec
        self.rebalance_arrival_ratio = rebalance_arrival_ratio
        self.rebalance_overshoot_ratio = rebalance_overshoot_ratio
        self.rebalance_overshoot_grace_sec = rebalance_overshoot_grace_sec
        self.time_fn = time_fn or time.monotonic

    @staticmethod
    def _extract_expected_rebalance_topup(rebalance_result) -> float:
        if getattr(rebalance_result, "submitted", True) is False:
            return 0.0

        amount_token = getattr(rebalance_result, "paired_sent_amount_token", 0.0)
        if not isinstance(amount_token, Real):
            return 0.0
        return max(float(amount_token), 0.0)

    @staticmethod
    def _is_sell_failure(hedge_exec: SpotHedgeSellExecutionResult) -> bool:
        return hedge_exec.reason.startswith("sell_failed:")

    def _wait_for_exchange_paired_balance_after_rebalance(
        self,
        *,
        balance_before: float,
        expected_increase: float,
    ) -> bool:
        expected_increase = max(float(expected_increase), 0.0)
        if expected_increase <= 0:
            logger.warning("Ребаланс не отправил paired на Binance. Хедж отложен до следующего цикла.")
            return False

        start_ts = self.time_fn()
        arrival_growth_min = expected_increase * self.rebalance_arrival_ratio
        overshoot_growth_limit = expected_increase * self.rebalance_overshoot_ratio
        overshoot_grace_started_at = None

        while True:
            paired_amount_exchange = self.exchange.get_balance("paired")
            now_ts = self.time_fn()
            elapsed_sec = now_ts - start_ts
            growth_from_before = paired_amount_exchange - balance_before

            logger.info(
                "Ждем paired на Binance после ребаланса. "
                f"Сейчас там {paired_amount_exchange:.3f}. "
                f"Отправили {expected_increase:.3f}, ждем рост >= {arrival_growth_min:.3f}"
            )

            if overshoot_grace_started_at is not None:
                grace_elapsed_sec = now_ts - overshoot_grace_started_at
                if grace_elapsed_sec >= self.rebalance_overshoot_grace_sec:
                    return True
            elif growth_from_before >= arrival_growth_min:
                if growth_from_before > overshoot_growth_limit:
                    overshoot_grace_started_at = now_ts
                    logger.warning(
                        "Пополнение paired после ребаланса пришло больше ожидаемого. "
                        f"Рост {growth_from_before:.3f} при отправке {expected_increase:.3f}. "
                        f"Подождем еще {self.rebalance_overshoot_grace_sec} сек перед повторным хеджем."
                    )
                else:
                    return True

            if elapsed_sec >= self.balance_wait_timeout_sec:
                logger.warning(
                    "Не дождались paired на Binance после ребаланса. "
                    f"Ждали {elapsed_sec:.1f} сек, ожидали рост >= {arrival_growth_min:.3f}."
                )
                return False

            sleep_seconds = min(
                self.balance_poll_sec,
                self.balance_wait_timeout_sec - elapsed_sec,
            )
            if overshoot_grace_started_at is not None:
                grace_elapsed_sec = now_ts - overshoot_grace_started_at
                grace_remaining_sec = max(
                    self.rebalance_overshoot_grace_sec - grace_elapsed_sec,
                    0.0,
                )
                sleep_seconds = min(sleep_seconds, grace_remaining_sec)
            self.sleep_fn(sleep_seconds)

    def _execute_exchange_hedge(self, wallet_paired_balance: float) -> SpotHedgeSellExecutionResult:
        result = self.exchange.hedge_spot_if_needed(wallet_paired_balance)
        if not isinstance(result, SpotHedgeSellExecutionResult):
            raise TypeError("hedge_spot_if_needed must return SpotHedgeSellExecutionResult")
        return result

    def execute(self, plan: SpotHedgePlan) -> SpotHedgeExecutionResult:
        if plan.action == "skip":
            return SpotHedgeExecutionResult(
                action="skip",
                reason=plan.reason,
                submitted=False,
                state="ok",
            )

        if plan.action != "hedge":
            raise ValueError(f"Unknown spot hedge action: {plan.action}")

        try:
            hedge_exec = self._execute_exchange_hedge(plan.wallet_paired_balance)
            if self._is_sell_failure(hedge_exec):
                return SpotHedgeExecutionResult(
                    action="hedge",
                    reason=hedge_exec.reason,
                    submitted=hedge_exec.submitted,
                    state="changed",
                )
            if hedge_exec.remaining_quantity <= 0:
                return SpotHedgeExecutionResult(
                    action="hedge",
                    reason="ok",
                    submitted=hedge_exec.submitted,
                    state="ok",
                )

            paired_balance_before = float(self.exchange.get_balance("paired"))
            rebalance_result = self.rebalance_with_result_fn(only_deposit=True)
            submitted_anything = hedge_exec.submitted or bool(
                getattr(rebalance_result, "submitted", False)
            )
            has_expected_topup = self._wait_for_exchange_paired_balance_after_rebalance(
                balance_before=paired_balance_before,
                expected_increase=self._extract_expected_rebalance_topup(rebalance_result),
            )
            if not has_expected_topup:
                return SpotHedgeExecutionResult(
                    action="hedge",
                    reason="recovery_pending",
                    submitted=submitted_anything,
                    state="changed",
                )

            hedge_retry_exec = self._execute_exchange_hedge(self.get_wallet_paired_balance_fn())
            if hedge_retry_exec.remaining_quantity <= 0 and not self._is_sell_failure(
                hedge_retry_exec
            ):
                return SpotHedgeExecutionResult(
                    action="hedge",
                    reason="ok",
                    submitted=True,
                    state="ok",
                )

            return SpotHedgeExecutionResult(
                action="hedge",
                reason=(
                    hedge_retry_exec.reason
                    if self._is_sell_failure(hedge_retry_exec)
                    else "recovery_pending"
                ),
                submitted=True,
                state="changed",
            )
        except Exception as e:
            return SpotHedgeExecutionResult(
                action="hedge",
                reason=f"hedge_failed:{e}",
                submitted=False,
                state="changed",
            )
