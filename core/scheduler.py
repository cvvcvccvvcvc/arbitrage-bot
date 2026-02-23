from __future__ import annotations

import time

from loguru import logger


MIN_NO_WAIT_SECONDS = 2


class Scheduler:
    def __init__(self, config, step: float = 0.1):
        self.step = step
        self.config = config

    def sleep_stepped(self, seconds: float, stop_event) -> None:
        """Interruptible sleep used across bot loops."""
        slept = 0.0
        while slept < seconds and not stop_event.is_set():
            remaining = seconds - slept
            chunk = min(self.step, remaining)
            time.sleep(chunk)
            slept += chunk

    def sleep_steped(self, seconds: float, stop_event) -> None:
        """Backward-compatible alias for historical typo in method name."""
        self.sleep_stepped(seconds=seconds, stop_event=stop_event)

    def regular_delay(self, no_wait, long_wait, short_wait, stop_event):
        if no_wait:
            logger.info(f"BREAK: {MIN_NO_WAIT_SECONDS} sec (min)")
            self.sleep_stepped(MIN_NO_WAIT_SECONDS, stop_event)
        elif long_wait:
            logger.info(f"BREAK: {self.config.long_interval} sec")
            self.sleep_stepped(self.config.long_interval, stop_event)
        elif short_wait:
            logger.info(f"BREAK: {self.config.short_interval} sec")
            self.sleep_stepped(self.config.short_interval, stop_event)
        else:
            logger.info(f"BREAK: {self.config.interval} sec")
            self.sleep_stepped(self.config.interval, stop_event)

        return False, False
