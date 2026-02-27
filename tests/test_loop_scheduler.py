"""Tests for loop scheduler action service."""

import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.loop_scheduler import LoopScheduler


def _config():
    return SimpleNamespace(interval=10, short_interval=5, long_interval=30)


def test_regular_delay_uses_no_wait_minimum():
    scheduler = LoopScheduler(config=_config())
    scheduler.sleep_stepped = MagicMock()

    next_no_wait, next_short_wait = scheduler.regular_delay(
        no_wait=True,
        long_wait=False,
        short_wait=False,
        stop_event=MagicMock(),
    )

    scheduler.sleep_stepped.assert_called_once()
    assert scheduler.sleep_stepped.call_args[0][0] == 2.0
    assert (next_no_wait, next_short_wait) == (False, False)


def test_regular_delay_uses_long_interval():
    scheduler = LoopScheduler(config=_config())
    scheduler.sleep_stepped = MagicMock()

    scheduler.regular_delay(
        no_wait=False,
        long_wait=True,
        short_wait=False,
        stop_event=MagicMock(),
    )

    assert scheduler.sleep_stepped.call_args[0][0] == 30


def test_regular_delay_uses_short_interval():
    scheduler = LoopScheduler(config=_config())
    scheduler.sleep_stepped = MagicMock()

    scheduler.regular_delay(
        no_wait=False,
        long_wait=False,
        short_wait=True,
        stop_event=MagicMock(),
    )

    assert scheduler.sleep_stepped.call_args[0][0] == 5
