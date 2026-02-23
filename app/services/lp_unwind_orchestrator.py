"""
LP-unwind orchestration service.
"""

from loguru import logger

from domain.models.lp_unwind import LpUnwindSnapshot
from domain.planners.lp_unwind import plan_lp_unwind


class LpUnwindOrchestrator:
    def __init__(self, *, rpc, exchange, action_service, min_lp_balance_with_decimals: float):
        self.rpc = rpc
        self.exchange = exchange
        self.action_service = action_service
        self.min_lp_balance_with_decimals = min_lp_balance_with_decimals

    def run(self) -> bool:
        lp_balance = int(self.rpc.get_balance(deposit_or_paired="lp"))
        snapshot = LpUnwindSnapshot(
            lp_balance_with_decimals=lp_balance,
            min_lp_balance_with_decimals=self.min_lp_balance_with_decimals,
        )
        plan = plan_lp_unwind(snapshot)
        if plan.action == "skip":
            return True

        logger.info(
            f"LP balance {lp_balance / 10**self.rpc.lp_token_decimals:.4f} exists. "
            "Withdrawing first."
        )
        result = self.action_service.execute(plan)
        if result.reason.startswith("sell_failed:"):
            logger.warning(
                f"Unable to sell {self.exchange.paired_token_name} "
                f"{result.paired_returned_with_decimals / 10**self.rpc.paired_token_decimals:.4f} on exchange "
                f"(likely below min notional). {result.reason.split(':', 1)[1]}"
            )

        return bool(result.submitted)
