from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.trade_plan_orchestrator import TradePlanningInput, TradePlanOrchestrator
from domain.models.exchange import MarketSellQuote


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
