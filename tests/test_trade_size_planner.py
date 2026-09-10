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
from domain.planners.trade_size import (
    select_optimal_trade_size,
    select_optimal_trade_size_for_routes,
)


def _context(
    *,
    bids,
    paired_available="1000",
    min_notional="0",
    inventory_buffer="0.001",
    schedule=None,
    discount_balance=None,
):
    return MarketSellContext(
        symbol_meta=SymbolMeta(
            "SUSDC",
            "S",
            "USDC",
            Decimal("0.0001"),
            8,
            min_qty=Decimal("0.0001"),
            min_notional=Decimal(min_notional),
        ),
        commission_schedule=schedule or CommissionSchedule(
            standard_taker=Decimal("0"),
            standard_seller=Decimal("0"),
            special_taker=Decimal("0"),
            special_seller=Decimal("0"),
            tax_taker=Decimal("0"),
            tax_seller=Decimal("0"),
            discount_enabled=False,
            discount_asset="BNB",
            discount_multiplier=Decimal("0.75"),
        ),
        bids=tuple(
            OrderBookLevel(Decimal(price), Decimal(quantity))
            for price, quantity in bids
        ),
        discount_balance_quote_value=discount_balance,
        paired_available=Decimal(paired_available),
        inventory_buffer_rate=Decimal(inventory_buffer),
        captured_at_monotonic=1.0,
    )


def _select(context, **overrides):
    values = dict(
        wallet_amount_with_decimals=100 * 10**6,
        deposit_token_decimals=6,
        vault_deposit_amount=0.0,
        vault_paired_amount=100.0,
        valuation_price=1.0,
        deposit_price_usd=1.0,
        gas_usd=0.0,
        latency_risk_bps=0.0,
        context=context,
        discount_balance_safety_factor=Decimal("1.2"),
    )
    values.update(overrides)
    return select_optimal_trade_size(**values)


def test_selects_profitable_first_level_when_larger_size_crosses_bad_depth():
    plan = _select(_context(bids=[("1.20", "1"), ("0.50", "100")]))

    assert plan.action == "execute"
    assert plan.modeled_paired_returned == pytest.approx(1.0001, abs=2e-5)
    assert plan.amount_token == pytest.approx(100 * 1.0001 / 98.9999, rel=1e-5)
    assert plan.modeled_pnl_after_costs_usd == pytest.approx(0.1999, abs=2e-4)


def test_zero_fee_discount_schedule_does_not_divide_by_zero():
    from dataclasses import replace
    context = _context(bids=[("1.1", "100")], discount_balance=Decimal("10"))
    context = replace(context, commission_schedule=replace(
        context.commission_schedule, discount_enabled=True,
    ))
    assert _select(context).action == "execute"


def test_ready_spot_inventory_caps_selected_size_before_chain_action():
    plan = _select(
        _context(
            bids=[("1.10", "100")],
            paired_available="1.001",
            inventory_buffer="0.001",
        )
    )

    assert plan.action == "execute"
    assert plan.limiting_factor == "reserve"
    assert plan.modeled_paired_returned <= 1.0 + 1e-5


def test_returns_no_executable_size_when_binance_min_notional_cannot_be_met():
    plan = _select(
        _context(
            bids=[("1", "100")],
            min_notional="5",
        ),
        wallet_amount_with_decimals=1 * 10**6,
    )

    assert plan.action == "skip"
    assert plan.reason == "no_executable_size"


def test_reports_ready_reserve_when_it_cannot_reach_binance_min_notional():
    plan = _select(
        _context(
            bids=[("1", "100")],
            paired_available="1",
            min_notional="5",
            inventory_buffer="0",
        )
    )

    assert plan.action == "skip"
    assert plan.reason == "insufficient_ready_reserve"
    assert plan.limiting_factor == "reserve"


def test_considers_bnb_discount_capacity_as_a_size_boundary():
    schedule = CommissionSchedule(
        standard_taker=Decimal("0.20"),
        standard_seller=Decimal("0"),
        special_taker=Decimal("0"),
        special_seller=Decimal("0"),
        tax_taker=Decimal("0"),
        tax_seller=Decimal("0"),
        discount_enabled=True,
        discount_asset="BNB",
        discount_multiplier=Decimal("0.10"),
    )
    plan = _select(
        _context(
            bids=[("1.20", "100")],
            schedule=schedule,
            discount_balance=Decimal("0.20"),
        ),
        wallet_amount_with_decimals=100 * 10**6,
        discount_balance_safety_factor=Decimal("1"),
    )

    assert plan.action == "execute"
    assert plan.limiting_factor == "fee_discount"
    assert plan.modeled_paired_returned == pytest.approx(8.3333, abs=2e-4)
    assert plan.modeled_pnl_after_costs_usd > 1.4


def _exit_contexts(*, direct_bids, routed_bids, bridge_asks):
    direct_sell = _context(bids=direct_bids)
    routed_sell = MarketSellContext(
        symbol_meta=SymbolMeta("SUSDT", "S", "USDT", Decimal("0.0001"), 8),
        commission_schedule=direct_sell.commission_schedule,
        bids=tuple(
            OrderBookLevel(Decimal(price), Decimal(quantity))
            for price, quantity in routed_bids
        ),
        discount_balance_quote_value=None,
        paired_available=direct_sell.paired_available,
        inventory_buffer_rate=Decimal("0"),
        captured_at_monotonic=1.0,
    )
    bridge = MarketBuyContext(
        symbol_meta=SymbolMeta("USDCUSDT", "USDC", "USDT", Decimal("1"), 8),
        commission_schedule=direct_sell.commission_schedule,
        asks=tuple(
            OrderBookLevel(Decimal(price), Decimal(quantity))
            for price, quantity in bridge_asks
        ),
        captured_at_monotonic=1.0,
    )
    direct_route = SellRoutePlan(
        (SellRouteLeg("SUSDC", "S", "input", 1.0),),
        name="direct",
    )
    routed_route = SellRoutePlan(
        (
            SellRouteLeg("SUSDT", "S", "input", 1.0),
            SellRouteLeg("USDCUSDT", "USDT", "previous_received", 1.0),
        ),
        name="via_usdt",
    )
    return (
        MarketExitContext(direct_route, direct_sell, None, None),
        MarketExitContext(routed_route, routed_sell, bridge, None),
    )


def _select_routes(contexts, **overrides):
    values = dict(
        wallet_amount_with_decimals=100 * 10**6,
        deposit_token_decimals=6,
        vault_deposit_amount=0.0,
        vault_paired_amount=100.0,
        valuation_price=1.0,
        deposit_price_usd=1.0,
        gas_usd=0.0,
        latency_risk_bps=0.0,
        contexts=contexts,
        route_min_increment_usd=0.05,
        discount_balance_safety_factor=Decimal("1.2"),
    )
    values.update(overrides)
    return select_optimal_trade_size_for_routes(**values)


def test_joint_size_selection_is_not_capped_by_thin_direct_book():
    plan = _select_routes(
        _exit_contexts(
            direct_bids=[("1.20", "1"), ("0.50", "100")],
            routed_bids=[("1.05", "100")],
            bridge_asks=[("1", "1000")],
        )
    )

    assert plan.action == "execute"
    assert plan.sell_route.name == "via_usdt"
    assert plan.modeled_paired_returned > 30
    assert plan.routed_modeled_pnl_after_costs_usd > plan.direct_modeled_pnl_after_costs_usd


def test_routed_size_selection_stops_at_bridge_depth_knee():
    plan = _select_routes(
        _exit_contexts(
            direct_bids=[("0.5", "100")],
            routed_bids=[("1.2", "100")],
            bridge_asks=[("1", "1"), ("2", "100")],
        )
    )

    assert plan.action == "execute"
    assert plan.sell_route.name == "via_usdt"
    assert plan.limiting_factor == "conversion_depth"
    assert plan.modeled_paired_returned == pytest.approx(1 / 1.2, abs=2e-4)
