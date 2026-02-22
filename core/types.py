"""
Value objects for the arbitrage bot.

These dataclasses replace tuple returns and magic indexes with named, typed structures.
All are frozen (immutable) to prevent accidental mutation.
"""
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TradeInfo:
    """
    Result of an on-chain trade (deposit + withdraw cycle).

    Amounts are in raw form (with decimals applied by the caller as needed).
    """
    deposit_returned: float      # Amount of deposit token returned from vault
    paired_returned: float       # Amount of paired token received
    realized_price: float        # Effective buy price = (deposit_in - deposit_returned) / paired_returned
    deposit_receipt: dict        # Transaction receipt from deposit
    withdraw_receipt: dict       # Transaction receipt from withdraw


@dataclass(frozen=True)
class DiscrepancyResult:
    """Result of comparing pool price vs exchange price."""
    is_tradeable: bool           # True if selling on exchange is profitable
    discrepancy_pct: float       # Signed percent difference: >0 profitable, <0 unprofitable


@dataclass(frozen=True)
class VolatilityCheck:
    """Result of evaluating market conditions for trading."""
    should_skip: bool            # True if conditions are unfavorable
    volatility: float            # Annualized volatility
    twap: float                  # Time-weighted average price
    reason: str                  # "ok", "high_vol", "downtrend", "no_data"


@dataclass(frozen=True)
class PnLResult:
    """Profit/loss calculation result."""
    pnl: float                   # Raw P&L before gas
    pnl_with_gas: float          # P&L after gas costs
    pnl_pct: float               # P&L as percentage of total value
    realized_discrepancy_pct: float  # Actual discrepancy achieved


@dataclass(frozen=True)
class OrderPlan:
    """
    Plan for executing sell orders on exchange.

    Separates "what to do" from "doing it" for testability.
    """
    order_type: str              # 'single', 'split', 'wait_then_single'
    quantities: tuple            # Quantities to sell in each leg
    needs_rebalance_first: bool  # Whether to trigger rebalance before selling


@dataclass(frozen=True)
class BalanceSnapshot:
    """
    Explicit trade-time balance snapshot for logging.

    Values are in human-readable token units.
    """
    paired_futures: float
    paired_spot: float
    deposit_spot: float
    wallet_paired: float
