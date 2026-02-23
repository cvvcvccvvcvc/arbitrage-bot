"""
Trade plan orchestration service.
"""

from dataclasses import dataclass
from typing import Callable

from loguru import logger

from domain.models.trade_plan import MarketSnapshot, SimulationResult, TradePlanDecision
from domain.planners.trade import (
    compute_net_sell_price,
    compute_signed_discrepancy,
    compute_sim_pnl_pct,
    passes_discrepancy_gate,
    passes_pnl_gate,
    scale_pnl_usd,
)


@dataclass(frozen=True)
class TradePlanningInput:
    wallet_deposit_with_decimals: int
    last_twap: float
    discrepancy_global_threshold: float
    min_expected_pnl: float
    test_deposit_token_amount: float
    gas_total_cost_usd: float


class TradePlanOrchestrator:
    def __init__(
        self,
        *,
        rpc,
        exchange,
        simulate_trade_fn: Callable[[int], tuple[float, float, float]],
        resolve_deposit_token_price_usd_fn: Callable[[], float],
        to_base_units_fn: Callable[[float, int], int],
        from_base_units_fn: Callable[[int, int], float],
    ):
        self.rpc = rpc
        self.exchange = exchange
        self.simulate_trade_fn = simulate_trade_fn
        self.resolve_deposit_token_price_usd_fn = resolve_deposit_token_price_usd_fn
        self.to_base_units_fn = to_base_units_fn
        self.from_base_units_fn = from_base_units_fn

    def build_plan(self, planning_input: TradePlanningInput) -> TradePlanDecision:
        pool_spot_price = self.rpc.get_price()
        pool_twap_price = planning_input.last_twap

        binance_price = self.exchange.get_price()
        taker_fee = self.exchange.taker_fee
        binance_net_sell_price = compute_net_sell_price(binance_price, taker_fee)

        threshold = planning_input.discrepancy_global_threshold
        signed_discrepancy = compute_signed_discrepancy(pool_spot_price, binance_net_sell_price)

        market = MarketSnapshot(
            pool_spot_price=pool_spot_price,
            pool_twap_price=pool_twap_price,
            binance_price=binance_price,
            binance_net_sell_price=binance_net_sell_price,
            taker_fee=taker_fee,
            signed_discrepancy_vs_spot=signed_discrepancy,
            threshold=threshold,
        )

        logger.info(
            "[MARKET]\n"
            f"  spot={pool_spot_price:.6f}\n"
            f"  twap={pool_twap_price:.6f}\n"
            f"  binance_net_sell={binance_net_sell_price:.6f}\n"
            f"  taker_fee={taker_fee:.6%}"
        )

        gate_pass = passes_discrepancy_gate(signed_discrepancy, threshold)
        logger.info(
            "[ENTRY GATE]\n"
            f"  signed_discrepancy_vs_spot={signed_discrepancy:+.4f}%\n"
            f"  threshold={threshold:.4f}%\n"
            f"  pass={gate_pass}"
        )
        if not gate_pass:
            logger.info("[PLAN RESULT]\n  accepted=false\n  reason=below_discrepancy_threshold")
            return TradePlanDecision(
                accepted=False,
                skip_reason="below_discrepancy_threshold",
                market=market,
                simulation=None,
            )

        sim_amount_with_decimals = self.to_base_units_fn(
            planning_input.test_deposit_token_amount,
            self.rpc.deposit_token_decimals,
        )
        sim_amount = self.from_base_units_fn(sim_amount_with_decimals, self.rpc.deposit_token_decimals)

        try:
            realized_price, deposit_returned_h, paired_returned_h = self.simulate_trade_fn(
                sim_amount_with_decimals
            )
        except Exception as e:
            logger.warning(f"[SIMULATION]\n  failed={e}")
            logger.info("[PLAN RESULT]\n  accepted=false\n  reason=simulation_failed")
            return TradePlanDecision(
                accepted=False,
                skip_reason="simulation_failed",
                market=market,
                simulation=None,
            )

        sim_pnl_pct = compute_sim_pnl_pct(
            deposit_returned=deposit_returned_h,
            paired_returned=paired_returned_h,
            sim_amount=sim_amount,
            net_sell_price=binance_net_sell_price,
        )
        wallet_target_amount = self.from_base_units_fn(
            planning_input.wallet_deposit_with_decimals,
            self.rpc.deposit_token_decimals,
        )

        deposit_price_usd = self.resolve_deposit_token_price_usd_fn()
        scaled_pnl_gross_usd, scaled_pnl_after_gas_usd = scale_pnl_usd(
            pnl_pct=sim_pnl_pct,
            target_amount=wallet_target_amount,
            deposit_price_usd=deposit_price_usd,
            gas_usd=planning_input.gas_total_cost_usd,
        )

        simulation = SimulationResult(
            sim_amount=sim_amount,
            realized_price=realized_price,
            deposit_returned=deposit_returned_h,
            paired_returned=paired_returned_h,
            sim_pnl_pct=sim_pnl_pct,
            scaled_pnl_gross_usd=scaled_pnl_gross_usd,
            scaled_pnl_after_gas_usd=scaled_pnl_after_gas_usd,
            wallet_target_amount=wallet_target_amount,
        )

        logger.info(
            "[SIMULATION]\n"
            f"  sim_amount={sim_amount:.6f}\n"
            f"  realized_price={realized_price:.6f}\n"
            f"  deposit_returned={deposit_returned_h:.6f}\n"
            f"  paired_returned={paired_returned_h:.6f}"
        )
        logger.info(
            "[PLAN PNL]\n"
            f"  sim_pnl_pct={sim_pnl_pct:+.6%}\n"
            f"  scaled_pnl_gross_usd={scaled_pnl_gross_usd:+.6f}\n"
            f"  scaled_pnl_after_gas_usd={scaled_pnl_after_gas_usd:+.6f}\n"
            f"  wallet_target_amount={wallet_target_amount:.6f}"
        )

        pnl_pass = passes_pnl_gate(scaled_pnl_after_gas_usd, planning_input.min_expected_pnl)
        if not pnl_pass:
            logger.info(
                "[PLAN RESULT]\n"
                "  accepted=false\n"
                "  reason=below_min_expected_pnl\n"
                f"  min_expected_pnl={planning_input.min_expected_pnl:.6f}"
            )
            return TradePlanDecision(
                accepted=False,
                skip_reason="below_min_expected_pnl",
                market=market,
                simulation=simulation,
            )

        logger.info("[PLAN RESULT]\n  accepted=true\n  reason=ok")
        return TradePlanDecision(
            accepted=True,
            skip_reason=None,
            market=market,
            simulation=simulation,
        )
