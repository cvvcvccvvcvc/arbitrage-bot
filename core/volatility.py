import numpy as np
from loguru import logger
class VolatilityService:
    def __init__(self, price_window):
        self.price_window = price_window
    
    def compute(self, window_seconds, twap_period, interval=1):
        data = self.price_window.snapshot()

        if len(data) < 2:
            logger.info(f"Недостаточно данных для расчета волатильности {len(data)} < 2")
            return 0.0, 0.0

        
        times = np.array([t for t, p in data], dtype=int)
        prices = np.array([p for t, p in data], dtype=float)

        if (times[-1] - times[0]) < window_seconds or (times[-1] - times[0]) < twap_period:
            logger.info(
                f"Недостаточно данных для расчета {times[-1] - times[0]} < {window_seconds} or < {twap_period}"
            )
            return 0.0, 0.0
        
        end_t = times[-1]
        start_t = end_t - window_seconds
        mask = times >= start_t
        times = times[mask]
        prices = prices[mask]
        print('times', times)
    
        ts_start, ts_end = times[0], times[-1]
        if ts_end == ts_start:
            return 0.01, float(prices[-1])
        grid = np.arange(ts_start, ts_end + 1, interval)
        interpolated = []
        last_price = prices[-1]
        print('grid', grid)
        i = 0
        for ts in grid:
            while i < len(prices) and times[i] <= ts:
                last_price = prices[i]
                i += 1
            interpolated.append(last_price)
        interpolated = np.array(interpolated, dtype=float)

        logrets = np.diff(np.log(interpolated))
        print('interpolated', interpolated)
        if len(logrets) == 0:
            return 0.0, 0.0

        sigma = np.std(logrets, ddof=1) * np.sqrt(365 * 24 * 60 * 60)
        if not np.isfinite(sigma):
            return 0.0, 0.0

        total_seconds = int(ts_end - ts_start + 1)
        take_seconds = min(int(twap_period), total_seconds)
        twap_vals = interpolated[-take_seconds:]
        twap = float(np.mean(twap_vals))

        return float(sigma), float(twap)
