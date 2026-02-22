"""
Dataclasses for plan-phase outputs.
"""

from dataclasses import dataclass
from typing import Optional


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
    sim_amount: float
    realized_price: float
    deposit_returned: float
    paired_returned: float
    sim_pnl_pct: float
    scaled_pnl_gross_usd: float
    scaled_pnl_after_gas_usd: float
    wallet_target_amount: float


@dataclass(frozen=True)
class TradePlanDecision:
    accepted: bool
    skip_reason: Optional[str]
    market: MarketSnapshot
    simulation: Optional[SimulationResult]

