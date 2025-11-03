import numpy as np
def compute_annual_volatility(data, window_seconds, interval=1):
    if len(data) < 2:
        return 0.0

    times = np.array([t for t, p in data], dtype=int)
    prices = np.array([p for t, p in data], dtype=float)

    end_t = times[-1]
    start_t = end_t - window_seconds
    mask = times >= start_t
    times = times[mask]
    prices = prices[mask]

    # 2. интерполируем на равные секунды
    interpolated = []
    ts_start, ts_end = times[0], times[-1]
    grid = np.arange(ts_start, ts_end + 1, interval)
    last_price = prices[-1]
    i = 0
    for ts in grid:
        while i < len(prices) and times[i] <= ts:
            last_price = prices[i]
            i += 1
        interpolated.append(last_price)

    interpolated = np.array(interpolated, dtype=float)
    
    # 3. лог-доходности
    logrets = np.diff(np.log(interpolated))
    if len(logrets) == 0:
        return 0.0
    
    # 4. стандартное отклонение * sqrt(annualizer)
    sigma = np.std(logrets, ddof=1) * np.sqrt(365 * 24 * 60 * 60)
    
    # защита от NaN
    if not np.isfinite(sigma):
        return 0.0
    return float(sigma)


data = [(1, 100.0), (3, 101.0), (5, 102.0), (7, 103.0)]
print(compute_annual_volatility(data, window_seconds=10))