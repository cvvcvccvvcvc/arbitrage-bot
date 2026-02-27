"""Unit tests for pure planning/math helpers."""

import os
import sys

import pytest

# Keep standalone execution behavior consistent with legacy tests.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.planners.sell_execution import plan_orders
from domain.planners.trade import (
    compute_net_sell_price,
    compute_signed_discrepancy,
)
from domain.planners.volatility_conditions import evaluate_volatility_conditions


class TestDiscrepancyMath:
    def test_profitable_trade(self):
        net_price = compute_net_sell_price(binance_price=102.0, taker_fee=0.001)
        discrepancy = compute_signed_discrepancy(base_price=100.0, compare_price=net_price)
        assert discrepancy > 0
        assert discrepancy == pytest.approx(1.898)

    def test_not_profitable_trade(self):
        net_price = compute_net_sell_price(binance_price=99.0, taker_fee=0.001)
        discrepancy = compute_signed_discrepancy(base_price=100.0, compare_price=net_price)
        assert discrepancy < 0

    def test_break_even_is_non_positive(self):
        net_price = compute_net_sell_price(binance_price=100.0, taker_fee=0.001)
        discrepancy = compute_signed_discrepancy(base_price=100.0, compare_price=net_price)
        assert discrepancy == pytest.approx(-0.1)

    def test_higher_fee_reduces_discrepancy(self):
        low_fee = compute_signed_discrepancy(
            base_price=100.0,
            compare_price=compute_net_sell_price(binance_price=102.0, taker_fee=0.001),
        )
        high_fee = compute_signed_discrepancy(
            base_price=100.0,
            compare_price=compute_net_sell_price(binance_price=102.0, taker_fee=0.01),
        )
        assert high_fee < low_fee

    def test_zero_base_price_returns_zero(self):
        discrepancy = compute_signed_discrepancy(base_price=0.0, compare_price=102.0)
        assert discrepancy == 0.0


class TestVolatilityConditions:
    def test_no_data(self):
        decision = evaluate_volatility_conditions(
            volatility=0.0,
            vol_threshold=0.5,
            current_price=100.0,
            twap=100.0,
            twap_drawdown_limit=-0.1,
        )
        assert decision.should_skip is True
        assert decision.reason == "no_data"

    def test_high_volatility(self):
        decision = evaluate_volatility_conditions(
            volatility=0.6,
            vol_threshold=0.5,
            current_price=100.0,
            twap=100.0,
            twap_drawdown_limit=-0.1,
        )
        assert decision.should_skip is True
        assert decision.reason == "high_vol"

    def test_downtrend(self):
        decision = evaluate_volatility_conditions(
            volatility=0.3,
            vol_threshold=0.5,
            current_price=90.0,
            twap=100.0,
            twap_drawdown_limit=-0.05,
        )
        assert decision.should_skip is True
        assert decision.reason == "downtrend"

    def test_favorable_conditions(self):
        decision = evaluate_volatility_conditions(
            volatility=0.3,
            vol_threshold=0.5,
            current_price=100.0,
            twap=99.0,
            twap_drawdown_limit=-0.1,
        )
        assert decision.should_skip is False
        assert decision.reason == "ok"


class TestSellExecutionPlanner:
    def test_single_order_sufficient_balance(self):
        plan = plan_orders(
            paired_needed=10.0,
            paired_available=15.0,
            taker_fee=0.001,
            min_notional=5.0,
            price=100.0,
        )
        assert plan.order_type == "single"
        assert plan.quantities == (10.0,)
        assert plan.needs_rebalance_first is False

    def test_split_order_when_both_legs_above_min_notional(self):
        plan = plan_orders(
            paired_needed=10.0,
            paired_available=6.0,
            taker_fee=0.001,
            min_notional=5.0,
            price=100.0,
        )
        assert plan.order_type == "split"
        assert plan.needs_rebalance_first is False

    def test_wait_then_single_when_second_leg_below_min_notional(self):
        plan = plan_orders(
            paired_needed=0.1,
            paired_available=0.06,
            taker_fee=0.001,
            min_notional=5.0,
            price=100.0,
        )
        assert plan.order_type == "wait_then_single"
        assert plan.needs_rebalance_first is True
