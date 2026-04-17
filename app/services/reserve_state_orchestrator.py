"""
Reserve-state orchestration service.
"""

from loguru import logger

from domain.models.reserve_recovery import ReserveStateSnapshot
from domain.planners.reserve_recovery import plan_reserve_recovery


class ReserveStateOrchestrator:
    def __init__(
        self,
        *,
        rpc,
        exchange,
        reserve_recovery_action_service,
        min_deposit_wallet_to_rebalance: float,
        min_paired_pct_binance: float,
        sync_wrapped_native_deposit_fn=None,
    ):
        self.rpc = rpc
        self.exchange = exchange
        self.reserve_recovery_action_service = reserve_recovery_action_service
        self.sync_wrapped_native_deposit_fn = sync_wrapped_native_deposit_fn
        self.min_deposit_wallet_to_rebalance = min_deposit_wallet_to_rebalance
        self.min_paired_pct_binance = min_paired_pct_binance

    def run(self) -> str | bool:
        if self.sync_wrapped_native_deposit_fn is not None:
            self.sync_wrapped_native_deposit_fn()
        _ = self.exchange.get_balance("deposit", spot_or_futures="spot")
        paired_balance = self.exchange.get_balance("paired")
        deposit_balance_wallet = (
            self.rpc.get_balance("deposit") / 10**self.rpc.deposit_token_decimals
        ) + 1e-13
        paired_price = self.exchange.get_price()
        snapshot = ReserveStateSnapshot(
            deposit_balance_wallet=deposit_balance_wallet,
            paired_balance_exchange=paired_balance,
            paired_price_in_deposit=paired_price,
            min_deposit_wallet_to_rebalance=self.min_deposit_wallet_to_rebalance,
            min_paired_pct_binance=self.min_paired_pct_binance,
        )
        plan = plan_reserve_recovery(snapshot)
        if plan.action == "ok":
            logger.info(
                f"Reserves are good. Wallet:{deposit_balance_wallet:.2f} {self.exchange.deposit_token_name}. "
                f"Exchange:{plan.paired_balance_in_deposit:.2f} {self.exchange.paired_token_name} "
                f"(in {self.exchange.deposit_token_name}). Max_sell_pct {plan.paired_pct * 100:.2f}%"
            )
            return "ok"

        logger.info(
            f"Reserves are bad. Wallet:{deposit_balance_wallet:.2f} {self.exchange.deposit_token_name}. "
            f"Exchange:{plan.paired_balance_in_deposit:.2f} {self.exchange.paired_token_name} "
            f"(in {self.exchange.deposit_token_name}). It is {plan.paired_pct * 100:.2f}%"
        )
        result = self.reserve_recovery_action_service.execute(plan)
        if result.reason.startswith("rebalance_exception:"):
            logger.info(
                f"Reserves are bad. Rebalance unknown error: {result.reason.split(':', 1)[1]}"
            )
        return result.state
