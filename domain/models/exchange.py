"""
Exchange-facing value objects used across planning and execution.
"""

from __future__ import annotations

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
    min_qty: Decimal = Decimal("0")
    max_qty: Decimal = Decimal("Infinity")
    market_min_qty: Decimal = Decimal("0")
    market_max_qty: Decimal = Decimal("Infinity")
    market_step_size: Decimal = Decimal("0")
    min_notional: Decimal = Decimal("0")
    max_notional: Decimal = Decimal("Infinity")
    notional_avg_price_mins: int = 0


@dataclass(frozen=True)
class CommissionSchedule:
    """Current account commission rates for one exchange symbol."""

    standard_taker: Decimal
    standard_seller: Decimal
    special_taker: Decimal
    special_seller: Decimal
    tax_taker: Decimal
    tax_seller: Decimal
    discount_enabled: bool
    discount_asset: str
    discount_multiplier: Decimal
    standard_buyer: Decimal = Decimal("0")
    special_buyer: Decimal = Decimal("0")
    tax_buyer: Decimal = Decimal("0")


@dataclass(frozen=True)
class OrderBookLevel:
    price: Decimal
    quantity: Decimal


@dataclass(frozen=True)
class MarketSellQuote:
    """Executable sell estimate at the current bid depth, before submission."""

    executable_quantity: Decimal
    best_bid_price: Decimal
    vwap_price: Decimal
    gross_quote: Decimal
    commission_rate: Decimal
    expected_commission: Decimal
    net_quote: Decimal
    depth_cost_bps: Decimal
    levels_consumed: int
    commission_discount_applied: bool


@dataclass(frozen=True)
class MarketSellContext:
    """One reusable Binance snapshot for local sell-size evaluation."""

    symbol_meta: SymbolMeta
    commission_schedule: CommissionSchedule
    bids: tuple[OrderBookLevel, ...]
    discount_balance_quote_value: Decimal | None
    paired_available: Decimal
    inventory_buffer_rate: Decimal
    captured_at_monotonic: float
    notional_reference_price: Decimal | None = None


@dataclass(frozen=True)
class MarketBuyContext:
    """Quantity-independent inputs for a quote-asset MARKET BUY."""

    symbol_meta: SymbolMeta
    commission_schedule: CommissionSchedule
    asks: tuple[OrderBookLevel, ...]
    captured_at_monotonic: float
    notional_reference_price: Decimal | None = None


@dataclass(frozen=True)
class MarketExitContext:
    """One executable direct or two-leg exit route into the deposit token."""

    route: SellRoutePlan
    sell: MarketSellContext
    buy: MarketBuyContext | None
    discount_balance_deposit_value: Decimal | None


@dataclass(frozen=True)
class MarketExitQuote:
    """Economic output of one exit route expressed in the deposit token."""

    route: SellRoutePlan
    executable_quantity: Decimal
    best_bid_price: Decimal
    vwap_price: Decimal
    gross_quote: Decimal
    net_quote: Decimal
    expected_commission: Decimal
    commission_rate: Decimal
    depth_cost_bps: Decimal
    commission_discount_applied: bool
    first_leg: MarketSellQuote
    second_leg_quote_amount: Decimal | None = None
    second_leg_gross_base: Decimal | None = None
    second_leg_net_base: Decimal | None = None
    intermediate_residual: Decimal = Decimal("0")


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
class ExchangeResidual:
    """Confirmed intermediate inventory, valued at the conversion fill's VWAP."""

    asset: str
    amount: float
    deposit_value: float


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
    fees_in_proceeds: tuple[ExchangeFee, ...] = ()
    intermediate_residuals: tuple[ExchangeResidual, ...] = ()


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
    name: str = "configured"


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
