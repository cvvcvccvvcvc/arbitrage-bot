"""
Exchange-facing value objects used across planning and execution.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional


@dataclass(frozen=True)
class SymbolMeta:
    symbol: str
    base_asset: str
    quote_asset: str
    step_size: Decimal
    quote_precision: int


@dataclass(frozen=True)
class OrderRequest:
    symbol: str
    side: str
    quantity: Optional[str]
    quote_order_qty: Optional[str]
    sold_asset: str
    received_asset: str


@dataclass(frozen=True)
class ExchangeFee:
    """A confirmed exchange commission in the asset charged by the venue."""

    asset: str
    amount: float


@dataclass(frozen=True)
class OrderFill:
    """Confirmed gross fills; completed excludes pending or partial orders."""

    sold: float
    received: float
    sold_asset: str
    received_asset: str
    raw: Optional[dict[str, Any]]
    completed: bool = True
    fees: tuple[ExchangeFee, ...] = ()


@dataclass(frozen=True)
class SellExecutionResult:
    """Confirmed totals in the requested assets, not a live balance snapshot.

    executed records a confirmed sale; skip_reason also covers incomplete later
    legs. Success requires executed=True and skip_reason=None. A zero confirmed
    amount after an error does not prove that the remote action never happened.
    """

    sold: float
    received: float
    sold_asset: str
    received_asset: str
    raw: Optional[dict[str, Any]]
    raw1: Optional[dict[str, Any]] = None
    executed: bool = True
    skip_reason: Optional[str] = None
    fees: tuple[ExchangeFee, ...] = ()


@dataclass(frozen=True)
class WithdrawDecision:
    action: str
    reason: str
    token_amount: float
    usd_amount: float


@dataclass(frozen=True)
class HedgeSellDecision:
    action: str
    reason: str
    quantity: float
    notional_usd: float


@dataclass(frozen=True)
class SellRouteLeg:
    symbol: str
    asset_to_sell: str
    amount_source: str
    amount_multiplier: float


@dataclass(frozen=True)
class SellRoutePlan:
    legs: tuple[SellRouteLeg, ...]


@dataclass(frozen=True)
class RebalanceWithdrawDecision:
    action: str
    reason: str
    token_amount: float
    usd_amount: float
    need_withdraw: float
    balance_binance: float


@dataclass(frozen=True)
class RebalanceWithdrawExecutionResult:
    action: str
    reason: str
    token_amount: float
    usd_amount: float
    submitted: bool
    raw: Optional[dict[str, Any]] = None


@dataclass(frozen=True)
class DepositFundingExecutionResult:
    action: str
    reason: str
    submitted: bool
    token_amount: float
    usd_amount: float
    quote_asset: Optional[str] = None
    raw: Optional[Any] = None


@dataclass(frozen=True)
class SpotHedgeSellExecutionResult:
    action: str
    reason: str
    quantity: float
    notional_usd: float
    submitted: bool
    remaining_quantity: float = 0.0
    sell_result: Optional[SellExecutionResult] = None
