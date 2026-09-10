"""Trade plan orchestration service."""

from dataclasses import dataclass, replace
import time
from typing import Callable
from uuid import uuid4

from loguru import logger

from domain.models.exchange import MarketExitContext, MarketExitQuote, SellRoutePlan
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
from domain.planners.trade_size import select_optimal_trade_size_for_routes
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
    vault_deposit_amount: float | None = None
    vault_paired_amount: float | None = None
    vault_valuation_price: float | None = None
    vault_snapshot_block: int | None = None
    vault_pool_spot_price: float | None = None
    route_min_increment_usd: float = 0.05


class TradePlanOrchestrator:
    def __init__(
        self,
        *,
        rpc,
        exchange,
        simulate_trade_fn: Callable[[int], tuple[float, float, float]],
        resolve_deposit_token_price_usd_fn: Callable[[], float],
        from_base_units_fn: Callable[[int, int], float],
        time_fn=time.perf_counter,
        attempt_id_fn=lambda: uuid4().hex,
    ):
        self.rpc = rpc
        self.exchange = exchange
        self.simulate_trade_fn = simulate_trade_fn
        self.resolve_deposit_token_price_usd_fn = resolve_deposit_token_price_usd_fn
        self.from_base_units_fn = from_base_units_fn
        self.time_fn = time_fn
        self.attempt_id_fn = attempt_id_fn

    def _finish(
        self,
        *,
        started_at: float,
        attempt_id: str,
        accepted: bool,
        reason: str | None,
        market: MarketSnapshot,
        simulation: SimulationResult | None,
    ) -> TradePlanDecision:
        elapsed_ms = (self.time_fn() - started_at) * 1000
        size_elapsed_ms = simulation.size_selection_elapsed_ms if simulation else 0.0
        logger.info(
            "[PLAN TIMING]\n"
            f"  attempt_id={attempt_id}\n"
            f"  planning_elapsed_ms={elapsed_ms:.3f}\n"
            f"  size_selection_elapsed_ms={size_elapsed_ms:.3f}"
        )
        return TradePlanDecision(
            accepted=accepted,
            skip_reason=reason,
            market=market,
            simulation=simulation,
            attempt_id=attempt_id,
            planning_elapsed_ms=elapsed_ms,
        )

    def _latency_risk(self, planning_input: TradePlanningInput) -> tuple[float, float]:
        if planning_input.latency_risk_sigma_multiplier < 0:
            raise ValueError("Latency sigma multiplier cannot be negative")
        sigma_bps = 0.0
        if planning_input.latency_risk_sigma_multiplier > 0:
            points = self.exchange.get_recent_1s_price_points(
                planning_input.latency_risk_lookback_seconds
            )
            sigma_bps = compute_horizon_volatility_bps(
                data=points,
                horizon_seconds=planning_input.latency_horizon_seconds,
            )
        risk_bps = compute_latency_risk_bps(
            sigma_bps=sigma_bps,
            sigma_multiplier=planning_input.latency_risk_sigma_multiplier,
            floor_bps=planning_input.latency_risk_floor_bps,
        )
        return sigma_bps, risk_bps

    def _finish_rejected(
        self,
        *,
        started_at: float,
        attempt_id: str,
        reason: str,
        market: MarketSnapshot,
        simulation: SimulationResult | None = None,
    ) -> TradePlanDecision:
        logger.info(f"[PLAN RESULT]\n  accepted=false\n  reason={reason}")
        return self._finish(
            started_at=started_at,
            attempt_id=attempt_id,
            accepted=False,
            reason=reason,
            market=market,
            simulation=simulation,
        )

    def build_plan(self, planning_input: TradePlanningInput) -> TradePlanDecision:
        started_at = self.time_fn()
        attempt_id = self.attempt_id_fn()
        optimal_mode = planning_input.configured_amount == "optimal"
        if optimal_mode:
            if planning_input.vault_pool_spot_price is None:
                raise ValueError("Optimal sizing requires a pinned pool spot price")
            pool_spot_price = planning_input.vault_pool_spot_price
        else:
            pool_spot_price = self.rpc.get_price()
        pool_twap_price = planning_input.last_twap

        direct_pair = not bool(getattr(self.exchange, "additional_pair", False))
        if optimal_mode:
            binance_price = self.exchange.get_best_market_exit_price()
            taker_fee = 0.0
            binance_net_sell_price = binance_price
        elif direct_pair:
            binance_price = self.exchange.get_best_bid_price()
            taker_fee = 0.0
            binance_net_sell_price = binance_price
        else:
            binance_price = self.exchange.get_price()
            taker_fee = self.exchange.taker_fee
            binance_net_sell_price = compute_net_sell_price(binance_price, taker_fee)

        threshold = planning_input.discrepancy_global_threshold
        signed_discrepancy = compute_signed_discrepancy(
            pool_spot_price,
            binance_net_sell_price,
        )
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
            f"  attempt_id={attempt_id}\n"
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
            return self._finish_rejected(
                started_at=started_at,
                attempt_id=attempt_id,
                reason="below_discrepancy_threshold",
                market=market,
            )

        initial_exit_contexts: tuple[MarketExitContext, ...] | None = None
        selected_sell_route: SellRoutePlan | None = None
        market_exit_quote: MarketExitQuote | None = None
        route_increment_usd = 0.0
        size_selection_elapsed_ms = 0.0
        modeled_paired_returned = 0.0
        modeled_pnl_after_costs_usd = 0.0
        size_limiting_factor = "configured"
        paired_available_at_plan = 0.0
        latency_sigma_bps = 0.0
        latency_risk_bps = 0.0

        if optimal_mode:
            if not direct_pair or str(getattr(self.exchange, "symbol", "")) != "SUSDC":
                raise ValueError("deposit_token_amount=optimal is supported only for SUSDC")
            if (
                planning_input.vault_deposit_amount is None
                or planning_input.vault_paired_amount is None
                or planning_input.vault_valuation_price is None
                or planning_input.vault_snapshot_block is None
            ):
                raise ValueError(
                    "Optimal sizing requires pinned vault inventory and valuation"
                )
            try:
                latency_sigma_bps, latency_risk_bps = self._latency_risk(planning_input)
                deposit_price_usd = self.resolve_deposit_token_price_usd_fn()
                initial_exit_contexts = self.exchange.get_market_exit_contexts()
                size_started_at = self.time_fn()
                size_plan = select_optimal_trade_size_for_routes(
                    wallet_amount_with_decimals=planning_input.wallet_deposit_with_decimals,
                    deposit_token_decimals=self.rpc.deposit_token_decimals,
                    vault_deposit_amount=planning_input.vault_deposit_amount,
                    vault_paired_amount=planning_input.vault_paired_amount,
                    valuation_price=planning_input.vault_valuation_price,
                    deposit_price_usd=deposit_price_usd,
                    gas_usd=planning_input.gas_total_cost_usd,
                    latency_risk_bps=latency_risk_bps,
                    contexts=initial_exit_contexts,
                    route_min_increment_usd=planning_input.route_min_increment_usd,
                    discount_balance_safety_factor=self.exchange.DISCOUNT_BALANCE_SAFETY_FACTOR,
                )
                size_selection_elapsed_ms = (self.time_fn() - size_started_at) * 1000
            except Exception as error:
                logger.warning(f"[SIZE SELECTION]\n  failed={error}")
                return self._finish_rejected(
                    started_at=started_at,
                    attempt_id=attempt_id,
                    reason="size_selection_failed",
                    market=market,
                )
            if size_plan.action == "skip":
                return self._finish_rejected(
                    started_at=started_at,
                    attempt_id=attempt_id,
                    reason=size_plan.reason,
                    market=market,
                )
            sim_amount_with_decimals = size_plan.amount_with_decimals
            modeled_paired_returned = size_plan.modeled_paired_returned
            modeled_pnl_after_costs_usd = size_plan.modeled_pnl_after_costs_usd
            size_limiting_factor = size_plan.limiting_factor
            selected_sell_route = size_plan.sell_route
            paired_available_at_plan = min(
                float(context.sell.paired_available)
                for context in initial_exit_contexts
            )
            logger.info(
                "[SIZE SELECTION]\n"
                f"  attempt_id={attempt_id}\n"
                f"  amount={size_plan.amount_token:.6f}\n"
                f"  vault_snapshot_block={planning_input.vault_snapshot_block}\n"
                f"  vault_valuation_price={planning_input.vault_valuation_price:.8f}\n"
                f"  modeled_paired={modeled_paired_returned:.6f}\n"
                f"  modeled_pnl_after_costs_usd={modeled_pnl_after_costs_usd:+.6f}\n"
                f"  direct_modeled_pnl_after_costs_usd="
                f"{size_plan.direct_modeled_pnl_after_costs_usd}\n"
                f"  routed_modeled_pnl_after_costs_usd="
                f"{size_plan.routed_modeled_pnl_after_costs_usd}\n"
                f"  selected_route={selected_sell_route.name if selected_sell_route else 'none'}\n"
                f"  paired_available={paired_available_at_plan:.6f}\n"
                f"  limiting_factor={size_limiting_factor}\n"
                f"  elapsed_ms={size_selection_elapsed_ms:.3f}"
            )
        else:
            trade_amount_plan = plan_trade_amount(
                configured_amount=planning_input.configured_amount,
                wallet_deposit_with_decimals=planning_input.wallet_deposit_with_decimals,
                deposit_token_decimals=self.rpc.deposit_token_decimals,
            )
            if trade_amount_plan.action == "skip":
                return self._finish_rejected(
                    started_at=started_at,
                    attempt_id=attempt_id,
                    reason="non_positive_amount",
                    market=market,
                )
            sim_amount_with_decimals = trade_amount_plan.amount_with_decimals

        sim_amount = self.from_base_units_fn(
            sim_amount_with_decimals,
            self.rpc.deposit_token_decimals,
        )
        try:
            realized_price, deposit_returned_h, paired_returned_h = self.simulate_trade_fn(
                sim_amount_with_decimals
            )
        except Exception as error:
            logger.warning(f"[SIMULATION]\n  failed={error}")
            return self._finish_rejected(
                started_at=started_at,
                attempt_id=attempt_id,
                reason="simulation_failed",
                market=market,
            )

        logger.info(
            "[VAULT SIMULATION]\n"
            f"  sim_amount={sim_amount:.6f}\n"
            f"  realized_price={realized_price:.6f}\n"
            f"  deposit_returned={deposit_returned_h:.6f}\n"
            f"  paired_returned={paired_returned_h:.6f}"
        )

        if not optimal_mode:
            deposit_price_usd = self.resolve_deposit_token_price_usd_fn()
        market_sell_quote = None
        latency_risk_usd = 0.0

        if direct_pair:
            if not optimal_mode:
                try:
                    latency_sigma_bps, latency_risk_bps = self._latency_risk(planning_input)
                except Exception as error:
                    logger.warning(f"[MARKET RISK]\n  failed={error}")
                    return self._finish_rejected(
                        started_at=started_at,
                        attempt_id=attempt_id,
                        reason="market_risk_failed",
                        market=market,
                    )
            try:
                paired_to_sell = round(paired_returned_h, 4)
                if optimal_mode:
                    assert initial_exit_contexts is not None
                    final_exit_contexts = self.exchange.refresh_market_exit_contexts(
                        initial_exit_contexts
                    )
                    paired_available_at_plan = min(
                        float(context.sell.paired_available)
                        for context in final_exit_contexts
                    )
                    inventory_buffer_rate = max(
                        float(context.sell.inventory_buffer_rate)
                        for context in final_exit_contexts
                    )
                    needed_with_buffer = paired_to_sell * (1 + inventory_buffer_rate)
                    if needed_with_buffer > paired_available_at_plan:
                        return self._finish_rejected(
                            started_at=started_at,
                            attempt_id=attempt_id,
                            reason="insufficient_ready_reserve",
                            market=market,
                        )
                    market_exit_quote, exit_quotes = self.exchange.quote_market_exit_contexts(
                        final_exit_contexts,
                        paired_to_sell,
                        deposit_price_usd=deposit_price_usd,
                        route_min_increment_usd=planning_input.route_min_increment_usd,
                    )
                    market_sell_quote = market_exit_quote.first_leg
                    selected_sell_route = market_exit_quote.route
                    direct_quote = exit_quotes.get("direct")
                    routed_quote = exit_quotes.get("via_usdt")
                    if direct_quote is not None and routed_quote is not None:
                        route_increment_usd = (
                            float(routed_quote.net_quote - direct_quote.net_quote)
                            * deposit_price_usd
                        )
                else:
                    market_sell_quote = self.exchange.get_market_sell_quote(paired_to_sell)
            except Exception as error:
                logger.warning(f"[MARKET QUOTE]\n  failed={error}")
                return self._finish_rejected(
                    started_at=started_at,
                    attempt_id=attempt_id,
                    reason="market_quote_failed",
                    market=market,
                )

            economic_quote = market_exit_quote or market_sell_quote
            exact_net_sell_price = float(
                economic_quote.net_quote / economic_quote.executable_quantity
            )
            exact_discrepancy = compute_signed_discrepancy(
                pool_spot_price,
                exact_net_sell_price,
            )
            market = replace(
                market,
                binance_price=float(economic_quote.best_bid_price),
                binance_net_sell_price=exact_net_sell_price,
                taker_fee=float(economic_quote.commission_rate),
                signed_discrepancy_vs_spot=exact_discrepancy,
            )
            expected_pnl_gross_usd, latency_risk_usd, expected_pnl_after_costs_usd = (
                compute_expected_pnl_usd(
                    deposit_returned=deposit_returned_h,
                    market_sell_gross_quote=float(economic_quote.gross_quote),
                    market_sell_net_quote=float(economic_quote.net_quote),
                    trade_amount=sim_amount,
                    deposit_price_usd=deposit_price_usd,
                    gas_usd=planning_input.gas_total_cost_usd,
                    latency_risk_bps=latency_risk_bps,
                )
            )
            sim_pnl_pct = (
                deposit_returned_h + float(economic_quote.net_quote)
            ) / sim_amount - 1
            logger.info(
                "[MARKET QUOTE]\n"
                f"  route={selected_sell_route.name if selected_sell_route else 'direct'}\n"
                f"  route_increment_usd={route_increment_usd:+.6f}\n"
                f"  quantity={float(economic_quote.executable_quantity):.6f}\n"
                f"  best_bid={float(economic_quote.best_bid_price):.8f}\n"
                f"  vwap={float(economic_quote.vwap_price):.8f}\n"
                f"  depth_cost_bps={float(economic_quote.depth_cost_bps):.4f}\n"
                f"  commission_rate={float(economic_quote.commission_rate):.6%}\n"
                f"  expected_commission={float(economic_quote.expected_commission):.6f}\n"
                f"  discount_applied={economic_quote.commission_discount_applied}\n"
                f"  net_quote={float(economic_quote.net_quote):.6f}\n"
                f"  exact_discrepancy={exact_discrepancy:+.4f}%"
            )
            logger.info(
                "[MARKET RISK]\n"
                f"  horizon_seconds={planning_input.latency_horizon_seconds}\n"
                f"  lookback_seconds={planning_input.latency_risk_lookback_seconds}\n"
                f"  sigma_bps={latency_sigma_bps:.4f}\n"
                f"  reserve_bps={latency_risk_bps:.4f}"
            )
        else:
            if (
                planning_input.latency_risk_sigma_multiplier > 0
                or planning_input.latency_risk_floor_bps > 0
            ):
                return self._finish_rejected(
                    started_at=started_at,
                    attempt_id=attempt_id,
                    reason="latency_risk_unsupported_for_routed_pair",
                    market=market,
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
            modeled_paired_returned=modeled_paired_returned,
            modeled_pnl_after_costs_usd=modeled_pnl_after_costs_usd,
            size_selection_elapsed_ms=size_selection_elapsed_ms,
            size_limiting_factor=size_limiting_factor,
            paired_available_at_plan=paired_available_at_plan,
            vault_valuation_price=(
                planning_input.vault_valuation_price or 0.0
            ),
            vault_snapshot_block=planning_input.vault_snapshot_block,
            market_exit_quote=market_exit_quote,
            sell_route=selected_sell_route,
            route_increment_usd=route_increment_usd,
        )
        logger.info(
            "[PLAN PNL]\n"
            f"  attempt_id={attempt_id}\n"
            f"  expected_pnl_gross_usd={expected_pnl_gross_usd:+.6f}\n"
            f"  latency_risk_usd={latency_risk_usd:.6f}\n"
            f"  expected_pnl_after_costs_usd={expected_pnl_after_costs_usd:+.6f}\n"
            f"  trade_amount={sim_amount:.6f}"
        )

        if not passes_pnl_gate(
            expected_pnl_after_costs_usd,
            planning_input.min_expected_pnl,
        ):
            return self._finish_rejected(
                started_at=started_at,
                attempt_id=attempt_id,
                reason="below_min_expected_pnl",
                market=market,
                simulation=simulation,
            )

        logger.info("[PLAN RESULT]\n  accepted=true\n  reason=ok")
        return self._finish(
            started_at=started_at,
            attempt_id=attempt_id,
            accepted=True,
            reason=None,
            market=market,
            simulation=simulation,
        )
