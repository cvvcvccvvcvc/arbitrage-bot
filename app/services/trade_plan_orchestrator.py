"""
Trade plan orchestration service.
"""

from dataclasses import dataclass, replace
from typing import Callable

from loguru import logger

from domain.models.trade_plan import MarketSnapshot, SimulationResult, TradePlanDecision
from domain.planners.trade import (
    compute_expected_pnl_usd,
    compute_net_sell_price,
    compute_signed_discrepancy,
    compute_sim_pnl_pct,
    passes_discrepancy_gate,
    passes_pnl_gate,
    scale_pnl_usd,
)
from domain.planners.trade_execution import plan_trade_amount
from domain.planners.volatility_metrics import (
    compute_horizon_volatility_bps,
    compute_latency_risk_bps,
)


@dataclass(frozen=True)
class TradePlanningInput:
    wallet_deposit_with_decimals: int
    configured_amount: str
    last_twap: float
    discrepancy_global_threshold: float
    min_expected_pnl: float
    gas_total_cost_usd: float
    latency_horizon_seconds: int = 0
    latency_risk_lookback_seconds: int = 0
    latency_risk_sigma_multiplier: float = 0.0
    latency_risk_floor_bps: float = 0.0


class TradePlanOrchestrator:
    def __init__(
        self,
        *,
        rpc,
        exchange,
        simulate_trade_fn: Callable[[int], tuple[float, float, float]],
        resolve_deposit_token_price_usd_fn: Callable[[], float],
        from_base_units_fn: Callable[[int, int], float],
    ):
        self.rpc = rpc
        self.exchange = exchange
        self.simulate_trade_fn = simulate_trade_fn
        self.resolve_deposit_token_price_usd_fn = resolve_deposit_token_price_usd_fn
        self.from_base_units_fn = from_base_units_fn

    def build_plan(self, planning_input: TradePlanningInput) -> TradePlanDecision:
        pool_spot_price = self.rpc.get_price()
        pool_twap_price = planning_input.last_twap

        direct_pair = not bool(getattr(self.exchange, "additional_pair", False))
        if direct_pair:
            # This is intentionally only a cheap prefilter. Exact depth and
            # commissions are evaluated after the vault simulation.
            binance_price = self.exchange.get_best_bid_price()
            taker_fee = 0.0
            binance_net_sell_price = binance_price
        else:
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
            f"  prefilter_sell_price={binance_net_sell_price:.6f}\n"
            f"  prefilter_taker_fee={taker_fee:.6%}"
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

        trade_amount_plan = plan_trade_amount(
            configured_amount=planning_input.configured_amount,
            wallet_deposit_with_decimals=planning_input.wallet_deposit_with_decimals,
            deposit_token_decimals=self.rpc.deposit_token_decimals,
        )
        if trade_amount_plan.action == "skip":
            logger.info("[PLAN RESULT]\n  accepted=false\n  reason=non_positive_amount")
            return TradePlanDecision(
                accepted=False,
                skip_reason="non_positive_amount",
                market=market,
                simulation=None,
            )

        sim_amount_with_decimals = trade_amount_plan.amount_with_decimals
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

        logger.info(
            "[VAULT SIMULATION]\n"
            f"  sim_amount={sim_amount:.6f}\n"
            f"  realized_price={realized_price:.6f}\n"
            f"  deposit_returned={deposit_returned_h:.6f}\n"
            f"  paired_returned={paired_returned_h:.6f}"
        )

        deposit_price_usd = self.resolve_deposit_token_price_usd_fn()
        market_sell_quote = None
        latency_sigma_bps = 0.0
        latency_risk_bps = 0.0
        latency_risk_usd = 0.0

        if direct_pair:
            try:
                if planning_input.latency_risk_sigma_multiplier < 0:
                    raise ValueError("Latency sigma multiplier cannot be negative")
                if planning_input.latency_risk_sigma_multiplier > 0:
                    points = self.exchange.get_recent_1s_price_points(
                        planning_input.latency_risk_lookback_seconds
                    )
                    latency_sigma_bps = compute_horizon_volatility_bps(
                        data=points,
                        horizon_seconds=planning_input.latency_horizon_seconds,
                    )
                latency_risk_bps = compute_latency_risk_bps(
                    sigma_bps=latency_sigma_bps,
                    sigma_multiplier=planning_input.latency_risk_sigma_multiplier,
                    floor_bps=planning_input.latency_risk_floor_bps,
                )
            except Exception as error:
                logger.warning(f"[MARKET RISK]\n  failed={error}")
                logger.info("[PLAN RESULT]\n  accepted=false\n  reason=market_risk_failed")
                return TradePlanDecision(
                    accepted=False,
                    skip_reason="market_risk_failed",
                    market=market,
                    simulation=None,
                )

            try:
                # Execution currently rounds the vault output to four decimal
                # places before applying Binance LOT_SIZE normalization.
                paired_to_sell = round(paired_returned_h, 4)
                market_sell_quote = self.exchange.get_market_sell_quote(paired_to_sell)
            except Exception as error:
                logger.warning(f"[MARKET QUOTE]\n  failed={error}")
                logger.info("[PLAN RESULT]\n  accepted=false\n  reason=market_quote_failed")
                return TradePlanDecision(
                    accepted=False,
                    skip_reason="market_quote_failed",
                    market=market,
                    simulation=None,
                )

            exact_net_sell_price = float(
                market_sell_quote.net_quote / market_sell_quote.executable_quantity
            )
            exact_discrepancy = compute_signed_discrepancy(
                pool_spot_price,
                exact_net_sell_price,
            )
            market = replace(
                market,
                binance_price=float(market_sell_quote.best_bid_price),
                binance_net_sell_price=exact_net_sell_price,
                taker_fee=float(market_sell_quote.commission_rate),
                signed_discrepancy_vs_spot=exact_discrepancy,
            )
            logger.info(
                "[MARKET QUOTE]\n"
                f"  quantity={float(market_sell_quote.executable_quantity):.6f}\n"
                f"  best_bid={float(market_sell_quote.best_bid_price):.8f}\n"
                f"  vwap={float(market_sell_quote.vwap_price):.8f}\n"
                f"  depth_cost_bps={float(market_sell_quote.depth_cost_bps):.4f}\n"
                f"  commission_rate={float(market_sell_quote.commission_rate):.6%}\n"
                f"  expected_commission={float(market_sell_quote.expected_commission):.6f}\n"
                f"  discount_applied={market_sell_quote.commission_discount_applied}\n"
                f"  net_quote={float(market_sell_quote.net_quote):.6f}\n"
                f"  exact_discrepancy={exact_discrepancy:+.4f}%"
            )
            logger.info(
                "[MARKET RISK]\n"
                f"  horizon_seconds={planning_input.latency_horizon_seconds}\n"
                f"  lookback_seconds={planning_input.latency_risk_lookback_seconds}\n"
                f"  sigma_bps={latency_sigma_bps:.4f}\n"
                f"  sigma_multiplier={planning_input.latency_risk_sigma_multiplier:.4f}\n"
                f"  floor_bps={planning_input.latency_risk_floor_bps:.4f}\n"
                f"  reserve_bps={latency_risk_bps:.4f}"
            )
            expected_pnl_gross_usd, latency_risk_usd, expected_pnl_after_costs_usd = (
                compute_expected_pnl_usd(
                    deposit_returned=deposit_returned_h,
                    market_sell_gross_quote=float(market_sell_quote.gross_quote),
                    market_sell_net_quote=float(market_sell_quote.net_quote),
                    trade_amount=sim_amount,
                    deposit_price_usd=deposit_price_usd,
                    gas_usd=planning_input.gas_total_cost_usd,
                    latency_risk_bps=latency_risk_bps,
                )
            )
            sim_pnl_pct = (
                deposit_returned_h + float(market_sell_quote.net_quote)
            ) / sim_amount - 1
        else:
            if (
                planning_input.latency_risk_sigma_multiplier > 0
                or planning_input.latency_risk_floor_bps > 0
            ):
                logger.info(
                    "[PLAN RESULT]\n"
                    "  accepted=false\n"
                    "  reason=latency_risk_unsupported_for_routed_pair"
                )
                return TradePlanDecision(
                    accepted=False,
                    skip_reason="latency_risk_unsupported_for_routed_pair",
                    market=market,
                    simulation=None,
                )
            sim_pnl_pct = compute_sim_pnl_pct(
                deposit_returned=deposit_returned_h,
                paired_returned=paired_returned_h,
                sim_amount=sim_amount,
                net_sell_price=binance_net_sell_price,
            )
            expected_pnl_gross_usd, expected_pnl_after_costs_usd = scale_pnl_usd(
                pnl_pct=sim_pnl_pct,
                target_amount=sim_amount,
                deposit_price_usd=deposit_price_usd,
                gas_usd=planning_input.gas_total_cost_usd,
            )

        simulation = SimulationResult(
            target_amount_with_decimals=sim_amount_with_decimals,
            sim_amount=sim_amount,
            realized_price=realized_price,
            deposit_returned=deposit_returned_h,
            paired_returned=paired_returned_h,
            sim_pnl_pct=sim_pnl_pct,
            expected_pnl_gross_usd=expected_pnl_gross_usd,
            latency_risk_bps=latency_risk_bps,
            latency_risk_usd=latency_risk_usd,
            expected_pnl_after_costs_usd=expected_pnl_after_costs_usd,
            trade_amount=sim_amount,
            market_sell_quote=market_sell_quote,
        )

        logger.info(
            "[PLAN PNL]\n"
            f"  sim_pnl_pct={sim_pnl_pct:+.6%}\n"
            f"  expected_pnl_gross_usd={expected_pnl_gross_usd:+.6f}\n"
            f"  latency_risk_bps={latency_risk_bps:.4f}\n"
            f"  latency_risk_usd={latency_risk_usd:.6f}\n"
            f"  expected_pnl_after_costs_usd={expected_pnl_after_costs_usd:+.6f}\n"
            f"  trade_amount={sim_amount:.6f}"
        )

        pnl_pass = passes_pnl_gate(
            expected_pnl_after_costs_usd,
            planning_input.min_expected_pnl,
        )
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
