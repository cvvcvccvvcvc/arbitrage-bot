"""Unit tests for pure run-loop delay planner."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.planners.loop_delay import MIN_NO_WAIT_SECONDS, plan_loop_delay


def test_no_wait_branch():
    plan = plan_loop_delay(
        no_wait=True,
        long_wait=False,
        short_wait=False,
        regular_seconds=10,
        short_seconds=5,
        long_seconds=30,
    )
    assert plan.reason == "no_wait"
    assert plan.delay_seconds == MIN_NO_WAIT_SECONDS


def test_long_wait_branch():
    plan = plan_loop_delay(
        no_wait=False,
        long_wait=True,
        short_wait=True,
        regular_seconds=10,
        short_seconds=5,
        long_seconds=30,
    )
    assert plan.reason == "long_wait"
    assert plan.delay_seconds == 30


def test_short_wait_branch():
    plan = plan_loop_delay(
        no_wait=False,
        long_wait=False,
        short_wait=True,
        regular_seconds=10,
        short_seconds=5,
        long_seconds=30,
    )
    assert plan.reason == "short_wait"
    assert plan.delay_seconds == 5


def test_regular_branch():
    plan = plan_loop_delay(
        no_wait=False,
        long_wait=False,
        short_wait=False,
        regular_seconds=10,
        short_seconds=5,
        long_seconds=30,
    )
    assert plan.reason == "regular"
    assert plan.delay_seconds == 10
