import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.trade_plan_orchestrator import TradePlanningInput, TradePlanOrchestrator


def _to_base_units(amount: float, decimals: int) -> int:
    return int(amount * 10**decimals)


def _from_base_units(amount_with_decimals: int, decimals: int) -> float:
    return amount_with_decimals / 10**decimals


def _input(**overrides) -> TradePlanningInput:
    base = dict(
        wallet_deposit_with_decimals=10 * 10**18,
        last_twap=0.0,
        discrepancy_global_threshold=0.4,
        min_expected_pnl=0.1,
        test_deposit_token_amount=0.01,
        gas_total_cost_usd=0.0,
    )
    base.update(overrides)
    return TradePlanningInput(**base)


def test_build_plan_rejects_when_discrepancy_below_threshold_without_simulation():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = SimpleNamespace(taker_fee=0.001, get_price=lambda specific_symbol=None: 0.99)
    simulate_trade = MagicMock()
    resolve_price = MagicMock(return_value=1.0)

    service = TradePlanOrchestrator(
        rpc=rpc,
        exchange=exchange,
        simulate_trade_fn=simulate_trade,
        resolve_deposit_token_price_usd_fn=resolve_price,
        to_base_units_fn=_to_base_units,
        from_base_units_fn=_from_base_units,
    )

    decision = service.build_plan(_input())

    assert decision.accepted is False
    assert decision.skip_reason == "below_discrepancy_threshold"
    simulate_trade.assert_not_called()
    resolve_price.assert_not_called()


def test_build_plan_keeps_taker_fee_in_market_snapshot():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = SimpleNamespace(taker_fee=0.001, get_price=lambda specific_symbol=None: 1.01)
    simulate_trade = MagicMock()
    resolve_price = MagicMock(return_value=1.0)

    service = TradePlanOrchestrator(
        rpc=rpc,
        exchange=exchange,
        simulate_trade_fn=simulate_trade,
        resolve_deposit_token_price_usd_fn=resolve_price,
        to_base_units_fn=_to_base_units,
        from_base_units_fn=_from_base_units,
    )

    decision = service.build_plan(_input(discrepancy_global_threshold=1.0))

    assert decision.accepted is False
    assert decision.market.binance_price == pytest.approx(1.01)
    assert decision.market.binance_net_sell_price == pytest.approx(1.00899)
    simulate_trade.assert_not_called()
    resolve_price.assert_not_called()


def test_build_plan_returns_simulation_failed_when_simulation_raises():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = SimpleNamespace(taker_fee=0.001, get_price=lambda specific_symbol=None: 1.01)
    simulate_trade = MagicMock(side_effect=RuntimeError("slots unavailable"))
    resolve_price = MagicMock(return_value=1.0)

    service = TradePlanOrchestrator(
        rpc=rpc,
        exchange=exchange,
        simulate_trade_fn=simulate_trade,
        resolve_deposit_token_price_usd_fn=resolve_price,
        to_base_units_fn=_to_base_units,
        from_base_units_fn=_from_base_units,
    )

    decision = service.build_plan(_input())

    assert decision.accepted is False
    assert decision.skip_reason == "simulation_failed"
    resolve_price.assert_not_called()


def test_build_plan_rejects_when_scaled_pnl_below_min_expected():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = SimpleNamespace(taker_fee=0.001, get_price=lambda specific_symbol=None: 1.01)
    simulate_trade = MagicMock(return_value=(1.0, 0.0099, 0.00001))
    resolve_price = MagicMock(return_value=1.0)

    service = TradePlanOrchestrator(
        rpc=rpc,
        exchange=exchange,
        simulate_trade_fn=simulate_trade,
        resolve_deposit_token_price_usd_fn=resolve_price,
        to_base_units_fn=_to_base_units,
        from_base_units_fn=_from_base_units,
    )

    decision = service.build_plan(_input(min_expected_pnl=0.1))

    assert decision.accepted is False
    assert decision.skip_reason == "below_min_expected_pnl"
    assert decision.simulation is not None
    resolve_price.assert_called_once()


def test_build_plan_accepts_and_scales_to_full_wallet_target():
    rpc = SimpleNamespace(deposit_token_decimals=18, get_price=lambda: 1.0)
    exchange = SimpleNamespace(taker_fee=0.001, get_price=lambda specific_symbol=None: 1.01)
    simulate_trade = MagicMock(return_value=(1.0, 0.009, 0.001))
    resolve_price = MagicMock(return_value=2.0)

    service = TradePlanOrchestrator(
        rpc=rpc,
        exchange=exchange,
        simulate_trade_fn=simulate_trade,
        resolve_deposit_token_price_usd_fn=resolve_price,
        to_base_units_fn=_to_base_units,
        from_base_units_fn=_from_base_units,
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
    assert decision.simulation.wallet_target_amount == 20.0
    simulate_trade.assert_called_once_with(int(0.01 * 10**18))
