from __future__ import annotations

from typing import Sequence

import numpy as np
from loguru import logger

SECONDS_PER_YEAR = 365 * 24 * 60 * 60


class VolatilityService:
    def __init__(self, price_window):
        self.price_window = price_window

    @staticmethod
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

    def compute(self, window_seconds: int, twap_period: int, interval: int = 1) -> tuple[float, float]:
        data: Sequence[tuple[float, float]] = self.price_window.snapshot()

        if len(data) < 2:
            logger.info(f"Insufficient data for volatility calculation: {len(data)} < 2")
            return 0.0, 0.0

        times = np.array([int(t) for t, _ in data], dtype=int)
        prices = np.array([float(p) for _, p in data], dtype=float)

        observed_span = int(times[-1] - times[0])
        if observed_span < window_seconds or observed_span < twap_period:
            logger.info(
                "Insufficient history for volatility/TWAP calculation: "
                f"{observed_span} < {window_seconds} or < {twap_period}"
            )
            return 0.0, 0.0

        end_t = times[-1]
        start_t = end_t - int(window_seconds)
        mask = times >= start_t
        times = times[mask]
        prices = prices[mask]

        interpolated = self._interpolate_to_grid(times=times, prices=prices, interval=interval)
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
