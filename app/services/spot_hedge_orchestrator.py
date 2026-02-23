"""
Spot-hedge orchestration service.
"""

from loguru import logger

from domain.models.spot_hedge import SpotHedgePlan
from domain.planners.spot_hedge import plan_spot_hedge, should_skip_spot_hedge


class SpotHedgeOrchestrator:
    def __init__(self, *, rpc, exchange, action_service):
        self.rpc = rpc
        self.exchange = exchange
        self.action_service = action_service

    def run(self, *, symbol: str) -> str | bool:
        if should_skip_spot_hedge(symbol):
            result = self.action_service.execute(
                SpotHedgePlan(
                    action="skip",
                    reason="skip_for_symbol",
                    wallet_paired_balance=0.0,
                )
            )
            return result.state

        wallet_paired_balance = self.rpc.get_balance("paired") / 10**self.rpc.paired_token_decimals
        wallet_paired_balance_second = 0.0

        if "THE" in self.exchange.symbol:
            wallet_paired_balance_second = (
                self.rpc.get_secondary_paired_balance() / 10**self.rpc.paired_token_decimals
            )

        plan = plan_spot_hedge(
            symbol=symbol,
            exchange_symbol=self.exchange.symbol,
            wallet_paired_balance=wallet_paired_balance,
            secondary_wallet_paired_balance=wallet_paired_balance_second,
        )
        result = self.action_service.execute(plan)
        if result.reason.startswith("hedge_failed:"):
            logger.warning(
                f"Error in hedge_spot_if_needed: {result.reason.split(':', 1)[1]}. "
                f"Likely low {self.rpc.paired_token_name} reserve on exchange. Rebalancing."
            )
        return result.state
