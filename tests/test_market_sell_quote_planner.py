from decimal import Decimal

import pytest

from domain.models.exchange import (
    CommissionSchedule,
    MarketBuyContext,
    MarketExitContext,
    MarketSellContext,
    OrderBookLevel,
    SellRouteLeg,
    SellRoutePlan,
    SymbolMeta,
)
from domain.planners.market_sell_quote import (
    choose_market_exit_quote,
    effective_buy_commission_rate,
    effective_sell_commission_rate,
    normalize_market_sell_quantity,
    quote_market_sell,
    quote_market_sell_from_context,
    quote_market_exit,
)


def _schedule(**overrides):
    values = {
        "standard_taker": Decimal("0.00095"),
        "standard_seller": Decimal("0.00005"),
        "special_taker": Decimal("0.00010"),
        "special_seller": Decimal("0.00002"),
        "tax_taker": Decimal("0.00003"),
        "tax_seller": Decimal("0.00001"),
        "discount_enabled": True,
        "discount_asset": "BNB",
        "discount_multiplier": Decimal("0.75"),
    }
    values.update(overrides)
    return CommissionSchedule(**values)


def test_effective_sell_commission_discounts_only_standard_component():
    assert effective_sell_commission_rate(
        _schedule(), apply_standard_discount=True
    ) == Decimal("0.00091")


def test_effective_sell_commission_without_discount_uses_all_sell_components():
    assert effective_sell_commission_rate(
        _schedule(), apply_standard_discount=False
    ) == Decimal("0.00116")


def test_effective_sell_commission_rejects_non_finite_components():
    with pytest.raises(ValueError, match="finite and non-negative"):
        effective_sell_commission_rate(
            _schedule(tax_seller=Decimal("NaN")),
            apply_standard_discount=False,
        )


def test_market_sell_quote_walks_depth_and_reports_vwap_cost():
    quote = quote_market_sell(
        quantity=Decimal("3"),
        bids=(
            OrderBookLevel(Decimal("1.00"), Decimal("1")),
            OrderBookLevel(Decimal("0.99"), Decimal("5")),
        ),
        commission_rate=Decimal("0.001"),
        commission_discount_applied=False,
    )

    assert quote.gross_quote == Decimal("2.98")
    assert quote.vwap_price == Decimal("0.9933333333333333333333333333")
    assert quote.expected_commission == Decimal("0.00298")
    assert quote.net_quote == Decimal("2.97702")
    assert quote.depth_cost_bps == Decimal("66.66666666666666666666666700")
    assert quote.levels_consumed == 2


def test_depth_prefix_cache_uses_all_prices_and_quantities_as_identity():
    for second_price, second_quantity, expected in [("0.9", "2", "2.8"), ("0.8", "3", "2.6"), ("0.9", "2", "2.8")]:
        quote = quote_market_sell(
            quantity=Decimal("3"),
            bids=(OrderBookLevel(Decimal("1"), Decimal("1")),
                  OrderBookLevel(Decimal(second_price), Decimal(second_quantity))),
            commission_rate=Decimal("0"), commission_discount_applied=False,
        )
        assert quote.net_quote == Decimal(expected)


@pytest.mark.parametrize(
    "bids, message",
    [
        ((), "no bids"),
        ((OrderBookLevel(Decimal("1"), Decimal("1")),), "Insufficient bid depth"),
        (
            (
                OrderBookLevel(Decimal("1"), Decimal("2")),
                OrderBookLevel(Decimal("1.01"), Decimal("2")),
            ),
            "descending price",
        ),
    ],
)
def test_market_sell_quote_rejects_unexecutable_books(bids, message):
    with pytest.raises(ValueError, match=message):
        quote_market_sell(
            quantity=Decimal("3"),
            bids=bids,
            commission_rate=Decimal("0.001"),
            commission_discount_applied=False,
        )


def test_context_quote_uses_undiscounted_rate_when_discount_is_disabled():
    context = MarketSellContext(
        symbol_meta=SymbolMeta(
            "SUSDC",
            "S",
            "USDC",
            Decimal("0.1"),
            8,
        ),
        commission_schedule=_schedule(discount_enabled=False),
        bids=(OrderBookLevel(Decimal("1"), Decimal("10")),),
        discount_balance_quote_value=None,
        paired_available=Decimal("10"),
        inventory_buffer_rate=Decimal("0.001"),
        captured_at_monotonic=1.0,
    )

    quote = quote_market_sell_from_context(
        context=context,
        paired_amount=2.0,
        discount_balance_safety_factor=Decimal("1.2"),
    )

    assert quote.commission_rate == Decimal("0.00116")
    assert quote.commission_discount_applied is False


def test_market_quantity_applies_market_and_lot_limits():
    meta = SymbolMeta(
        "SUSDC",
        "S",
        "USDC",
        Decimal("0.1"),
        8,
        min_qty=Decimal("0.2"),
        max_qty=Decimal("20"),
        market_min_qty=Decimal("1"),
        market_max_qty=Decimal("10"),
        market_step_size=Decimal("0.5"),
    )

    assert normalize_market_sell_quantity(Decimal("3.27"), meta) == Decimal("3.0")
    with pytest.raises(ValueError, match="below Binance minimum"):
        normalize_market_sell_quantity(Decimal("0.9"), meta)
    with pytest.raises(ValueError, match="above Binance maximum"):
        normalize_market_sell_quantity(Decimal("10.5"), meta)


def test_context_quote_rejects_market_notional_by_reference_price():
    context = MarketSellContext(
        symbol_meta=SymbolMeta(
            "SUSDC",
            "S",
            "USDC",
            Decimal("0.1"),
            8,
            min_notional=Decimal("5"),
        ),
        commission_schedule=_schedule(discount_enabled=False),
        bids=(OrderBookLevel(Decimal("1"), Decimal("100")),),
        discount_balance_quote_value=None,
        paired_available=Decimal("100"),
        inventory_buffer_rate=Decimal("0.001"),
        captured_at_monotonic=1.0,
        notional_reference_price=Decimal("0.4"),
    )

    with pytest.raises(ValueError, match="reference_notional"):
        quote_market_sell_from_context(
            context=context,
            paired_amount=10.0,
            discount_balance_safety_factor=Decimal("1.2"),
        )


def _zero_schedule(**overrides):
    values = {
        "standard_taker": Decimal("0"),
        "standard_seller": Decimal("0"),
        "special_taker": Decimal("0"),
        "special_seller": Decimal("0"),
        "tax_taker": Decimal("0"),
        "tax_seller": Decimal("0"),
        "discount_enabled": False,
        "discount_asset": "BNB",
        "discount_multiplier": Decimal("0.75"),
    }
    values.update(overrides)
    return CommissionSchedule(**values)


def _routed_context(*, sell_price="2", sell_schedule=None, discount_balance=None):
    route = SellRoutePlan(
        legs=(
            SellRouteLeg("SUSDT", "S", "input", 1.0),
            SellRouteLeg("USDCUSDT", "USDT", "previous_received", 1.0),
        ),
        name="via_usdt",
    )
    sell = MarketSellContext(
        symbol_meta=SymbolMeta("SUSDT", "S", "USDT", Decimal("0.0001"), 8),
        commission_schedule=sell_schedule or _zero_schedule(),
        bids=(OrderBookLevel(Decimal(sell_price), Decimal("100")),),
        discount_balance_quote_value=discount_balance,
        paired_available=Decimal("100"),
        inventory_buffer_rate=Decimal("0"),
        captured_at_monotonic=1.0,
    )
    buy = MarketBuyContext(
        symbol_meta=SymbolMeta("USDCUSDT", "USDC", "USDT", Decimal("1"), 8),
        commission_schedule=_zero_schedule(),
        asks=(OrderBookLevel(Decimal("1"), Decimal("1000")),),
        captured_at_monotonic=1.0,
    )
    return MarketExitContext(route, sell, buy, discount_balance)


def _direct_exit_context(*, price="1"):
    route = SellRoutePlan(
        legs=(SellRouteLeg("SUSDC", "S", "input", 1.0),),
        name="direct",
    )
    sell = MarketSellContext(
        symbol_meta=SymbolMeta("SUSDC", "S", "USDC", Decimal("0.0001"), 8),
        commission_schedule=_zero_schedule(),
        bids=(OrderBookLevel(Decimal(price), Decimal("100")),),
        discount_balance_quote_value=None,
        paired_available=Decimal("100"),
        inventory_buffer_rate=Decimal("0"),
        captured_at_monotonic=1.0,
    )
    return MarketExitContext(route, sell, None, None)


def test_effective_buy_commission_uses_buyer_component():
    schedule = _zero_schedule(
        standard_taker=Decimal("0.001"),
        standard_buyer=Decimal("0.0002"),
    )

    assert effective_buy_commission_rate(
        schedule,
        apply_standard_discount=False,
    ) == Decimal("0.0012")


def test_routed_quote_reduces_second_leg_funding_by_usdt_fee():
    quote = quote_market_exit(
        context=_routed_context(
            sell_schedule=_zero_schedule(standard_taker=Decimal("0.001"))
        ),
        paired_amount=10,
        discount_balance_safety_factor=Decimal("1.2"),
    )

    assert quote.gross_quote == Decimal("20.00000000")
    assert quote.second_leg_quote_amount == Decimal("19.98000000")
    assert quote.net_quote == Decimal("19.98000000")
    assert quote.expected_commission == Decimal("0.02000000")
    assert quote.second_leg_gross_base == Decimal("19")
    assert quote.intermediate_residual == Decimal("0.98000000")


def test_routed_quote_models_bnb_fee_without_reducing_second_leg_funding():
    quote = quote_market_exit(
        context=_routed_context(
            sell_schedule=_zero_schedule(
                standard_taker=Decimal("0.001"),
                discount_enabled=True,
            ),
            discount_balance=Decimal("1"),
        ),
        paired_amount=10,
        discount_balance_safety_factor=Decimal("1.2"),
    )

    assert quote.commission_discount_applied is True
    assert quote.second_leg_quote_amount == Decimal("20.00000000")
    assert quote.net_quote == Decimal("19.985000000")
    assert quote.expected_commission == Decimal("0.015000000")


@pytest.mark.parametrize(
    "routed_price, expected_route",
    [("1.004", "direct"), ("1.005", "via_usdt"), ("1.006", "via_usdt")],
)
def test_route_choice_requires_configured_absolute_increment(routed_price, expected_route):
    chosen, quotes = choose_market_exit_quote(
        contexts=(
            _direct_exit_context(price="1"),
            _routed_context(sell_price=routed_price),
        ),
        paired_amount=10,
        route_min_increment_usd=Decimal("0.05"),
        deposit_price_usd=Decimal("1"),
        discount_balance_safety_factor=Decimal("1.2"),
    )

    assert set(quotes) == {"direct", "via_usdt"}
    assert chosen.route.name == expected_route


def test_route_choice_keeps_direct_when_bridge_depth_is_insufficient():
    routed = _routed_context(sell_price="1.1")
    routed = MarketExitContext(
        routed.route,
        routed.sell,
        MarketBuyContext(
            symbol_meta=routed.buy.symbol_meta,
            commission_schedule=routed.buy.commission_schedule,
            asks=(OrderBookLevel(Decimal("1"), Decimal("1")),),
            captured_at_monotonic=1.0,
        ),
        None,
    )

    chosen, quotes = choose_market_exit_quote(
        contexts=(_direct_exit_context(price="1"), routed),
        paired_amount=10,
        route_min_increment_usd=Decimal("0.05"),
        deposit_price_usd=Decimal("1"),
        discount_balance_safety_factor=Decimal("1.2"),
    )

    assert chosen.route.name == "direct"
    assert set(quotes) == {"direct"}
