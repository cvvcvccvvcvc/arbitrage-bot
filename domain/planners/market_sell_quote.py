"""Pure market-sell depth and commission calculations."""

from decimal import Decimal, ROUND_DOWN
from bisect import bisect_left
from functools import lru_cache
from dataclasses import dataclass

from domain.models.exchange import (
    CommissionSchedule,
    MarketBuyContext,
    MarketExitContext,
    MarketExitQuote,
    MarketSellContext,
    MarketSellQuote,
    OrderBookLevel,
    SymbolMeta,
)


_ZERO = Decimal("0")
_ONE = Decimal("1")
_BPS = Decimal("10000")


@dataclass(frozen=True, eq=False)
class _BookIdentity:
    levels: tuple[OrderBookLevel, ...]
    descending: bool

    def __hash__(self):
        return (id(self.levels) << 1) | self.descending

    def __eq__(self, other):
        return (isinstance(other, _BookIdentity) and self.levels is other.levels
                and self.descending == other.descending)


def _cumulative_depth(levels, *, descending):
    return _cached_depth(_BookIdentity(levels, descending))


@lru_cache(maxsize=8)
def _cached_depth(book: _BookIdentity) -> tuple[tuple[Decimal, ...], tuple[Decimal, ...]]:
    """Reuse immutable snapshot depth without rehashing 100 levels per size.

    The key retains the tuple, preventing identity reuse until eviction. A
    refreshed tuple always builds new prefix sums. The cache is bounded.
    """
    levels, descending = book.levels, book.descending
    quantities, quotes = [], []
    total_quantity = total_quote = _ZERO
    previous_price = None
    for level in levels:
        if (not level.price.is_finite() or not level.quantity.is_finite()
                or level.price <= 0 or level.quantity <= 0):
            raise ValueError("Order book price and quantity must be positive")
        if previous_price is not None and (
            (descending and level.price > previous_price)
            or (not descending and level.price < previous_price)
        ):
            direction = "descending" if descending else "ascending"
            raise ValueError(f"Order book must be sorted by {direction} price")
        previous_price = level.price
        total_quantity += level.quantity
        total_quote += level.price * level.quantity
        quantities.append(total_quantity)
        quotes.append(total_quote)
    return tuple(quantities), tuple(quotes)


def _quote_for_base(quantity, levels, quantities, quotes):
    index = bisect_left(quantities, quantity)
    prior_base = quantities[index - 1] if index else _ZERO
    prior_quote = quotes[index - 1] if index else _ZERO
    return prior_quote + (quantity - prior_base) * levels[index].price, index + 1


def _floor_to_step(quantity: Decimal, step: Decimal) -> Decimal:
    if step <= _ZERO:
        return quantity
    return ((quantity // step) * step).normalize()


def normalize_market_sell_quantity(quantity: Decimal, symbol_meta: SymbolMeta) -> Decimal:
    """Normalize a base-asset MARKET SELL and enforce quantity filters."""
    quantum = Decimal("1e-" + str(symbol_meta.quote_precision))
    normalized = quantity.quantize(quantum, rounding=ROUND_DOWN)
    normalized = _floor_to_step(normalized, symbol_meta.step_size)
    if symbol_meta.market_step_size > _ZERO:
        normalized = _floor_to_step(normalized, symbol_meta.market_step_size)
        normalized = _floor_to_step(normalized, symbol_meta.step_size)
    if normalized < max(symbol_meta.min_qty, symbol_meta.market_min_qty):
        raise ValueError("Market SELL quantity is below Binance minimum")
    if normalized > min(symbol_meta.max_qty, symbol_meta.market_max_qty):
        raise ValueError("Market SELL quantity is above Binance maximum")
    return normalized


def effective_sell_commission_rate(
    schedule: CommissionSchedule,
    *,
    apply_standard_discount: bool,
) -> Decimal:
    """Return the total SELL taker rate under Binance's commission rules."""
    rates = (
        schedule.standard_taker,
        schedule.standard_seller,
        schedule.special_taker,
        schedule.special_seller,
        schedule.tax_taker,
        schedule.tax_seller,
    )
    if any(not rate.is_finite() or rate < _ZERO for rate in rates):
        raise ValueError("Commission components must be finite and non-negative")
    standard = schedule.standard_taker + schedule.standard_seller
    if apply_standard_discount:
        if not schedule.discount_enabled:
            raise ValueError("Commission discount requested but is not enabled")
        multiplier = schedule.discount_multiplier
        if not multiplier.is_finite() or multiplier <= _ZERO or multiplier > _ONE:
            raise ValueError("Commission discount multiplier must be in (0, 1]")
        standard *= multiplier

    total = standard + schedule.special_taker + schedule.special_seller
    total += schedule.tax_taker + schedule.tax_seller
    return total


def effective_buy_commission_rate(
    schedule: CommissionSchedule,
    *,
    apply_standard_discount: bool,
) -> Decimal:
    """Return the total BUY taker rate under Binance's commission rules."""
    rates = (
        schedule.standard_taker,
        schedule.standard_buyer,
        schedule.special_taker,
        schedule.special_buyer,
        schedule.tax_taker,
        schedule.tax_buyer,
    )
    if any(not rate.is_finite() or rate < _ZERO for rate in rates):
        raise ValueError("Commission components must be finite and non-negative")
    standard = schedule.standard_taker + schedule.standard_buyer
    if apply_standard_discount:
        if not schedule.discount_enabled:
            raise ValueError("Commission discount requested but is not enabled")
        multiplier = schedule.discount_multiplier
        if not multiplier.is_finite() or multiplier <= _ZERO or multiplier > _ONE:
            raise ValueError("Commission discount multiplier must be in (0, 1]")
        standard *= multiplier
    return (
        standard
        + schedule.special_taker
        + schedule.special_buyer
        + schedule.tax_taker
        + schedule.tax_buyer
    )


def _floor_quote_amount(amount: Decimal, precision: int) -> Decimal:
    quantum = Decimal("1e-" + str(precision))
    return amount.quantize(quantum, rounding=ROUND_DOWN)


def _quote_market_buy_by_quote_amount(
    *,
    quote_amount: Decimal,
    context: MarketBuyContext,
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Walk ascending asks for a MARKET BUY funded with quoteOrderQty."""
    if not quote_amount.is_finite() or quote_amount <= _ZERO:
        raise ValueError("Market buy quote amount must be positive")
    if not context.asks:
        raise ValueError("Order book has no asks")
    if (
        quote_amount < context.symbol_meta.min_notional
        or quote_amount > context.symbol_meta.max_notional
    ):
        raise ValueError(
            "Market buy notional is outside Binance symbol limits: "
            f"reference_notional={quote_amount}"
        )

    quantities, quotes = _cumulative_depth(context.asks, descending=False)
    if quote_amount > quotes[-1]:
        raise ValueError(
            "Insufficient ask depth: missing "
            f"{format(quote_amount - quotes[-1], 'f')} quote units"
        )
    index = bisect_left(quotes, quote_amount)
    prior_base = quantities[index - 1] if index else _ZERO
    prior_quote = quotes[index - 1] if index else _ZERO
    residual_price = context.asks[index].price
    gross_base = prior_base + (quote_amount - prior_quote) / residual_price

    # quoteOrderQty does not exempt a BUY from LOT_SIZE. The unspent quote
    # remains inventory; it is not a fractional USDC fill.
    gross_base = _floor_to_step(gross_base, context.symbol_meta.step_size)
    gross_base = _floor_to_step(gross_base, context.symbol_meta.market_step_size)
    min_quantity = max(
        context.symbol_meta.min_qty,
        context.symbol_meta.market_min_qty,
    )
    max_quantity = min(
        context.symbol_meta.max_qty,
        context.symbol_meta.market_max_qty,
    )
    if gross_base <= _ZERO or gross_base < min_quantity or gross_base > max_quantity:
        raise ValueError("Market BUY quantity is outside Binance symbol limits")
    spent_quote, _ = _quote_for_base(gross_base, context.asks, quantities, quotes)
    reference_notional = gross_base * (
        context.notional_reference_price or spent_quote / gross_base
    )
    if not context.symbol_meta.min_notional <= reference_notional <= context.symbol_meta.max_notional:
        raise ValueError("Rounded MARKET BUY notional is outside Binance symbol limits")
    residual = quote_amount - spent_quote
    # The unrounded walk's final ask conservatively values the residual.
    # This is accrued inventory value, not received deposit tokens.
    return gross_base, spent_quote / gross_base, residual, residual_price


def quote_market_sell(
    *,
    quantity: Decimal,
    bids: tuple[OrderBookLevel, ...],
    commission_rate: Decimal,
    commission_discount_applied: bool,
) -> MarketSellQuote:
    """Walk descending bids and estimate proceeds for an exact base quantity."""
    if not quantity.is_finite() or quantity <= _ZERO:
        raise ValueError("Market sell quantity must be positive")
    if (
        not commission_rate.is_finite()
        or commission_rate < _ZERO
        or commission_rate >= _ONE
    ):
        raise ValueError("Commission rate must be in [0, 1)")
    if not bids:
        raise ValueError("Order book has no bids")

    quantities, quotes = _cumulative_depth(bids, descending=True)
    if quantity > quantities[-1]:
        raise ValueError(
            f"Insufficient bid depth: missing {format(quantity - quantities[-1], 'f')} base units"
        )
    gross_quote, levels_consumed = _quote_for_base(quantity, bids, quantities, quotes)

    best_bid = bids[0].price
    vwap = gross_quote / quantity
    expected_commission = gross_quote * commission_rate
    net_quote = gross_quote - expected_commission
    depth_cost_bps = (best_bid - vwap) / best_bid * _BPS

    return MarketSellQuote(
        executable_quantity=quantity,
        best_bid_price=best_bid,
        vwap_price=vwap,
        gross_quote=gross_quote,
        commission_rate=commission_rate,
        expected_commission=expected_commission,
        net_quote=net_quote,
        depth_cost_bps=depth_cost_bps,
        levels_consumed=levels_consumed,
        commission_discount_applied=commission_discount_applied,
    )


def quote_market_sell_from_context(
    *,
    context: MarketSellContext,
    paired_amount: float,
    discount_balance_safety_factor: Decimal,
) -> MarketSellQuote:
    """Normalize and quote a direct SELL without performing exchange I/O."""
    quantity = normalize_market_sell_quantity(
        Decimal(str(paired_amount)),
        context.symbol_meta,
    )
    if quantity <= _ZERO:
        raise ValueError("Executable Binance market sell quantity is zero")

    undiscounted_rate = effective_sell_commission_rate(
        context.commission_schedule,
        apply_standard_discount=False,
    )
    undiscounted = quote_market_sell(
        quantity=quantity,
        bids=context.bids,
        commission_rate=undiscounted_rate,
        commission_discount_applied=False,
    )
    filter_notional = undiscounted.gross_quote
    if context.notional_reference_price is not None:
        filter_notional = quantity * context.notional_reference_price
    if (
        filter_notional < context.symbol_meta.min_notional
        or filter_notional > context.symbol_meta.max_notional
    ):
        raise ValueError(
            "Market sell notional is outside Binance symbol limits: "
            f"reference_notional={filter_notional}"
        )

    if (
        not context.commission_schedule.discount_enabled
        or context.discount_balance_quote_value is None
    ):
        return undiscounted

    discounted_rate = effective_sell_commission_rate(
        context.commission_schedule,
        apply_standard_discount=True,
    )
    required_discount_value = (
        undiscounted.gross_quote
        * discounted_rate
        * discount_balance_safety_factor
    )
    if (
        context.discount_balance_quote_value < required_discount_value
    ):
        return undiscounted

    return quote_market_sell(
        quantity=quantity,
        bids=context.bids,
        commission_rate=discounted_rate,
        commission_discount_applied=True,
    )


def quote_market_exit(
    *,
    context: MarketExitContext,
    paired_amount: float,
    discount_balance_safety_factor: Decimal,
) -> MarketExitQuote:
    """Quote one direct or two-leg exit into the deposit token, with no I/O."""
    if len(context.route.legs) not in {1, 2}:
        raise ValueError("Market exit route must contain one or two legs")
    first_leg_spec = context.route.legs[0]
    if (
        first_leg_spec.symbol != context.sell.symbol_meta.symbol
        or first_leg_spec.asset_to_sell != context.sell.symbol_meta.base_asset
        or first_leg_spec.amount_source != "input"
        or first_leg_spec.amount_multiplier != 1.0
    ):
        raise ValueError("Market exit first leg does not match its sell context")

    if context.buy is None:
        if len(context.route.legs) != 1:
            raise ValueError("Two-leg market exit requires a buy context")
        sell_quote = quote_market_sell_from_context(
            context=context.sell,
            paired_amount=paired_amount,
            discount_balance_safety_factor=discount_balance_safety_factor,
        )
        return MarketExitQuote(
            route=context.route,
            executable_quantity=sell_quote.executable_quantity,
            best_bid_price=sell_quote.best_bid_price,
            vwap_price=sell_quote.vwap_price,
            gross_quote=sell_quote.gross_quote,
            net_quote=sell_quote.net_quote,
            expected_commission=sell_quote.expected_commission,
            commission_rate=sell_quote.commission_rate,
            depth_cost_bps=sell_quote.depth_cost_bps,
            commission_discount_applied=sell_quote.commission_discount_applied,
            first_leg=sell_quote,
        )

    if len(context.route.legs) != 2:
        raise ValueError("Direct market exit cannot include a buy context")
    second_leg_spec = context.route.legs[1]
    sell_meta = context.sell.symbol_meta
    buy_meta = context.buy.symbol_meta
    if (
        second_leg_spec.symbol != buy_meta.symbol
        or second_leg_spec.asset_to_sell != sell_meta.quote_asset
        or second_leg_spec.amount_source != "previous_received"
        or second_leg_spec.amount_multiplier != 1.0
        or buy_meta.quote_asset != sell_meta.quote_asset
    ):
        raise ValueError("Market exit second leg does not match route assets")

    quantity = normalize_market_sell_quantity(
        Decimal(str(paired_amount)),
        sell_meta,
    )
    zero_fee_first = quote_market_sell(
        quantity=quantity,
        bids=context.sell.bids,
        commission_rate=_ZERO,
        commission_discount_applied=False,
    )
    sell_reference_notional = zero_fee_first.gross_quote
    if context.sell.notional_reference_price is not None:
        sell_reference_notional = quantity * context.sell.notional_reference_price
    if (
        sell_reference_notional < sell_meta.min_notional
        or sell_reference_notional > sell_meta.max_notional
    ):
        raise ValueError(
            "Market sell notional is outside Binance symbol limits: "
            f"reference_notional={sell_reference_notional}"
        )

    sell_undiscounted = effective_sell_commission_rate(
        context.sell.commission_schedule,
        apply_standard_discount=False,
    )
    buy_undiscounted = effective_buy_commission_rate(
        context.buy.commission_schedule,
        apply_standard_discount=False,
    )
    sell_discounted = sell_undiscounted
    buy_discounted = buy_undiscounted
    sell_discount_eligible = (
        context.sell.commission_schedule.discount_enabled
        and context.sell.commission_schedule.discount_asset == "BNB"
    )
    buy_discount_eligible = (
        context.buy.commission_schedule.discount_enabled
        and context.buy.commission_schedule.discount_asset == "BNB"
    )
    if sell_discount_eligible:
        sell_discounted = effective_sell_commission_rate(
            context.sell.commission_schedule,
            apply_standard_discount=True,
        )
    if buy_discount_eligible:
        buy_discounted = effective_buy_commission_rate(
            context.buy.commission_schedule,
            apply_standard_discount=True,
        )

    def build_route_quote(*, apply_discount: bool) -> MarketExitQuote:
        sell_rate = sell_discounted if apply_discount and sell_discount_eligible else sell_undiscounted
        buy_rate = buy_discounted if apply_discount and buy_discount_eligible else buy_undiscounted
        sell_discount_applied = apply_discount and sell_discount_eligible
        buy_discount_applied = apply_discount and buy_discount_eligible
        first = quote_market_sell(
            quantity=quantity,
            bids=context.sell.bids,
            commission_rate=sell_rate,
            commission_discount_applied=sell_discount_applied,
        )
        # A SELL fee paid in BNB does not reduce the USDT available for the BUY.
        second_quote_amount = first.gross_quote if sell_discount_applied else first.net_quote
        second_quote_amount = _floor_quote_amount(
            second_quote_amount,
            buy_meta.quote_precision,
        )
        second_gross_base, second_vwap, residual, residual_price = _quote_market_buy_by_quote_amount(
            quote_amount=second_quote_amount,
            context=context.buy,
        )
        second_fee_base = second_gross_base * buy_rate
        second_net_base = second_gross_base - second_fee_base
        # A discounted fee is paid in BNB, so account for its value without
        # reducing the amount that can flow into the following order.
        sell_fee_base = first.expected_commission / second_vwap if sell_discount_applied else _ZERO
        economic_net_base = second_net_base - sell_fee_base + residual / residual_price
        if economic_net_base <= _ZERO:
            raise ValueError("Market exit fees consume all routed proceeds")

        zero_fee_quote_amount = _floor_quote_amount(
            zero_fee_first.gross_quote,
            buy_meta.quote_precision,
        )
        zero_fee_base, _, zero_residual, zero_residual_price = _quote_market_buy_by_quote_amount(
            quote_amount=zero_fee_quote_amount,
            context=context.buy,
        )
        zero_fee_base += zero_residual / zero_residual_price
        expected_commission = zero_fee_base - economic_net_base
        effective_best = first.best_bid_price / context.buy.asks[0].price
        effective_vwap = zero_fee_base / quantity
        return MarketExitQuote(
            route=context.route,
            executable_quantity=quantity,
            best_bid_price=effective_best,
            vwap_price=effective_vwap,
            gross_quote=zero_fee_base,
            net_quote=economic_net_base,
            expected_commission=expected_commission,
            commission_rate=expected_commission / zero_fee_base,
            depth_cost_bps=(effective_best - effective_vwap) / effective_best * _BPS,
            commission_discount_applied=sell_discount_applied or buy_discount_applied,
            first_leg=first,
            second_leg_quote_amount=second_quote_amount,
            second_leg_gross_base=second_gross_base,
            second_leg_net_base=second_net_base,
            intermediate_residual=residual,
        )

    if (
        context.discount_balance_deposit_value is None
        or not (sell_discount_eligible or buy_discount_eligible)
    ):
        return build_route_quote(apply_discount=False)
    discounted_quote = build_route_quote(apply_discount=True)
    second_vwap = (
        (discounted_quote.second_leg_quote_amount - discounted_quote.intermediate_residual)
        / discounted_quote.second_leg_gross_base
    )
    required_discount_value = _ZERO
    if sell_discount_eligible:
        required_discount_value += (
            discounted_quote.first_leg.expected_commission / second_vwap
        )
    if buy_discount_eligible:
        required_discount_value += (
            discounted_quote.second_leg_gross_base * buy_discounted
        )
    required_discount_value *= discount_balance_safety_factor
    if context.discount_balance_deposit_value < required_discount_value:
        return build_route_quote(apply_discount=False)
    return discounted_quote


def choose_market_exit_quote(
    *,
    contexts: tuple[MarketExitContext, ...],
    paired_amount: float,
    route_min_increment_usd: Decimal,
    deposit_price_usd: Decimal,
    discount_balance_safety_factor: Decimal,
) -> tuple[MarketExitQuote, dict[str, MarketExitQuote]]:
    """Choose the best executable exit, requiring an increment for routed risk."""
    if not contexts:
        raise ValueError("At least one market exit context is required")
    if not route_min_increment_usd.is_finite() or route_min_increment_usd < _ZERO:
        raise ValueError("Route minimum increment must be finite and non-negative")
    if not deposit_price_usd.is_finite() or deposit_price_usd <= _ZERO:
        raise ValueError("Deposit-token USD price must be positive")

    quotes: dict[str, MarketExitQuote] = {}
    errors: list[str] = []
    for context in contexts:
        try:
            quote = quote_market_exit(
                context=context,
                paired_amount=paired_amount,
                discount_balance_safety_factor=discount_balance_safety_factor,
            )
        except ValueError as error:
            errors.append(f"{context.route.name}:{error}")
            continue
        if context.route.name in quotes:
            raise ValueError(f"Duplicate market exit route name: {context.route.name}")
        quotes[context.route.name] = quote
    if not quotes:
        raise ValueError("No executable market exit route: " + "; ".join(errors))

    direct = quotes.get("direct")
    if direct is None:
        return max(quotes.values(), key=lambda quote: quote.net_quote), quotes
    best = direct
    for name, quote in quotes.items():
        if name == "direct":
            continue
        increment_usd = (quote.net_quote - direct.net_quote) * deposit_price_usd
        if increment_usd >= route_min_increment_usd and quote.net_quote > best.net_quote:
            best = quote
    return best, quotes
