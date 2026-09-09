"""Unit tests for pure volatility/TWAP metrics planner."""


import pytest

from domain.planners.volatility_metrics import (
    compute_horizon_volatility_bps,
    compute_latency_risk_bps,
    compute_volatility_and_twap,
)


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


def test_horizon_volatility_measures_returns_at_execution_delay():
    prices = [100.0, 101.0, 100.0, 102.0, 101.0, 103.0]
    data = [(float(second), price) for second, price in enumerate(prices)]

    result = compute_horizon_volatility_bps(
        data=data,
        horizon_seconds=2,
        min_observations=4,
    )

    expected_returns = [
        0.0,
        0.00985229644301164,
        0.009950330853168092,
        0.009756174945364656,
    ]
    # Keep the assertion tied to the public result, not implementation details.
    import numpy as np

    assert result == pytest.approx(np.std(expected_returns, ddof=1) * 10_000)


def test_horizon_volatility_rejects_too_few_observations():
    with pytest.raises(ValueError, match="Insufficient latency observations"):
        compute_horizon_volatility_bps(
            data=[(float(second), 100.0) for second in range(10)],
            horizon_seconds=6,
            min_observations=120,
        )


@pytest.mark.parametrize(
    ("sigma_bps", "expected"),
    [(0.0, 3.5), (3.5, 3.5), (4.0, 4.0)],
)
def test_latency_risk_uses_floor_until_scaled_sigma_exceeds_it(
    sigma_bps,
    expected,
):
    assert compute_latency_risk_bps(
        sigma_bps=sigma_bps,
        sigma_multiplier=1.0,
        floor_bps=3.5,
    ) == pytest.approx(expected)


@pytest.mark.parametrize("value", [-1.0, float("nan"), float("inf")])
def test_latency_risk_rejects_invalid_floor(value):
    with pytest.raises(ValueError, match="floor_bps"):
        compute_latency_risk_bps(
            sigma_bps=1.0,
            sigma_multiplier=1.0,
            floor_bps=value,
        )
