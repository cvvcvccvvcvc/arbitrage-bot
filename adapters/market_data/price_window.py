"""Thread-safe in-memory price window."""

from __future__ import annotations

import collections
import threading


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

