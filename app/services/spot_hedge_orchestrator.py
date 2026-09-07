"""
Spot-hedge orchestration service.
"""

from loguru import logger

from domain.models.spot_hedge import SpotHedgePlan
from domain.planners.spot_hedge import plan_spot_hedge, should_skip_spot_hedge


class SpotHedgeOrchestrator:
    def __init__(self, *, exchange, action_service, get_wallet_paired_balance_fn):
        self.exchange = exchange
        self.action_service = action_service
        self.get_wallet_paired_balance_fn = get_wallet_paired_balance_fn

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

        plan = plan_spot_hedge(
            symbol=symbol,
            exchange_symbol=self.exchange.symbol,
            wallet_paired_balance=self.get_wallet_paired_balance_fn(),
            secondary_wallet_paired_balance=0.0,
        )
        result = self.action_service.execute(plan)
        if result.state == "changed":
            logger.warning(
                "Spot hedge changed state and may need another cycle. "
                f"Reason: {result.reason}"
            )
        return result.state
