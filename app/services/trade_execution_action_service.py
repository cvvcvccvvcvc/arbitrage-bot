"""
Action service for chain trade + exchange sell execution.
"""

from loguru import logger

from app.models.trade_runtime import BalanceSnapshot, TradeInfo
from domain.models.exchange import SellExecutionResult


class TradeExecutionActionService:
    def __init__(self, *, rpc, exchange, sell_plan_executor, trade_logger):
        self.rpc = rpc
        self.exchange = exchange
        self.sell_plan_executor = sell_plan_executor
        self.trade_logger = trade_logger

    def execute_chain_and_sell(
        self,
        deposit_amount_with_decimals: int,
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
        sell_result = self.sell_plan_executor.execute_sell_plan(
            paired_amnt_returned=paired_amount_returned,
            sell_plan=sell_plan,
        )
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
    ) -> bool:
        return self.trade_logger.log_trade(
            deposit_amount=deposit_amount,
            sell_order=sell_order,
            trade_info=trade_info,
            expected_discrepancy_pct=expected_discrepancy_pct,
            volatility=volatility,
            twap=twap,
            balance_snapshot=balance_snapshot,
        )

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
