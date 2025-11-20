# core/price_stream.py
import collections
import threading
from binance import ThreadedWebsocketManager
import time as _time
import os 
import json
from loguru import logger
import warnings
import asyncio

class PriceWindow:
    def __init__(self, maxlen=5000):
        self._data = collections.deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def add_tick(self, ts, price):
        with self._lock:
            self._data.append((ts, price))

    def snapshot(self):
        with self._lock:
            return list(self._data)


class BinancePriceStream:
    def __init__(self, price_window, monitor_path):
        with open(monitor_path, "r") as f:
            monitoringDict = json.load(f)
        self.symbol = monitoringDict['symbol']
        self.API_KEY = os.getenv("BINANCE_API_KEY")
        self.API_SECRET = os.getenv("BINANCE_API_SECRET")
        self.price_window = price_window
        self.twm = None

    def _aggtrade_callback(self, msg):
        try:
            # нормализуем формат
            data = msg.get('data', msg)
            if 'p' not in data:
                return
            price = float(data['p'])
            ts = float(data.get('T', _time.time() * 1000)) / 1000.0
            self.price_window.add_tick(ts, price)
        except Exception as e:
            self.logger.warning(f"Error in aggtrade_callback: {e}")

    def start(self):
        try:
            self.twm = ThreadedWebsocketManager(
                api_key=self.API_KEY,
                api_secret=self.API_SECRET
            )
            self.twm.start()
            self.twm.start_aggtrade_socket(
                callback=self._aggtrade_callback,
                symbol=self.symbol
            )
            logger.info("Started Binance aggtrade websocket")
        except Exception as e:
            logger.warning(f"WebSocket failed to start: {e}")

    def stop(self):
        try:
            if self.twm:
                self.twm.stop()
        except Exception:
            pass
        
        # подавляем asyncio errors
        warnings.filterwarnings("ignore", category=RuntimeWarning)
        try:
            asyncio.get_event_loop().close()
        except Exception:
            pass


    def ensure_running(self):
        if self.twm is None:
            self.start()
            logger.info("Started new WebSocket manager")
            return
        try:
            if not self.twm._socket_running:
                logger.warning("WebSocket not running, restarting...")
                self.stop()
                self.start()
        except Exception:
            # На случай разных реализаций TWM
            logger.warning("WebSocket check failed, restarting...")
            self.stop()
            self.start()


