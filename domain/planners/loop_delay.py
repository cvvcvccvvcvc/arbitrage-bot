"""Pure planner for selecting loop delay branch."""

from domain.models.loop_delay import LoopDelayPlan

MIN_NO_WAIT_SECONDS = 2.0


def plan_loop_delay(
    *,
    no_wait: bool,
    long_wait: bool,
    short_wait: bool,
    regular_seconds: float,
    short_seconds: float,
    long_seconds: float,
) -> LoopDelayPlan:
    if no_wait:
        return LoopDelayPlan(reason="no_wait", delay_seconds=MIN_NO_WAIT_SECONDS)
    if long_wait:
        return LoopDelayPlan(reason="long_wait", delay_seconds=float(long_seconds))
    if short_wait:
        return LoopDelayPlan(reason="short_wait", delay_seconds=float(short_seconds))
    return LoopDelayPlan(reason="regular", delay_seconds=float(regular_seconds))

