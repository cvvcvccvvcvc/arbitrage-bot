from __future__ import annotations

import collections
import os
import queue
import threading
import time as _time

from binance import ThreadedWebsocketManager
from loguru import logger


class PriceWindow:
    def __init__(self, maxlen: int = 5000):
        self._data: collections.deque[tuple[float, float]] = collections.deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def add_tick(self, ts: float, price: float) -> None:
        with self._lock:
            self._data.append((ts, price))

    def snapshot(self) -> list[tuple[float, float]]:
        with self._lock:
            return list(self._data)


class BinancePriceStream:
    def __init__(self, price_window: PriceWindow, config, queue_maxsize: int = 10_000):
        self.symbol = str(config.main_pair).upper()

        self.api_key = os.getenv("BINANCE_API_KEY")
        self.api_secret = os.getenv("BINANCE_API_SECRET")

        if not self.api_key or not self.api_secret:
            logger.warning("BINANCE_API_KEY / BINANCE_API_SECRET are not set in env")

        self.price_window = price_window
        self.msg_queue: queue.Queue = queue.Queue(maxsize=queue_maxsize)

        self.twm = None
        self._consumer_thread = None
        self._running = False
        self._stop_event = threading.Event()

    def _aggtrade_callback(self, msg) -> None:
        try:
            self.msg_queue.put_nowait(msg)
        except queue.Full:
            # Dropping stale ticks is acceptable for this derived stream.
            return

    def _consume_messages(self) -> None:
        while not self._stop_event.is_set():
            try:
                msg = self.msg_queue.get(timeout=1)
            except queue.Empty:
                continue

            try:
                data = msg.get("data", msg) if isinstance(msg, dict) else msg
                if not isinstance(data, dict):
                    continue

                raw_price = data.get("p")
                if raw_price is None:
                    continue

                price = float(raw_price)
                ts_ms = data.get("T")
                ts = float(ts_ms) / 1000.0 if ts_ms is not None else _time.time()
                self.price_window.add_tick(ts, price)
            except Exception as e:
                logger.warning(f"Price stream consumer error: {e}")

    def start(self) -> None:
        if self._running:
            return

        self._running = True
        self._stop_event.clear()

        self._consumer_thread = threading.Thread(target=self._consume_messages, daemon=True)
        self._consumer_thread.start()

        self.twm = ThreadedWebsocketManager(api_key=self.api_key, api_secret=self.api_secret)
        self.twm.start()
        self.twm.start_aggtrade_socket(callback=self._aggtrade_callback, symbol=self.symbol)

        logger.info(f"Started Binance aggTrade stream for {self.symbol}")

    def stop(self) -> None:
        if not self._running:
            return

        self._running = False
        self._stop_event.set()

        try:
            if self.twm is not None:
                self.twm.stop()
        except Exception as e:
            logger.warning(f"TWM stop error: {e}")

        self.twm = None

        try:
            if self._consumer_thread is not None:
                self._consumer_thread.join(timeout=3)
        except Exception:
            pass

        self._consumer_thread = None
        logger.info("Stopped BinancePriceStream")

    def ensure_running(self) -> None:
        """Best-effort stream health check with restart on known failures."""
        if self.twm is None or not self._running:
            logger.warning("Price stream is not running. Starting...")
            self.start()
            return

        try:
            socket_running = getattr(self.twm, "_socket_running", None)
            if socket_running is False:
                logger.warning("WebSocket manager is unhealthy. Restarting price stream...")
                self.stop()
                self.start()
        except Exception as e:
            logger.warning(f"Stream health-check failed: {e}")

    def last_price(self) -> float | None:
        snap = self.price_window.snapshot()
        if not snap:
            return None
        return float(snap[-1][1])
