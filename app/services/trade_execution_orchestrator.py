"""
Trade execution orchestration service.
"""

from dataclasses import dataclass
import math
import time
from typing import Callable, Literal

from loguru import logger

from domain.models.exchange import SellExecutionResult, SellRoutePlan
from domain.planners.trade_execution import from_base_units


@dataclass(frozen=True)
class TradeExecutionInput:
    planned_amount_with_decimals: int
    deposit_token_decimals: int
    deposit_token_name: str
    expected_discrepancy_pct: float
    volatility: float
    twap: float
    attempt_id: str = ""
    planning_elapsed_ms: float = 0.0
    expected_cash_pnl_usd: float = 0.0
    expected_score_after_risk_usd: float = 0.0
    modeled_paired_returned: float = 0.0
    sell_route: SellRoutePlan | None = None


@dataclass(frozen=True)
class TradeExecutionResult:
    action: Literal["skip", "success", "failed"]
    reason: str
    new_balance_state: str | None
    new_no_wait: bool | None


class TradeExecutionOrchestrator:
    def __init__(
        self,
        *,
        execute_chain_and_sell_fn: Callable[[int, SellRoutePlan | None], tuple],
        collect_balance_snapshot_fn: Callable[[], object],
        log_trade_fn: Callable[..., bool],
        time_fn=time.perf_counter,
    ):
        self.execute_chain_and_sell_fn = execute_chain_and_sell_fn
        self.collect_balance_snapshot_fn = collect_balance_snapshot_fn
        self.log_trade_fn = log_trade_fn
        self.time_fn = time_fn

    def run(self, execution_input: TradeExecutionInput) -> TradeExecutionResult:
        execution_started_at = self.time_fn()
        planned_amount_with_decimals = int(execution_input.planned_amount_with_decimals)
        if planned_amount_with_decimals <= 0:
            logger.warning("[ACTION]\n  skipped=true\n  reason=non_positive_amount")
            return TradeExecutionResult(
                action="skip",
                reason="non_positive_amount",
                new_balance_state=None,
                new_no_wait=None,
            )
        planned_amount_token = from_base_units(
            planned_amount_with_decimals,
            execution_input.deposit_token_decimals,
        )

        logger.info(
            "[ACTION]\n"
            f"  executing_trade_amount={planned_amount_token:.6f} "
            f"{execution_input.deposit_token_name}"
        )

        try:
            action_started_at = self.time_fn()
            if execution_input.sell_route is None:
                trade_info, trade_result = self.execute_chain_and_sell_fn(
                    planned_amount_with_decimals
                )
            else:
                trade_info, trade_result = self.execute_chain_and_sell_fn(
                    planned_amount_with_decimals,
                    execution_input.sell_route,
                )
            action_elapsed_ms = (self.time_fn() - action_started_at) * 1000

            assert trade_info.paired_returned >= 0, (
                "Invariant violation: paired_returned cannot be negative, "
                f"got {trade_info.paired_returned}"
            )
            if not isinstance(trade_result, SellExecutionResult):
                raise TypeError("Trade execution must return SellExecutionResult")
            sold_amount = float(trade_result.sold)
            if (
                not math.isfinite(sold_amount)
                or sold_amount <= 0
                or not trade_result.executed
                or trade_result.skip_reason
            ):
                skip_reason = str(
                    trade_result.skip_reason or "sell_not_executed"
                )
                logger.warning(
                    "[ACTION]\n"
                    "  sell_executed=false\n"
                    f"  reason={skip_reason}\n"
                    f"  paired_returned={trade_info.paired_returned}"
                )
                return TradeExecutionResult(
                    action="failed",
                    reason=f"sell_not_executed:{skip_reason}",
                    new_balance_state="changed",
                    new_no_wait=True,
                )
        except AssertionError:
            raise
        except Exception as e:
            logger.info(f"Error in trade block {e}")
            return TradeExecutionResult(
                action="failed",
                reason=f"trade_exception:{e}",
                new_balance_state="changed",
                new_no_wait=True,
            )

        try:
            observability_started_at = self.time_fn()
            balance_snapshot = self.collect_balance_snapshot_fn()
            no_wait = self.log_trade_fn(
                deposit_amount=planned_amount_token,
                sell_order=trade_result,
                trade_info=trade_info,
                expected_discrepancy_pct=execution_input.expected_discrepancy_pct,
                volatility=execution_input.volatility,
                twap=execution_input.twap,
                balance_snapshot=balance_snapshot,
                attempt_id=execution_input.attempt_id,
                expected_cash_pnl_usd=execution_input.expected_cash_pnl_usd,
                expected_score_after_risk_usd=(
                    execution_input.expected_score_after_risk_usd
                ),
                modeled_paired_returned=execution_input.modeled_paired_returned,
                action_elapsed_ms=action_elapsed_ms,
            )
            observability_elapsed_ms = (
                self.time_fn() - observability_started_at
            ) * 1000
        except Exception as error:
            logger.error(
                "Trade execution succeeded, but P&L observability failed: "
                f"{error}"
            )
            return TradeExecutionResult(
                action="success",
                reason=f"observability_failed:{error}",
                new_balance_state="changed",
                new_no_wait=True,
            )

        total_elapsed_ms = (self.time_fn() - execution_started_at) * 1000
        logger.info(
            "[EXECUTION TIMING]\n"
            f"  attempt_id={execution_input.attempt_id}\n"
            f"  planning_elapsed_ms={execution_input.planning_elapsed_ms:.3f}\n"
            f"  action_elapsed_ms={action_elapsed_ms:.3f}\n"
            f"  observability_elapsed_ms={observability_elapsed_ms:.3f}\n"
            f"  execution_total_elapsed_ms={total_elapsed_ms:.3f}"
        )
        return TradeExecutionResult(
            action="success",
            reason="ok",
            new_balance_state="changed",
            new_no_wait=bool(no_wait),
        )
