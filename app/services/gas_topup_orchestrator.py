"""
Gas top-up orchestration service.
"""

from dataclasses import dataclass

from loguru import logger

from domain.models.gas_topup import GasTopUpExecutionResult, GasTopUpPlan, GasTopUpSnapshot
from domain.planners.gas_topup import plan_gas_top_up, resolve_gas_token


@dataclass(frozen=True)
class GasTopUpRunResult:
    preliminary_plan: GasTopUpPlan
    final_plan: GasTopUpPlan | None
    execution_result: GasTopUpExecutionResult


class GasTopUpOrchestrator:
    def __init__(
        self,
        *,
        rpc,
        exchange,
        action_service,
        threshold_default_usd: float = 1.5,
        threshold_sonic_usd: float = 0.2,
        purchase_usd: float = 9.0,
        withdraw_share: float = 0.7,
    ):
        self.rpc = rpc
        self.exchange = exchange
        self.action_service = action_service
        self.threshold_default_usd = threshold_default_usd
        self.threshold_sonic_usd = threshold_sonic_usd
        self.purchase_usd = purchase_usd
        self.withdraw_share = withdraw_share

    def _plan(self, snapshot: GasTopUpSnapshot) -> GasTopUpPlan:
        return plan_gas_top_up(
            snapshot,
            threshold_default_usd=self.threshold_default_usd,
            threshold_sonic_usd=self.threshold_sonic_usd,
            purchase_usd=self.purchase_usd,
            withdraw_share=self.withdraw_share,
        )

    def run(self, *, network: str) -> GasTopUpRunResult:
        gas_balance_wei = self.rpc.get_native_gas_balance()
        gas_balance = gas_balance_wei / 10**18

        gas_token = resolve_gas_token(network)
        gas_token_price = (
            self.exchange.get_price(specific_symbol=f"{gas_token}USDT")
            if gas_token is not None
            else 0.0
        )
        preliminary_snapshot = GasTopUpSnapshot(
            network=network,
            gas_token=gas_token,
            wallet_gas_balance=gas_balance,
            gas_token_price_usdt=gas_token_price,
            exchange_gas_balance=0.0,
            exchange_usdt_balance=0.0,
            exchange_usdc_balance=0.0,
        )
        preliminary_plan = self._plan(preliminary_snapshot)
        if gas_token is not None:
            logger.info(
                f"Gas token balance ({gas_token}) in USDT: "
                f"{preliminary_plan.gas_balance_usdt:.2f}"
            )

        if preliminary_plan.reason in {
            "unsupported_network_or_disabled",
            "sufficient_wallet_gas",
        }:
            if preliminary_plan.reason == "sufficient_wallet_gas":
                logger.info("Gas balance is sufficient. No top-up needed")
            result = self.action_service.execute(preliminary_plan)
            return GasTopUpRunResult(
                preliminary_plan=preliminary_plan,
                final_plan=None,
                execution_result=result,
            )

        snapshot = GasTopUpSnapshot(
            network=network,
            gas_token=gas_token,
            wallet_gas_balance=gas_balance,
            gas_token_price_usdt=gas_token_price,
            exchange_gas_balance=self.exchange.get_balance(
                deposit_or_paired="",
                specific_symbol=gas_token,
            ),
            exchange_usdt_balance=self.exchange.get_balance(
                deposit_or_paired=None,
                specific_symbol="USDT",
            ),
            exchange_usdc_balance=self.exchange.get_balance(
                deposit_or_paired=None,
                specific_symbol="USDC",
            ),
        )
        plan = self._plan(snapshot)

        if plan.action == "skip":
            if plan.reason == "insufficient_exchange_usd":
                logger.info("Insufficient USD balance on exchange for gas top-up")
            result = self.action_service.execute(plan)
            return GasTopUpRunResult(
                preliminary_plan=preliminary_plan,
                final_plan=plan,
                execution_result=result,
            )

        logger.info(f"Gas balance is below {plan.threshold_usd:.2f} USDT. Buying and withdrawing")
        if plan.reason == "sufficient_exchange_gas":
            logger.info("Exchange already has enough gas token balance. Withdrawing directly")
        elif plan.reason == "buy_with_usdt":
            logger.info(
                f"USDT available on exchange: {snapshot.exchange_usdt_balance:.2f}. "
                f"Buying {plan.gas_token} with USDT"
            )
        elif plan.reason == "buy_with_usdc":
            logger.info(
                f"USDC available on exchange: {snapshot.exchange_usdc_balance:.2f}. "
                f"Buying {plan.gas_token} with USDC"
            )

        result = self.action_service.execute(plan)
        if result.buy_submitted:
            logger.info(
                f"Bought {result.bought_amount:.4f} {result.gas_token} "
                f"for {plan.buy_quote_amount_usd} {plan.buy_asset_to_sell}"
            )
        if result.submitted:
            logger.info(f"Withdrawing {result.withdraw_amount:.5f} {result.gas_token} to wallet")
        else:
            logger.warning(
                f"Gas withdraw not submitted: reason={result.reason}, "
                f"amount={result.withdraw_amount:.5f} {result.gas_token}"
            )
        return GasTopUpRunResult(
            preliminary_plan=preliminary_plan,
            final_plan=plan,
            execution_result=result,
        )
