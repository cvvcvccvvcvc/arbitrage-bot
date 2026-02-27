"""Unit tests for pure volatility/TWAP metrics planner."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.planners.volatility_metrics import compute_volatility_and_twap


def test_returns_zero_on_insufficient_points():
    volatility, twap = compute_volatility_and_twap(
        data=[(1.0, 100.0)],
        window_seconds=10,
        twap_period=5,
    )
    assert volatility == 0.0
    assert twap == 0.0


def test_returns_zero_on_insufficient_time_span():
    data = [
        (1000.0, 100.0),
        (1001.0, 101.0),
    ]
    volatility, twap = compute_volatility_and_twap(
        data=data,
        window_seconds=10,
        twap_period=5,
    )
    assert volatility == 0.0
    assert twap == 0.0


def test_constant_price_produces_zero_sigma_and_valid_twap():
    data = [(float(t), 100.0) for t in range(0, 31)]
    volatility, twap = compute_volatility_and_twap(
        data=data,
        window_seconds=20,
        twap_period=10,
    )
    assert volatility == 0.0
    assert twap == 100.0
