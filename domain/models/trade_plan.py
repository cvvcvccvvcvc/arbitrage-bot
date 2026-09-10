"""
Dataclasses for plan-phase outputs.
"""

from dataclasses import dataclass
from typing import Optional

from domain.models.exchange import MarketExitQuote, MarketSellQuote, SellRoutePlan


@dataclass(frozen=True)
class MarketSnapshot:
    pool_spot_price: float
    pool_twap_price: float
    binance_price: float
    binance_net_sell_price: float
    taker_fee: float
    signed_discrepancy_vs_spot: float
    threshold: float


@dataclass(frozen=True)
class SimulationResult:
    target_amount_with_decimals: int
    sim_amount: float
    realized_price: float
    deposit_returned: float
    paired_returned: float
    sim_pnl_pct: float
    expected_pnl_gross_usd: float
    latency_risk_bps: float
    latency_risk_usd: float
    expected_pnl_after_costs_usd: float
    trade_amount: float
    market_sell_quote: Optional[MarketSellQuote]
    modeled_paired_returned: float = 0.0
    modeled_pnl_after_costs_usd: float = 0.0
    size_selection_elapsed_ms: float = 0.0
    size_limiting_factor: str = "configured"
    paired_available_at_plan: float = 0.0
    vault_valuation_price: float = 0.0
    vault_snapshot_block: int | None = None
    market_exit_quote: Optional[MarketExitQuote] = None
    sell_route: Optional[SellRoutePlan] = None
    route_increment_usd: float = 0.0


@dataclass(frozen=True)
class TradePlanDecision:
    accepted: bool
    skip_reason: Optional[str]
    market: MarketSnapshot
    simulation: Optional[SimulationResult]
    attempt_id: str = ""
    planning_elapsed_ms: float = 0.0
