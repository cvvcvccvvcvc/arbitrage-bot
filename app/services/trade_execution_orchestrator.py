"""
Trade execution orchestration service.
"""

from dataclasses import dataclass
from typing import Callable, Literal

from loguru import logger

from domain.planners.trade_execution import plan_trade_amount


@dataclass(frozen=True)
class TradeExecutionInput:
    configured_amount: str
    wallet_deposit_with_decimals: int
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
        trade_amount_plan = plan_trade_amount(
            configured_amount=execution_input.configured_amount,
            wallet_deposit_with_decimals=execution_input.wallet_deposit_with_decimals,
            deposit_token_decimals=execution_input.deposit_token_decimals,
        )
        if trade_amount_plan.action == "skip":
            logger.warning("[ACTION]\n  skipped=true\n  reason=non_positive_amount")
            return TradeExecutionResult(
                action="skip",
                reason=trade_amount_plan.reason,
                new_balance_state=None,
                new_no_wait=None,
            )

        logger.info(
            "[ACTION]\n"
            f"  executing_trade_amount={trade_amount_plan.amount_token:.6f} "
            f"{execution_input.deposit_token_name}"
        )

        try:
            trade_info, trade_result = self.execute_chain_and_sell_fn(
                trade_amount_plan.amount_with_decimals
            )

            assert trade_info.paired_returned >= 0, (
                "Invariant violation: paired_returned cannot be negative, "
                f"got {trade_info.paired_returned}"
            )
            sold_amount = float(getattr(trade_result, "sold", 0.0) or 0.0)
            if sold_amount <= 0:
                skip_reason = str(
                    getattr(trade_result, "skip_reason", None) or "sell_not_executed"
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
                    new_no_wait=False,
                )

            balance_snapshot = self.collect_balance_snapshot_fn()
            no_wait = self.log_trade_fn(
                deposit_amount=trade_amount_plan.amount_token,
                sell_order=trade_result,
                trade_info=trade_info,
                expected_discrepancy_pct=execution_input.expected_discrepancy_pct,
                volatility=execution_input.volatility,
                twap=execution_input.twap,
                balance_snapshot=balance_snapshot,
            )
            return TradeExecutionResult(
                action="success",
                reason="ok",
                new_balance_state="changed",
                new_no_wait=bool(no_wait),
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
