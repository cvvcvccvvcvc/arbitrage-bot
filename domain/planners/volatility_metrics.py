"""Pure volatility/TWAP metrics calculator from historical price points."""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

SECONDS_PER_YEAR = 365 * 24 * 60 * 60


def _interpolate_to_grid(
    times: np.ndarray,
    prices: np.ndarray,
    interval: int,
) -> np.ndarray:
    ts_start, ts_end = times[0], times[-1]
    if ts_end == ts_start:
        return np.array([float(prices[-1])], dtype=float)

    grid = np.arange(ts_start, ts_end + 1, interval)
    interpolated: list[float] = []
    last_price = float(prices[-1])
    i = 0
    for ts in grid:
        while i < len(prices) and times[i] <= ts:
            last_price = float(prices[i])
            i += 1
        interpolated.append(last_price)
    return np.array(interpolated, dtype=float)


def compute_volatility_and_twap(
    *,
    data: Sequence[tuple[float, float]],
    window_seconds: int,
    twap_period: int,
    interval: int = 1,
) -> tuple[float, float]:
    if len(data) < 2:
        return 0.0, 0.0

    times = np.array([int(t) for t, _ in data], dtype=int)
    prices = np.array([float(p) for _, p in data], dtype=float)

    observed_span = int(times[-1] - times[0])
    if observed_span < window_seconds or observed_span < twap_period:
        return 0.0, 0.0

    end_t = times[-1]
    start_t = end_t - int(window_seconds)
    mask = times >= start_t
    times = times[mask]
    prices = prices[mask]

    interpolated = _interpolate_to_grid(times=times, prices=prices, interval=interval)
    if len(interpolated) <= 1:
        return 0.01, float(interpolated[-1])

    log_returns = np.diff(np.log(interpolated))
    if len(log_returns) == 0:
        return 0.0, 0.0

    sigma = np.std(log_returns, ddof=1) * np.sqrt(SECONDS_PER_YEAR)
    if not np.isfinite(sigma):
        return 0.0, 0.0

    total_seconds = int(times[-1] - times[0] + 1)
    take_seconds = min(int(twap_period), total_seconds)
    twap_values = interpolated[-take_seconds:]
    twap = float(np.mean(twap_values))

    return float(sigma), twap


def compute_horizon_volatility_bps(
    *,
    data: Sequence[tuple[float, float]],
    horizon_seconds: int,
    min_observations: int = 120,
) -> float:
    """Sample standard deviation of overlapping horizon returns, in basis points."""
    if horizon_seconds <= 0:
        raise ValueError("Latency horizon must be positive")
    if min_observations < 2:
        raise ValueError("At least two latency observations are required")
    if len(data) < 2:
        raise ValueError("Insufficient price history for latency risk")

    times = np.array([int(t) for t, _ in data], dtype=int)
    prices = np.array([float(p) for _, p in data], dtype=float)
    if not np.all(np.isfinite(prices)) or np.any(prices <= 0):
        raise ValueError("Latency price history must contain finite positive prices")
    if np.any(np.diff(times) < 0):
        raise ValueError("Latency price history must be sorted by timestamp")

    interpolated = _interpolate_to_grid(times=times, prices=prices, interval=1)
    if len(interpolated) <= horizon_seconds:
        raise ValueError("Insufficient price span for latency horizon")

    log_returns = np.log(interpolated[horizon_seconds:] / interpolated[:-horizon_seconds])
    if len(log_returns) < min_observations:
        raise ValueError(
            f"Insufficient latency observations: {len(log_returns)} < {min_observations}"
        )
    sigma_bps = np.std(log_returns, ddof=1) * 10_000
    if not np.isfinite(sigma_bps):
        raise ValueError("Latency volatility is not finite")
    return float(sigma_bps)


def compute_latency_risk_bps(
    *,
    sigma_bps: float,
    sigma_multiplier: float,
    floor_bps: float,
) -> float:
    """Apply a minimum reserve to the scaled execution-horizon volatility."""
    values = {
        "sigma_bps": float(sigma_bps),
        "sigma_multiplier": float(sigma_multiplier),
        "floor_bps": float(floor_bps),
    }
    for name, value in values.items():
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} must be finite and non-negative")
    return max(
        values["sigma_bps"] * values["sigma_multiplier"],
        values["floor_bps"],
    )
