"""
Action service for chain trade + exchange sell execution.
"""

from loguru import logger

from app.models.trade_runtime import BalanceSnapshot, TradeInfo
from domain.models.exchange import SellExecutionResult, SellRoutePlan


class TradeExecutionActionService:
    def __init__(
        self,
        *,
        rpc,
        exchange,
        sell_plan_executor,
        trade_logger,
        operational_journal=None,
    ):
        self.rpc = rpc
        self.exchange = exchange
        self.sell_plan_executor = sell_plan_executor
        self.trade_logger = trade_logger
        self.operational_journal = operational_journal

    def execute_chain_and_sell(
        self,
        deposit_amount_with_decimals: int,
        sell_route: SellRoutePlan | None = None,
    ) -> tuple[TradeInfo, SellExecutionResult]:
        if self.sell_plan_executor is None:
            raise RuntimeError("sell_plan_executor is required for chain+sell execution")

        trade_info: TradeInfo = self.rpc.trade(deposit_amount_with_decimals, with_decimal=True)

        paired_amount_returned = round(
            trade_info.paired_returned / 10**self.rpc.paired_token_decimals,
            4,
        )
        paired_amount_exchange = self.exchange.get_balance("paired")
        logger.debug(
            f"Trade returned {paired_amount_returned} {self.exchange.paired_token_name}. "
            f"Exchange has {paired_amount_exchange} {self.exchange.paired_token_name}"
        )

        sell_plan = self.sell_plan_executor.plan_sell_execution(
            paired_needed=paired_amount_returned,
            paired_available=paired_amount_exchange,
        )
        execute_arguments = {
            "paired_amnt_returned": paired_amount_returned,
            "sell_plan": sell_plan,
        }
        if sell_route is not None:
            execute_arguments["route_plan"] = sell_route
        sell_result = self.sell_plan_executor.execute_sell_plan(**execute_arguments)
        return trade_info, sell_result

    def log_trade(
        self,
        *,
        deposit_amount: float,
        sell_order,
        trade_info: TradeInfo,
        expected_discrepancy_pct: float,
        volatility: float,
        twap: float,
        balance_snapshot,
        attempt_id: str = "",
        expected_cash_pnl_usd: float = 0.0,
        expected_score_after_risk_usd: float = 0.0,
        modeled_paired_returned: float = 0.0,
        action_elapsed_ms: float = 0.0,
    ) -> bool:
        no_wait = self.trade_logger.log_trade(
            deposit_amount=deposit_amount,
            sell_order=sell_order,
            trade_info=trade_info,
            expected_discrepancy_pct=expected_discrepancy_pct,
            volatility=volatility,
            twap=twap,
            balance_snapshot=balance_snapshot,
        )
        trade_record = getattr(self.trade_logger, "last_trade_record", None)
        if self.operational_journal is not None:
            if not isinstance(trade_record, dict):
                raise ValueError("Trade logger did not produce a structured accounting record")
            actual_paired = (
                float(trade_info.paired_returned)
                / 10**self.rpc.paired_token_decimals
            )
            self.operational_journal.append(
                "trade_accounting_recorded",
                {
                    **trade_record,
                    "expected_cash_pnl_usd": expected_cash_pnl_usd,
                    "expected_score_after_risk_usd": expected_score_after_risk_usd,
                    "modeled_paired_returned": modeled_paired_returned,
                    "actual_paired_returned": actual_paired,
                    "action_elapsed_ms": action_elapsed_ms,
                    "balance_snapshot": balance_snapshot,
                    "intermediate_residuals": getattr(
                        sell_order, "intermediate_residuals", ()
                    ),
                },
                event_key=f"trade:{attempt_id}:accounting",
                attempt_id=attempt_id,
                workflow="trade",
            )
        actual_pnl = getattr(self.trade_logger, "last_pnl_after_costs", None)
        if actual_pnl is not None:
            logger.info(
                "[FORECAST ERROR]\n"
                f"  attempt_id={attempt_id}\n"
                f"  expected_cash_pnl_usd={expected_cash_pnl_usd:+.6f}\n"
                f"  expected_score_after_risk_usd={expected_score_after_risk_usd:+.6f}\n"
                f"  actual_pnl_after_costs_usd={float(actual_pnl):+.6f}\n"
                f"  cash_forecast_error_usd="
                f"{float(actual_pnl) - expected_cash_pnl_usd:+.6f}\n"
                f"  modeled_paired={modeled_paired_returned:.6f}\n"
                f"  actual_paired={float(trade_info.paired_returned) / 10**self.rpc.paired_token_decimals:.6f}\n"
                f"  action_elapsed_ms={action_elapsed_ms:.3f}"
            )
        return no_wait

    def collect_balance_snapshot(self) -> BalanceSnapshot:
        if hasattr(self.exchange, "refresh_balance_cache"):
            try:
                self.exchange.refresh_balance_cache()
            except Exception as e:
                logger.warning(f"Failed to refresh exchange balance cache before logging: {e}")

        try:
            self.rpc.refresh_paired_cache()
        except Exception as e:
            logger.warning(f"Failed to refresh RPC paired cache before logging: {e}")

        return BalanceSnapshot(
            paired_futures=float(getattr(self.exchange, "paired_futures_last", 0.0)),
            paired_spot=float(getattr(self.exchange, "paired_spot_last", 0.0)),
            deposit_spot=float(getattr(self.exchange, "deposit_spot_last", 0.0)),
            wallet_paired=float(self.rpc.paired_last),
        )
