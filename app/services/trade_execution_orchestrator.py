"""
Trade execution orchestration service.
"""

from dataclasses import dataclass
import math
from typing import Callable, Literal

from loguru import logger

from domain.models.exchange import SellExecutionResult
from domain.planners.trade_execution import from_base_units


@dataclass(frozen=True)
class TradeExecutionInput:
    planned_amount_with_decimals: int
    deposit_token_decimals: int
    deposit_token_name: str
    expected_discrepancy_pct: float
    volatility: float
    twap: float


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
        execute_chain_and_sell_fn: Callable[[int], tuple],
        collect_balance_snapshot_fn: Callable[[], object],
        log_trade_fn: Callable[..., bool],
    ):
        self.execute_chain_and_sell_fn = execute_chain_and_sell_fn
        self.collect_balance_snapshot_fn = collect_balance_snapshot_fn
        self.log_trade_fn = log_trade_fn

    def run(self, execution_input: TradeExecutionInput) -> TradeExecutionResult:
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
            trade_info, trade_result = self.execute_chain_and_sell_fn(
                planned_amount_with_decimals
            )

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
            balance_snapshot = self.collect_balance_snapshot_fn()
            no_wait = self.log_trade_fn(
                deposit_amount=planned_amount_token,
                sell_order=trade_result,
                trade_info=trade_info,
                expected_discrepancy_pct=execution_input.expected_discrepancy_pct,
                volatility=execution_input.volatility,
                twap=execution_input.twap,
                balance_snapshot=balance_snapshot,
            )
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

        return TradeExecutionResult(
            action="success",
            reason="ok",
            new_balance_state="changed",
            new_no_wait=bool(no_wait),
        )
