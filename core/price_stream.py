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
import queue


class PriceWindow:
    def __init__(self, maxlen=5000):
        self._data = collections.deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self.msg_queue = queue.Queue(maxsize=10000)
        self._consumer_thread = None
        self._running = False


    def add_tick(self, ts, price):
        with self._lock:
            self._data.append((ts, price))

    def snapshot(self):
        with self._lock:
            return list(self._data)


class BinancePriceStream:
    def __init__(self, price_window, config):
        
        self.symbol = config.symbol
        self.API_KEY = os.getenv("BINANCE_API_KEY")
        self.API_SECRET = os.getenv("BINANCE_API_SECRET")
        self.price_window = price_window
        self.twm = None
        self._running = False

    def _aggtrade_callback(self, msg):
        try:
            self.msg_queue.put_nowait(msg)
        except queue.Full:
            # silently drop — это нормально
            pass
    
    def _consume_messages(self):
        while self._running:
            try:
                msg = self.msg_queue.get(timeout=1)
            except queue.Empty:
                continue

            try:
                data = msg.get('data', msg)
                if 'p' not in data:
                    continue

                price = float(data['p'])
                ts = float(data.get('T', _time.time() * 1000)) / 1000.0
                self.price_window.add_tick(ts, price)
            except Exception as e:
                logger.warning(f"Consumer error: {e}")


    def start(self):
        self._running = True

        self.twm = ThreadedWebsocketManager(
            api_key=self.API_KEY,
            api_secret=self.API_SECRET
        )
        self.twm.start()

        self.twm.start_aggtrade_socket(
            callback=self._aggtrade_callback,
            symbol=self.symbol
        )

        self._consumer_thread = threading.Thread(
            target=self._consume_messages,
            daemon=True
        )
        self._consumer_thread.start()

        logger.info("Started Binance aggtrade websocket + consumer")

    def stop(self):
        self._running = False

        try:
            if self.twm:
                self.twm.stop()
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


