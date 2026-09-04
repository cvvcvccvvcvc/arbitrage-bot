"""Tests for loop scheduler action service."""

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.loop_scheduler import LoopScheduler


def _config():
    return SimpleNamespace(interval=10, short_interval=5, long_interval=30)


def test_sleep_delegates_to_single_interruptible_event_wait():
    scheduler = LoopScheduler(config=_config())
    stop_event = MagicMock(spec=threading.Event)

    scheduler.sleep_stepped(2.75, stop_event)

    stop_event.wait.assert_called_once_with(timeout=2.75)


@pytest.mark.parametrize("seconds", [0, -1])
def test_non_positive_sleep_does_not_wait(seconds):
    scheduler = LoopScheduler(config=_config())
    stop_event = MagicMock(spec=threading.Event)

    scheduler.sleep_stepped(seconds, stop_event)

    stop_event.wait.assert_not_called()


def test_sleep_returns_immediately_when_stop_is_already_set():
    scheduler = LoopScheduler(config=_config())
    stop_event = threading.Event()
    stop_event.set()

    scheduler.sleep_stepped(0.01, stop_event)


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
