"""
Run-forever loop orchestration service.
"""

from typing import Callable

from loguru import logger
from app.ports.action_guard import ActionBlockedError, ActionBusyError


class RunForeverOrchestrator:
    def __init__(
        self,
        *,
        stop_event,
        step_fn: Callable[[], None],
        regular_delay_fn: Callable[[bool, bool, bool, object], tuple[bool, bool]],
        get_no_wait_fn: Callable[[], bool],
        set_no_wait_fn: Callable[[bool], None],
        get_long_wait_fn: Callable[[], bool],
        get_short_wait_fn: Callable[[], bool],
        set_short_wait_fn: Callable[[bool], None],
        on_exit_fn: Callable[[], None],
    ):
        self.stop_event = stop_event
        self.step_fn = step_fn
        self.regular_delay_fn = regular_delay_fn
        self.get_no_wait_fn = get_no_wait_fn
        self.set_no_wait_fn = set_no_wait_fn
        self.get_long_wait_fn = get_long_wait_fn
        self.get_short_wait_fn = get_short_wait_fn
        self.set_short_wait_fn = set_short_wait_fn
        self.on_exit_fn = on_exit_fn

    def run(self) -> None:
        try:
            while not self.stop_event.is_set():
                try:
                    self.step_fn()
                except ActionBusyError as error:
                    self.set_no_wait_fn(False)
                    logger.info(f"Capital action in progress; waiting: {error}")
                except ActionBlockedError as error:
                    self.stop_event.set()
                    logger.critical(str(error))
                    raise
                except Exception as e:
                    self.set_no_wait_fn(True)
                    logger.info(f"Unexpected error in step: {e}")

                next_no_wait, next_short_wait = self.regular_delay_fn(
                    self.get_no_wait_fn(),
                    self.get_long_wait_fn(),
                    self.get_short_wait_fn(),
                    self.stop_event,
                )
                self.set_no_wait_fn(next_no_wait)
                self.set_short_wait_fn(next_short_wait)
        finally:
            self.on_exit_fn()
