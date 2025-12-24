# core/price_stream.py
import collections
import threading
import time as _time
import os
import queue
from dataclasses import dataclass
from loguru import logger
from binance import ThreadedWebsocketManager


class PriceWindow:
    def __init__(self, maxlen=5000):
        self._data = collections.deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def add_tick(self, ts: float, price: float):
        with self._lock:
            self._data.append((ts, price))

    def snapshot(self):
        with self._lock:
            return list(self._data)


@dataclass
class PriceStreamConfig:
    symbol: str


class BinancePriceStream:
    def __init__(self, price_window: PriceWindow, config: PriceStreamConfig, queue_maxsize: int = 10_000):
        self.symbol = config.symbol.upper()

        self.API_KEY = os.getenv("BINANCE_API_KEY")
        self.API_SECRET = os.getenv("BINANCE_API_SECRET")

        if not self.API_KEY or not self.API_SECRET:
            logger.warning("BINANCE_API_KEY / BINANCE_API_SECRET are not set in env")

        self.price_window = price_window

        self.msg_queue = queue.Queue(maxsize=queue_maxsize)

        self.twm = None
        self._consumer_thread = None
        self._running = False
        self._stop_event = threading.Event()

    # ---- websocket callback ----
    def _aggtrade_callback(self, msg):
        # callback runs in TWM thread(s)
        try:
            self.msg_queue.put_nowait(msg)
        except queue.Full:
            # drop silently — ok for high-frequency streams
            pass

    # ---- consumer thread ----
    def _consume_messages(self):
        while not self._stop_event.is_set():
            try:
                msg = self.msg_queue.get(timeout=1)
            except queue.Empty:
                continue

            try:
                # Sometimes python-binance wraps payload like {"stream": "...", "data": {...}}
                data = msg.get("data", msg) if isinstance(msg, dict) else msg
                if not isinstance(data, dict):
                    continue

                # aggTrade payload has price in 'p' (string)
                p = data.get("p")
                if p is None:
                    continue

                price = float(p)

                # timestamp in ms: 'T' (trade time). If missing — use local time.
                T = data.get("T")
                if T is None:
                    ts = _time.time()
                else:
                    ts = float(T) / 1000.0

                self.price_window.add_tick(ts, price)

            except Exception as e:
                logger.warning(f"Consumer error: {e}")

    # ---- lifecycle ----
    def start(self):
        if self._running:
            return

        self._running = True
        self._stop_event.clear()

        # Start consumer first (safe)
        self._consumer_thread = threading.Thread(target=self._consume_messages, daemon=True)
        self._consumer_thread.start()

        # Start websocket manager
        self.twm = ThreadedWebsocketManager(api_key=self.API_KEY, api_secret=self.API_SECRET)
        self.twm.start()

        self.twm.start_aggtrade_socket(callback=self._aggtrade_callback, symbol=self.symbol)

        logger.info(f"Started Binance aggTrade stream for {self.symbol}")

    def stop(self):
        if not self._running:
            return

        self._running = False
        self._stop_event.set()

        # stop websocket manager
        try:
            if self.twm is not None:
                self.twm.stop()
        except Exception as e:
            logger.warning(f"TWM stop error: {e}")

        self.twm = None

        # give consumer time to exit
        try:
            if self._consumer_thread is not None:
                self._consumer_thread.join(timeout=3)
        except Exception:
            pass

        self._consumer_thread = None
        logger.info("Stopped BinancePriceStream")

    def ensure_running(self):
        """
        Best-effort health check. If anything looks off, restart.
        """
        if self.twm is None or not self._running:
            logger.warning("Stream not running (twm is None or _running False). Starting...")
            self.start()
            return

        # Some python-binance versions have private flags; don't rely on them.
        # If we can’t verify, we just do nothing.
        try:
            socket_running = getattr(self.twm, "_socket_running", None)
            if socket_running is False:
                logger.warning("WebSocket not running, restarting...")
                self.stop()
                self.start()
        except Exception as e:
            logger.warning(f"ensure_running check failed: {e} (no restart)")

    # optional helper
    def last_price(self):
        snap = self.price_window.snapshot()
        if not snap:
            return None
        return snap[-1][1]
