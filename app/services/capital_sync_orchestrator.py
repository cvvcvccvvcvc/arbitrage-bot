"""
Capital-sync orchestration service.
"""

from loguru import logger

from domain.models.capital_sync import CapitalSyncExecutionResult, CapitalSyncSnapshot
from domain.planners.capital_sync import plan_capital_sync


class CapitalSyncOrchestrator:
    def __init__(
        self,
        *,
        rpc,
        exchange,
        action_service,
        resolve_deposit_token_price_usd_fn,
        get_target_usd_fn,
        is_stable_token_fn,
        sync_wrapped_native_deposit_fn=None,
        deadband_usd: float = 100.0,
    ):
        self.rpc = rpc
        self.exchange = exchange
        self.action_service = action_service
        self.sync_wrapped_native_deposit_fn = sync_wrapped_native_deposit_fn
        self.resolve_deposit_token_price_usd_fn = resolve_deposit_token_price_usd_fn
        self.get_target_usd_fn = get_target_usd_fn
        self.is_stable_token_fn = is_stable_token_fn
        self.deadband_usd = deadband_usd

    def run(self) -> CapitalSyncExecutionResult:
        if self.sync_wrapped_native_deposit_fn is not None:
            self.sync_wrapped_native_deposit_fn()
        deposit_price_usd = self.resolve_deposit_token_price_usd_fn()
        wallet_balance = self.rpc.get_balance("deposit") / 10**self.rpc.deposit_token_decimals
        snapshot = CapitalSyncSnapshot(
            target_usd=self.get_target_usd_fn(),
            wallet_balance_token=wallet_balance,
            deposit_price_usd=deposit_price_usd,
            deadband_usd=self.deadband_usd,
            is_stable_deposit_token=self.is_stable_token_fn(self.exchange.deposit_token_name),
        )
        plan = plan_capital_sync(snapshot)
        result = self.action_service.execute(plan)

        action = result.action
        reason = result.reason
        extra = ""
        if plan.action == "withdraw_from_exchange":
            extra = (
                f" token_amount={result.token_amount:.6f}"
                f" usd_amount={result.usd_amount:.2f}"
            )

        message = (
            f"[Capital Sync] target={plan.target_usd:.2f} wallet={plan.wallet_usd:.2f} "
            f"delta={plan.delta_usd:+.2f} deadband={plan.deadband_usd:.2f} "
            f"action={action} reason={reason}{extra}"
        )
        if action == "skip" and reason == "within_deadband":
            logger.debug(message)
        else:
            logger.info(message)
        return result
