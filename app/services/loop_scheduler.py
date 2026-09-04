"""Action-side loop scheduler built on pure delay planner."""

from __future__ import annotations

from loguru import logger

from domain.planners.loop_delay import plan_loop_delay


class LoopScheduler:
    def __init__(self, config):
        self.config = config

    def sleep_stepped(self, seconds: float, stop_event) -> None:
        """Wait until the timeout expires or the stop event is set."""
        if seconds > 0:
            stop_event.wait(timeout=seconds)

    def regular_delay(self, no_wait, long_wait, short_wait, stop_event):
        plan = plan_loop_delay(
            no_wait=bool(no_wait),
            long_wait=bool(long_wait),
            short_wait=bool(short_wait),
            regular_seconds=float(self.config.interval),
            short_seconds=float(self.config.short_interval),
            long_seconds=float(self.config.long_interval),
        )
        logger.info(f"BREAK: {plan.delay_seconds} sec ({plan.reason})")
        self.sleep_stepped(plan.delay_seconds, stop_event)
        return False, False
