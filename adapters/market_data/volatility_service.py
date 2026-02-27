"""Volatility/TWAP service over in-memory price window."""

from __future__ import annotations

from loguru import logger

from domain.planners.volatility_metrics import compute_volatility_and_twap


class VolatilityService:
    def __init__(self, price_window):
        self.price_window = price_window

    def compute(self, window_seconds: int, twap_period: int, interval: int = 1) -> tuple[float, float]:
        data = self.price_window.snapshot()
        volatility, twap = compute_volatility_and_twap(
            data=data,
            window_seconds=window_seconds,
            twap_period=twap_period,
            interval=interval,
        )
        if volatility == 0.0 and twap == 0.0:
            if len(data) < 2:
                logger.info(f"Insufficient data for volatility calculation: {len(data)} < 2")
            elif len(data) >= 2:
                observed_span = int(data[-1][0] - data[0][0])
                logger.info(
                    "Insufficient history for volatility/TWAP calculation: "
                    f"{observed_span} < {window_seconds} or < {twap_period}"
                )
        return volatility, twap

