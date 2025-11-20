from core.volatility import VolatilityService
from core.price_stream import BinancePriceStream, PriceWindow
import time

monitor_path = 'refactor/monitor.json'
price_window = PriceWindow(maxlen=5000)
ws = BinancePriceStream(price_window, monitor_path)
ws.start()
vol_service = VolatilityService(price_window)

for i in range(100):
    vol, twap = vol_service.compute(window_seconds=5, twap_period=5)
    print(price_window.snapshot())
    print(vol, twap)
    time.sleep(1)

ws.stop()
# price_window = PriceWindow(maxlen=5000)
# price_window.add_tick(ts=0, price=1)
# price_window.add_tick(ts=2, price=2)
# price_window.add_tick(ts=4, price=1)
# price_window.add_tick(ts=6, price=2)
# price_window.add_tick(ts=6, price=3)
# vol_service = VolatilityService(price_window)
# print(vol_service.compute(window_seconds=3, twap_period=3))