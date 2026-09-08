"""Pure market-sell depth and commission calculations."""

from decimal import Decimal

from domain.models.exchange import CommissionSchedule, MarketSellQuote, OrderBookLevel


_ZERO = Decimal("0")
_ONE = Decimal("1")
_BPS = Decimal("10000")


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

    remaining = quantity
    gross_quote = _ZERO
    levels_consumed = 0
    previous_price: Decimal | None = None

    for level in bids:
        if (
            not level.price.is_finite()
            or not level.quantity.is_finite()
            or level.price <= _ZERO
            or level.quantity <= _ZERO
        ):
            raise ValueError("Order book bid price and quantity must be positive")
        if previous_price is not None and level.price > previous_price:
            raise ValueError("Order book bids must be sorted by descending price")
        previous_price = level.price

        filled = min(remaining, level.quantity)
        if filled > _ZERO:
            gross_quote += filled * level.price
            remaining -= filled
            levels_consumed += 1
        if remaining == _ZERO:
            break

    if remaining > _ZERO:
        raise ValueError(
            f"Insufficient bid depth: missing {format(remaining, 'f')} base units"
        )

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
