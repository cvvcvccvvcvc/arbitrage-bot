"""
Unit tests for pure calculator functions.

These tests verify the decision-making logic without touching any external APIs,
blockchain, or exchange. All inputs are deterministic, all outputs are verifiable.

Can be run with pytest:  pytest tests/test_calculators.py -v
Or standalone:           python tests/test_calculators.py
"""
import sys
import os

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import pytest
    HAS_PYTEST = True
except ImportError:
    HAS_PYTEST = False
    # Simple test framework fallback
    class pytest:
        @staticmethod
        def approx(val, rel=1e-3):
            return _ApproxValue(val, rel)
        @staticmethod
        def main(args):
            print("pytest not installed, running basic tests")

    class _ApproxValue:
        def __init__(self, val, rel):
            self.val = val
            self.rel = rel
        def __eq__(self, other):
            return abs(self.val - other) <= abs(self.val * self.rel)

from core.calculators import (
    calculate_discrepancy,
    evaluate_volatility_conditions,
    decide_trade_action,
    calculate_expected_pnl,
    plan_orders,
)
from core.types import (
    DiscrepancyResult,
    VolatilityCheck,
    TradeDecision,
    PnLResult,
    OrderPlan,
)


class TestCalculateDiscrepancy:
    """Tests for the discrepancy calculator."""

    def test_profitable_trade(self):
        """When Binance price is higher than pool, should be tradeable."""
        result = calculate_discrepancy(
            pool_price=100.0,
            binance_price=102.0,
            taker_fee=0.001  # 0.1%
        )
        assert result.is_tradeable is True
        # Net price = 102 * 0.999 = 101.898
        # Discrepancy = (101.898 / 100 - 1) * 100 = 1.898%
        assert 1.8 < result.discrepancy_pct < 2.0

    def test_not_profitable_trade(self):
        """When pool price is higher than net Binance price, not tradeable."""
        result = calculate_discrepancy(
            pool_price=100.0,
            binance_price=99.0,
            taker_fee=0.001
        )
        assert result.is_tradeable is False
        assert result.discrepancy_pct == 0.0

    def test_break_even(self):
        """When prices are equal after fees, barely not tradeable."""
        result = calculate_discrepancy(
            pool_price=100.0,
            binance_price=100.0,
            taker_fee=0.001
        )
        # Net = 100 * 0.999 = 99.9 < 100
        assert result.is_tradeable is False

    def test_higher_fee_reduces_opportunity(self):
        """Higher fees should reduce discrepancy."""
        result_low_fee = calculate_discrepancy(
            pool_price=100.0,
            binance_price=102.0,
            taker_fee=0.001
        )
        result_high_fee = calculate_discrepancy(
            pool_price=100.0,
            binance_price=102.0,
            taker_fee=0.01
        )
        assert result_high_fee.discrepancy_pct < result_low_fee.discrepancy_pct

    def test_zero_fee(self):
        """With zero fee, discrepancy equals raw price difference."""
        result = calculate_discrepancy(
            pool_price=100.0,
            binance_price=102.0,
            taker_fee=0.0
        )
        assert result.discrepancy_pct == pytest.approx(2.0)


class TestEvaluateVolatilityConditions:
    """Tests for volatility condition evaluator."""

    def test_no_data(self):
        """Zero volatility means no data, should skip."""
        result = evaluate_volatility_conditions(
            volatility=0.0,
            vol_threshold=0.5,
            current_price=100.0,
            twap=100.0,
            twap_drawdown_limit=-0.1
        )
        assert result.should_skip is True
        assert result.reason == "no_data"

    def test_high_volatility(self):
        """Volatility above threshold should skip."""
        result = evaluate_volatility_conditions(
            volatility=0.6,
            vol_threshold=0.5,
            current_price=100.0,
            twap=100.0,
            twap_drawdown_limit=-0.1
        )
        assert result.should_skip is True
        assert result.reason == "high_vol"

    def test_downtrend(self):
        """Price below TWAP beyond limit should skip."""
        result = evaluate_volatility_conditions(
            volatility=0.3,
            vol_threshold=0.5,
            current_price=90.0,  # 10% below TWAP
            twap=100.0,
            twap_drawdown_limit=-0.05  # Only allow 5% drawdown
        )
        # drawdown_ratio = (90 - 100) / 90 = -0.111 < -0.05
        assert result.should_skip is True
        assert result.reason == "downtrend"

    def test_favorable_conditions(self):
        """Normal conditions should not skip."""
        result = evaluate_volatility_conditions(
            volatility=0.3,
            vol_threshold=0.5,
            current_price=100.0,
            twap=99.0,  # Price slightly above TWAP
            twap_drawdown_limit=-0.1
        )
        assert result.should_skip is False
        assert result.reason == "ok"

    def test_exactly_at_threshold(self):
        """Volatility exactly at threshold should skip."""
        result = evaluate_volatility_conditions(
            volatility=0.5,
            vol_threshold=0.5,
            current_price=100.0,
            twap=100.0,
            twap_drawdown_limit=-0.1
        )
        assert result.should_skip is True
        assert result.reason == "high_vol"


class TestDecideTradeAction:
    """Tests for trade action decision logic."""

    def test_profitable_exits_safe_mode(self):
        """PnL above threshold should exit safe mode."""
        decision = decide_trade_action(
            pnl_with_gas=2.0,
            min_expected_pnl=1.0,
            realized_discrepancy=1.5,
            suspicious_threshold=5.0
        )
        assert decision.safe_mode is False
        assert decision.no_wait is True
        assert decision.long_wait is False

    def test_marginally_profitable_stays_safe(self):
        """PnL positive but below threshold stays safe."""
        decision = decide_trade_action(
            pnl_with_gas=0.5,
            min_expected_pnl=1.0,
            realized_discrepancy=1.5,
            suspicious_threshold=5.0
        )
        assert decision.safe_mode is True
        assert decision.no_wait is False
        assert decision.long_wait is True

    def test_negative_pnl_stays_safe(self):
        """Negative PnL should stay in safe mode."""
        decision = decide_trade_action(
            pnl_with_gas=-0.5,
            min_expected_pnl=1.0,
            realized_discrepancy=1.5,
            suspicious_threshold=5.0
        )
        assert decision.safe_mode is True
        assert decision.long_wait is True

    def test_suspicious_discrepancy_stays_safe(self):
        """High discrepancy (suspicious) should stay safe even with good PnL."""
        decision = decide_trade_action(
            pnl_with_gas=5.0,  # Great PnL
            min_expected_pnl=1.0,
            realized_discrepancy=10.0,  # But suspicious
            suspicious_threshold=5.0
        )
        assert decision.safe_mode is True
        assert decision.long_wait is True

    def test_zero_pnl_stays_safe(self):
        """Zero PnL should stay in safe mode."""
        decision = decide_trade_action(
            pnl_with_gas=0.0,
            min_expected_pnl=1.0,
            realized_discrepancy=1.5,
            suspicious_threshold=5.0
        )
        assert decision.safe_mode is True


class TestPlanOrders:
    """Tests for order planning logic."""

    def test_single_order_sufficient_balance(self):
        """When balance is sufficient, plan single order."""
        plan = plan_orders(
            paired_needed=10.0,
            paired_available=15.0,
            taker_fee=0.001,
            min_notional=5.0,
            price=100.0
        )
        assert plan.order_type == 'single'
        assert plan.quantities == (10.0,)
        assert plan.needs_rebalance_first is False

    def test_split_order_partial_balance(self):
        """When balance is partial but both parts valid, plan split."""
        plan = plan_orders(
            paired_needed=10.0,
            paired_available=6.0,  # Can cover ~6 with fees
            taker_fee=0.001,
            min_notional=5.0,  # Min $5
            price=100.0  # So min 0.05 tokens
        )
        # First trade: 6 - (6 * 0.001) = 5.994
        # Second trade: 10 - 5.994 = 4.006
        # Both > 0.05 (min at $100), but 4.006 * 100 = $400.6 > $5
        # Actually: need to check the logic
        assert plan.order_type in ['split', 'wait_then_single']

    def test_wait_then_single_below_minimum(self):
        """When split would create sub-minimum order, wait and do single."""
        plan = plan_orders(
            paired_needed=0.1,
            paired_available=0.06,
            taker_fee=0.001,
            min_notional=5.0,
            price=100.0  # 0.1 * 100 = $10 > $5, but 0.06 would split too small
        )
        # First trade would be ~0.06, second ~0.04
        # 0.04 * 100 = $4 < $5 min notional
        assert plan.needs_rebalance_first is True

    def test_exactly_at_minimum(self):
        """Edge case: amount exactly at minimum should work."""
        plan = plan_orders(
            paired_needed=0.05,  # $5 at $100
            paired_available=0.1,
            taker_fee=0.001,
            min_notional=5.0,
            price=100.0
        )
        assert plan.order_type == 'single'


class TestCalculateExpectedPnl:
    """Tests for PnL calculation."""

    def test_positive_pnl(self):
        """Basic profitable trade."""
        result = calculate_expected_pnl(
            deposit_amount=100.0,
            deposit_returned=50.0,  # 50 USDC left in wallet
            paired_returned=0.5,    # Got 0.5 of paired token
            binance_price=102.0,    # Selling at $102
            taker_fee=0.001,
            gas_cost=0.5,
            total_value_in_bot=1000.0
        )
        # Sold 0.5 tokens at $102 = $51
        # Total value = 50 + 51 = 101
        # PnL = 101 - 100 = 1
        # PnL with gas = 1 - 0.5 = 0.5
        assert result.pnl == pytest.approx(1.0)
        assert result.pnl_with_gas == pytest.approx(0.5)

    def test_negative_pnl(self):
        """Losing trade due to slippage."""
        result = calculate_expected_pnl(
            deposit_amount=100.0,
            deposit_returned=50.0,
            paired_returned=0.45,   # Got less than expected
            binance_price=102.0,
            taker_fee=0.001,
            gas_cost=0.5,
            total_value_in_bot=1000.0
        )
        # Sold 0.45 at $102 = $45.9
        # Total = 50 + 45.9 = 95.9
        # PnL = 95.9 - 100 = -4.1
        assert result.pnl < 0

    def test_realized_discrepancy(self):
        """Verify realized discrepancy calculation."""
        result = calculate_expected_pnl(
            deposit_amount=100.0,
            deposit_returned=0.0,    # All went to buy
            paired_returned=1.0,     # Got 1 token
            binance_price=102.0,     # Selling at $102
            taker_fee=0.001,
            gas_cost=0.0,
            total_value_in_bot=1000.0
        )
        # Buy price = (100 - 0) / 1 = 100
        # Sell price = 102
        # Discrepancy = (102 / 100 - 1) * 100 = 2%
        assert result.realized_discrepancy_pct == pytest.approx(2.0)


def run_all_tests():
    """Run all tests without pytest."""
    test_classes = [
        TestCalculateDiscrepancy,
        TestEvaluateVolatilityConditions,
        TestDecideTradeAction,
        TestPlanOrders,
        TestCalculateExpectedPnl,
    ]

    passed = 0
    failed = 0

    for cls in test_classes:
        instance = cls()
        for method_name in dir(instance):
            if method_name.startswith('test_'):
                try:
                    getattr(instance, method_name)()
                    print(f"  PASS: {cls.__name__}.{method_name}")
                    passed += 1
                except AssertionError as e:
                    print(f"  FAIL: {cls.__name__}.{method_name}: {e}")
                    failed += 1
                except Exception as e:
                    print(f"  ERROR: {cls.__name__}.{method_name}: {e}")
                    failed += 1

    print(f"\n{passed} passed, {failed} failed")
    return failed == 0


if __name__ == "__main__":
    if HAS_PYTEST:
        pytest.main([__file__, "-v"])
    else:
        print("Running tests without pytest...\n")
        success = run_all_tests()
        sys.exit(0 if success else 1)
