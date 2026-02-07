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
    main_pair: str
    additional_pair: str = ""


class BinancePriceStream:
    def __init__(self, price_window: PriceWindow, config: PriceStreamConfig, queue_maxsize: int = 10_000):
        self.symbol = config.symbol.upper()
        self.main_pair = config.main_pair.upper()
        self.additional_pair = config.additional_pair.upper() if config.additional_pair else ""

        self.API_KEY = os.getenv("BINANCE_API_KEY")
        self.API_SECRET = os.getenv("BINANCE_API_SECRET")

        if not self.API_KEY or not self.API_SECRET:
            logger.warning("BINANCE_API_KEY / BINANCE_API_SECRET are not set in env")

        self.price_window = price_window

        # For cross-pair price calculation
        self.latest_main_price = None
        self.latest_additional_price = None
        self._price_lock = threading.Lock()

        self.msg_queue = queue.Queue(maxsize=queue_maxsize)

        self.twm = None
        self._consumer_thread = None
        self._running = False
        self._stop_event = threading.Event()

    # ---- websocket callback ----
    def _aggtrade_callback(self, msg):
        # callback runs in TWM thread(s)
        try:
            if self.additional_pair:
                self.msg_queue.put_nowait(('main', msg))
            else:
                self.msg_queue.put_nowait(msg)
        except queue.Full:
            # drop silently — ok for high-frequency streams
            pass

    def _aggtrade_callback_additional(self, msg):
        # callback for additional pair stream
        try:
            self.msg_queue.put_nowait(('additional', msg))
        except queue.Full:
            pass

    # ---- consumer thread ----
    def _consume_messages(self):
        while not self._stop_event.is_set():
            try:
                msg_item = self.msg_queue.get(timeout=1)
            except queue.Empty:
                continue

            try:
                # If additional_pair is set, msg_item is tuple (stream_type, msg)
                # Otherwise it's just msg for backward compatibility
                if self.additional_pair:
                    stream_type, msg = msg_item
                else:
                    stream_type = 'main'
                    msg = msg_item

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

                # Handle cross-pair calculation
                if self.additional_pair:
                    with self._price_lock:
                        if stream_type == 'main':
                            self.latest_main_price = price
                        else:  # additional
                            self.latest_additional_price = price

                        # Calculate cross price if both are available
                        if self.latest_main_price is not None and self.latest_additional_price is not None:
                            cross_price = self.latest_main_price / self.latest_additional_price
                            self.price_window.add_tick(ts, cross_price)
                else:
                    # Direct pair, no calculation needed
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

        # Start websocket manager with larger queue for cross-pair streams
        # Default queue size is 100, which overflows with 2 streams (cross-pair)
        # Set to 5000 to handle high-frequency dual streams
        self.twm = ThreadedWebsocketManager(
            api_key=self.API_KEY,
            api_secret=self.API_SECRET,
            message_queue_size=5000
        )
        self.twm.start()

        # Subscribe to main pair stream
        self.twm.start_aggtrade_socket(callback=self._aggtrade_callback, symbol=self.main_pair)
        logger.info(f"Started Binance aggTrade stream for {self.main_pair}")

        # Subscribe to additional pair stream if needed for cross-pair calculation
        if self.additional_pair:
            self.twm.start_aggtrade_socket(callback=self._aggtrade_callback_additional, symbol=self.additional_pair)
            logger.info(f"Started additional Binance aggTrade stream for {self.additional_pair}")
            logger.info(f"Cross-pair calculation: {self.symbol} = {self.main_pair} / {self.additional_pair}")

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
