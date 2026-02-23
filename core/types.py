"""Shared value objects used across app/adapters/core layers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TradeInfo:
    """Result of on-chain trade cycle (deposit + withdraw)."""

    deposit_returned: float
    paired_returned: float
    realized_price: float
    deposit_receipt: dict[str, Any]
    withdraw_receipt: dict[str, Any]


@dataclass(frozen=True)
class DiscrepancyResult:
    """Result of pool-vs-exchange discrepancy calculation."""

    is_tradeable: bool
    discrepancy_pct: float


@dataclass(frozen=True)
class VolatilityCheck:
    """Result of pre-trade volatility/TWAP condition evaluation."""

    should_skip: bool
    volatility: float
    twap: float
    reason: str


@dataclass(frozen=True)
class PnLResult:
    """Legacy expected-PnL result contract."""

    pnl: float
    pnl_with_gas: float
    pnl_pct: float
    realized_discrepancy_pct: float


@dataclass(frozen=True)
class OrderPlan:
    """Sell execution plan produced by pure order planner."""

    order_type: str
    quantities: tuple[float, ...]
    needs_rebalance_first: bool


@dataclass(frozen=True)
class BalanceSnapshot:
    """Explicit snapshot for trade logging to avoid hidden cache coupling."""

    paired_futures: float
    paired_spot: float
    deposit_spot: float
    wallet_paired: float
