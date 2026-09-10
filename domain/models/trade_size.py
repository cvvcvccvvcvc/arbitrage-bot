"""Typed contracts for local ICHI trade-size selection."""

from dataclasses import dataclass
from typing import Literal

from domain.models.exchange import MarketExitQuote, SellRoutePlan


@dataclass(frozen=True)
class TradeSizePlan:
    action: Literal["execute", "skip"]
    reason: str
    amount_with_decimals: int
    amount_token: float
    modeled_paired_returned: float
    modeled_pnl_after_costs_usd: float
    limiting_factor: str
    sell_route: SellRoutePlan | None = None
    market_exit_quote: MarketExitQuote | None = None
    direct_modeled_pnl_after_costs_usd: float | None = None
    routed_modeled_pnl_after_costs_usd: float | None = None
