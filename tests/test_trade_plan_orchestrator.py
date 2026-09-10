from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.trade_plan_orchestrator import TradePlanningInput, TradePlanOrchestrator
from domain.models.exchange import (
    CommissionSchedule,
    MarketBuyContext,
    MarketExitContext,
    MarketSellContext,
    MarketSellQuote,
    OrderBookLevel,
    SellRouteLeg,
    SellRoutePlan,
    SymbolMeta,
)
from domain.planners.market_sell_quote import choose_market_exit_quote


def _to_base_units(amount: float, decimals: int) -> int:
    return int(amount * 10**decimals)


def _from_base_units(amount_with_decimals: int, decimals: int) -> float:
    return amount_with_decimals / 10**decimals


def _input(**overrides) -> TradePlanningInput:
    base = dict(
        wallet_deposit_with_decimals=10 * 10**18,
        configured_amount="full",
        last_twap=0.0,
        discrepancy_global_threshold=0.4,
        min_expected_pnl=0.1,
        gas_total_cost_usd=0.0,
    )
    base.update(overrides)
    return TradePlanningInput(**base)


def _quote(quantity: float, *, best_bid: float = 1.01, fee_rate: float = 0.001):
    executable = Decimal(str(quantity))
    price = Decimal(str(best_bid))
    rate = Decimal(str(fee_rate))
    gross = executable * price
    fee = gross * rate
    return MarketSellQuote(
        executable_quantity=executable,
        best_bid_price=price,
        vwap_price=price,
        gross_quote=gross,
        commission_rate=rate,
        expected_commission=fee,
        net_quote=gross - fee,
        depth_cost_bps=Decimal("0"),
        levels_consumed=1,
        commission_discount_applied=False,
    )


def _exchange(*, best_bid: float, quote: MarketSellQuote | None = None):
    return SimpleNamespace(
        additional_pair=False,
        taker_fee=0.001,
        get_best_bid_price=MagicMock(return_value=best_bid),
        get_market_sell_quote=MagicMock(return_value=quote),
        get_recent_1s_price_points=MagicMock(),
    )


def _service(*, rpc, exchange, simulate_trade, resolve_price):
    return TradePlanOrchestrator(
        rpc=rpc,
        exchange=exchange,
        simulate_trade_fn=simulate_trade,
        resolve_deposit_token_price_usd_fn=resolve_price,
        from_base_units_fn=_from_base_units,
    )


def _optimal_context(*, paired_available="1000") -> MarketSellContext:
    return MarketSellContext(
        symbol_meta=SymbolMeta(
            "SUSDC",
            "S",
            "USDC",
            Decimal("0.0001"),
            8,
            min_qty=Decimal("0.0001"),
        ),
        commission_schedule=CommissionSchedule(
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
        bids=(OrderBookLevel(Decimal("1.02"), Decimal("1000")),),
        discount_balance_quote_value=None,
        paired_available=Decimal(paired_available),
        inventory_buffer_rate=Decimal("0.001"),
        captured_at_monotonic=1.0,
    )


def _optimal_exchange(initial_context, final_context=None):
    final_context = final_context or initial_context
    exchange = _exchange(best_bid=1.02)
    exchange.symbol = "SUSDC"
    exchange.DISCOUNT_BALANCE_SAFETY_FACTOR = Decimal("1.2")
    route = SellRoutePlan(
        legs=(SellRouteLeg("SUSDC", "S", "input", 1.0),),
        name="direct",
    )
    initial_exit = (MarketExitContext(route, initial_context, None, None),)
    final_exit = (MarketExitContext(route, final_context, None, None),)
    exchange.get_best_market_exit_price = MagicMock(return_value=1.02)
    exchange.get_market_exit_contexts = MagicMock(return_value=initial_exit)
    exchange.refresh_market_exit_contexts = MagicMock(return_value=final_exit)

    def quote_contexts(
        contexts,
        quantity,
        *,
        deposit_price_usd,
        route_min_increment_usd,
    ):
        del contexts, deposit_price_usd, route_min_increment_usd
        sell_quote = _quote(quantity, best_bid=1.02, fee_rate=0.0)
        from domain.models.exchange import MarketExitQuote
        exit_quote = MarketExitQuote(
            route=route,
            executable_quantity=sell_quote.executable_quantity,
            best_bid_price=sell_quote.best_bid_price,
            vwap_price=sell_quote.vwap_price,
            gross_quote=sell_quote.gross_quote,
            net_quote=sell_quote.net_quote,
            expected_commission=sell_quote.expected_commission,
            commission_rate=sell_quote.commission_rate,
            depth_cost_bps=sell_quote.depth_cost_bps,
            commission_discount_applied=False,
            first_leg=sell_quote,
        )
        return exit_quote, {"direct": exit_quote}

    exchange.quote_market_exit_contexts = MagicMock(side_effect=quote_contexts)
    return exchange


def test_build_plan_rejects_when_discrepancy_below_threshold_without_simulation():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = _exchange(best_bid=0.99)
    simulate_trade = MagicMock()
    resolve_price = MagicMock(return_value=1.0)

    service = _service(
        rpc=rpc, exchange=exchange, simulate_trade=simulate_trade, resolve_price=resolve_price
    )

    decision = service.build_plan(_input())

    assert decision.accepted is False
    assert decision.skip_reason == "below_discrepancy_threshold"
    simulate_trade.assert_not_called()
    resolve_price.assert_not_called()


def test_optimal_mode_selects_locally_then_runs_one_exact_simulation():
    rpc = SimpleNamespace(
        deposit_token_decimals=18,
        get_price=MagicMock(
            side_effect=AssertionError("pinned pool price must be reused")
        ),
    )
    exchange = _optimal_exchange(_optimal_context())

    def _simulate(amount_units):
        amount = amount_units / 10**18
        paired = 100 * amount / (200 + amount)
        return 1.0, amount - paired, paired

    simulate_trade = MagicMock(side_effect=_simulate)
    service = _service(
        rpc=rpc,
        exchange=exchange,
        simulate_trade=simulate_trade,
        resolve_price=MagicMock(return_value=1.0),
    )

    decision = service.build_plan(
        _input(
            configured_amount="optimal",
            wallet_deposit_with_decimals=100 * 10**18,
            vault_deposit_amount=100.0,
            vault_paired_amount=100.0,
            vault_valuation_price=1.0,
            vault_snapshot_block=123,
            vault_pool_spot_price=1.0,
            min_expected_pnl=0.0,
        )
    )

    assert decision.accepted is True
    assert decision.simulation is not None
    assert decision.simulation.size_limiting_factor == "wallet"
    assert simulate_trade.call_count == 1
    assert simulate_trade.call_args.args[0] == decision.simulation.target_amount_with_decimals
    exchange.get_market_exit_contexts.assert_called_once_with()
    exchange.refresh_market_exit_contexts.assert_called_once_with(
        exchange.get_market_exit_contexts.return_value
    )
    rpc.get_price.assert_not_called()


def test_optimal_mode_rejects_reserve_change_after_exact_simulation():
    initial = _optimal_context(paired_available="1000")
    final = replace(initial, paired_available=Decimal("0"))
    exchange = _optimal_exchange(initial, final)
    simulate_trade = MagicMock(return_value=(1.0, 90.0, 10.0))
    service = _service(
        rpc=SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0),
        exchange=exchange,
        simulate_trade=simulate_trade,
        resolve_price=MagicMock(return_value=1.0),
    )

    decision = service.build_plan(
        _input(
            configured_amount="optimal",
            wallet_deposit_with_decimals=100 * 10**18,
            vault_deposit_amount=100.0,
            vault_paired_amount=100.0,
            vault_valuation_price=1.0,
            vault_snapshot_block=123,
            vault_pool_spot_price=1.0,
        )
    )

    assert decision.accepted is False
    assert decision.skip_reason == "insufficient_ready_reserve"
    simulate_trade.assert_called_once()
    exchange.quote_market_exit_contexts.assert_not_called()


def test_optimal_mode_keeps_jointly_selected_usdt_route_in_accepted_plan():
    direct_context = _optimal_context()
    routed_context = replace(
        direct_context,
        symbol_meta=SymbolMeta("SUSDT", "S", "USDT", Decimal("0.0001"), 8),
        bids=(OrderBookLevel(Decimal("1.03"), Decimal("1000")),),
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
    bridge = MarketBuyContext(
        symbol_meta=SymbolMeta("USDCUSDT", "USDC", "USDT", Decimal("1"), 8),
        commission_schedule=direct_context.commission_schedule,
        asks=(OrderBookLevel(Decimal("1"), Decimal("10000")),),
        captured_at_monotonic=1.0,
    )
    contexts = (
        MarketExitContext(direct_route, direct_context, None, None),
        MarketExitContext(routed_route, routed_context, bridge, None),
    )
    exchange = _exchange(best_bid=1.03)
    exchange.symbol = "SUSDC"
    exchange.DISCOUNT_BALANCE_SAFETY_FACTOR = Decimal("1.2")
    exchange.get_best_market_exit_price = MagicMock(return_value=1.03)
    exchange.get_market_exit_contexts = MagicMock(return_value=contexts)
    exchange.refresh_market_exit_contexts = MagicMock(return_value=contexts)
    exchange.quote_market_exit_contexts = MagicMock(
        side_effect=lambda current, quantity, *, deposit_price_usd, route_min_increment_usd: choose_market_exit_quote(
            contexts=current,
            paired_amount=quantity,
            route_min_increment_usd=Decimal(str(route_min_increment_usd)),
            deposit_price_usd=Decimal(str(deposit_price_usd)),
            discount_balance_safety_factor=Decimal("1.2"),
        )
    )

    decision = _service(
        rpc=SimpleNamespace(deposit_token_decimals=18),
        exchange=exchange,
        simulate_trade=lambda amount_units: (
            1.0,
            amount_units / 10**18
            - 100 * (amount_units / 10**18) / (200 + amount_units / 10**18),
            100 * (amount_units / 10**18) / (200 + amount_units / 10**18),
        ),
        resolve_price=lambda: 1.0,
    ).build_plan(
        _input(
            configured_amount="optimal",
            wallet_deposit_with_decimals=100 * 10**18,
            vault_deposit_amount=100.0,
            vault_paired_amount=100.0,
            vault_valuation_price=1.0,
            vault_snapshot_block=123,
            vault_pool_spot_price=1.0,
            min_expected_pnl=0.0,
        )
    )

    assert decision.accepted is True
    assert decision.simulation.sell_route.name == "via_usdt"
    assert decision.simulation.market_exit_quote.route.name == "via_usdt"
    assert decision.simulation.route_increment_usd > 0.05


def test_build_plan_uses_gross_best_bid_only_for_cheap_prefilter():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = _exchange(best_bid=1.01)
    simulate_trade = MagicMock()
    resolve_price = MagicMock(return_value=1.0)

    service = _service(
        rpc=rpc, exchange=exchange, simulate_trade=simulate_trade, resolve_price=resolve_price
    )

    decision = service.build_plan(_input(discrepancy_global_threshold=1.1))

    assert decision.accepted is False
    assert decision.market.binance_price == pytest.approx(1.01)
    assert decision.market.binance_net_sell_price == pytest.approx(1.01)
    assert decision.market.taker_fee == 0.0
    simulate_trade.assert_not_called()
    resolve_price.assert_not_called()


def test_build_plan_returns_simulation_failed_when_simulation_raises():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = _exchange(best_bid=1.01)
    simulate_trade = MagicMock(side_effect=RuntimeError("slots unavailable"))
    resolve_price = MagicMock(return_value=1.0)

    service = _service(
        rpc=rpc, exchange=exchange, simulate_trade=simulate_trade, resolve_price=resolve_price
    )

    decision = service.build_plan(_input())

    assert decision.accepted is False
    assert decision.skip_reason == "simulation_failed"
    resolve_price.assert_not_called()


def test_build_plan_rejects_when_exact_depth_and_fee_pnl_is_below_min_expected():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = _exchange(best_bid=1.01, quote=_quote(0.05, best_bid=1.01))
    simulate_trade = MagicMock(return_value=(1.0, 9.9, 0.05))
    resolve_price = MagicMock(return_value=1.0)

    service = _service(
        rpc=rpc, exchange=exchange, simulate_trade=simulate_trade, resolve_price=resolve_price
    )

    decision = service.build_plan(_input(min_expected_pnl=0.1))

    assert decision.accepted is False
    assert decision.skip_reason == "below_min_expected_pnl"
    assert decision.simulation is not None
    resolve_price.assert_called_once()


def test_build_plan_accepts_exact_full_size_vault_and_market_quote():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = _exchange(best_bid=1.01, quote=_quote(2.0, best_bid=1.01))
    simulate_trade = MagicMock(return_value=(1.0, 18.0, 2.0))
    resolve_price = MagicMock(return_value=2.0)

    service = _service(
        rpc=rpc, exchange=exchange, simulate_trade=simulate_trade, resolve_price=resolve_price
    )

    decision = service.build_plan(
        _input(
            wallet_deposit_with_decimals=20 * 10**18,
            min_expected_pnl=0.0,
            gas_total_cost_usd=0.0,
        )
    )

    assert decision.accepted is True
    assert decision.skip_reason is None
    assert decision.simulation is not None
    assert decision.simulation.trade_amount == 20.0
    expected_amount = 20 * 10**18 - 1
    simulate_trade.assert_called_once_with(expected_amount)
    assert decision.simulation.target_amount_with_decimals == expected_amount
    assert decision.market.taker_fee == pytest.approx(0.001)
    exchange.get_market_sell_quote.assert_called_once_with(2.0)


def test_build_plan_subtracts_one_sigma_six_second_latency_risk():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = _exchange(best_bid=1.01, quote=_quote(2.0, best_bid=1.01))
    exchange.get_recent_1s_price_points.return_value = tuple(
        (float(second), 1.0 + (0.001 if second % 7 == 0 else 0.0))
        for second in range(200)
    )
    service = _service(
        rpc=rpc,
        exchange=exchange,
        simulate_trade=MagicMock(return_value=(1.0, 18.0, 2.0)),
        resolve_price=MagicMock(return_value=1.0),
    )

    decision = service.build_plan(
        _input(
            wallet_deposit_with_decimals=20 * 10**18,
            min_expected_pnl=-10.0,
            latency_horizon_seconds=6,
            latency_risk_lookback_seconds=900,
            latency_risk_sigma_multiplier=1.0,
        )
    )

    assert decision.simulation is not None
    assert decision.simulation.latency_risk_bps > 0
    assert decision.simulation.latency_risk_usd > 0
    assert decision.simulation.expected_pnl_after_costs_usd == pytest.approx(
        decision.simulation.expected_pnl_gross_usd
        - decision.simulation.latency_risk_usd
    )
    exchange.get_recent_1s_price_points.assert_called_once_with(900)


def test_build_plan_rejects_constant_market_when_latency_floor_consumes_profit():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = _exchange(best_bid=1.01, quote=_quote(2.0, best_bid=1.01))
    exchange.get_recent_1s_price_points.return_value = tuple(
        (float(second), 1.0) for second in range(200)
    )
    service = _service(
        rpc=rpc,
        exchange=exchange,
        simulate_trade=MagicMock(return_value=(1.0, 18.0, 2.0)),
        resolve_price=MagicMock(return_value=1.0),
    )

    decision = service.build_plan(
        _input(
            wallet_deposit_with_decimals=20 * 10**18,
            min_expected_pnl=0.0175,
            latency_horizon_seconds=6,
            latency_risk_lookback_seconds=900,
            latency_risk_sigma_multiplier=1.0,
            latency_risk_floor_bps=3.5,
        )
    )

    assert decision.accepted is False
    assert decision.skip_reason == "below_min_expected_pnl"
    assert decision.simulation is not None
    assert decision.simulation.latency_risk_bps == pytest.approx(3.5)
    assert decision.simulation.expected_pnl_after_costs_usd < 0.0175


def test_build_plan_fails_closed_when_exact_market_quote_is_unavailable():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = _exchange(best_bid=1.01)
    exchange.get_market_sell_quote.side_effect = RuntimeError("depth unavailable")
    service = _service(
        rpc=rpc,
        exchange=exchange,
        simulate_trade=MagicMock(return_value=(1.0, 9.0, 1.0)),
        resolve_price=MagicMock(return_value=1.0),
    )

    decision = service.build_plan(_input())

    assert decision.accepted is False
    assert decision.skip_reason == "market_quote_failed"


def test_routed_pair_retains_legacy_two_leg_price_path_without_latency_risk():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = SimpleNamespace(
        additional_pair="ETHUSDT",
        taker_fee=0.001,
        get_price=MagicMock(return_value=1.01),
    )
    service = _service(
        rpc=rpc,
        exchange=exchange,
        simulate_trade=MagicMock(return_value=(1.0, 9.0, 1.0)),
        resolve_price=MagicMock(return_value=1.0),
    )

    decision = service.build_plan(_input(min_expected_pnl=0.0))

    assert decision.accepted is True
    assert decision.simulation is not None
    assert decision.simulation.market_sell_quote is None
    assert decision.simulation.latency_risk_bps == 0.0
    assert decision.market.taker_fee == pytest.approx(0.001)
