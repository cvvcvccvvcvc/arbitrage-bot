from core.price_stream import BinancePriceStream, PriceWindow
import time

monitor_path = 'refactor/monitor.json'
price_window = PriceWindow(maxlen=5000)
ws = BinancePriceStream(price_window, monitor_path)
ws.ensure_running()
print(price_window.snapshot())
time.sleep(1)
print(price_window.snapshot())
time.sleep(1)
print(price_window.snapshot())
time.sleep(1)
print('проверяю')
ws.ensure_running()
print('проверил')
print(price_window.snapshot())
time.sleep(1)
print(price_window.snapshot())
ws.stop()