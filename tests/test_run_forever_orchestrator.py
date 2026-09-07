import threading
from unittest.mock import MagicMock
import pytest

from app.services.run_forever_orchestrator import RunForeverOrchestrator
from app.ports.action_guard import ActionBlockedError, ActionBusyError


def test_run_calls_step_and_delay_until_stop_then_calls_on_exit():
    stop_event = threading.Event()
    calls = {"step": 0}

    def _step():
        calls["step"] += 1
        if calls["step"] >= 2:
            stop_event.set()

    regular_delay = MagicMock(return_value=(False, False))
    on_exit = MagicMock()
    state = {"no_wait": False, "long_wait": False, "short_wait": False}
    orchestrator = RunForeverOrchestrator(
        stop_event=stop_event,
        step_fn=_step,
        regular_delay_fn=regular_delay,
        get_no_wait_fn=lambda: state["no_wait"],
        set_no_wait_fn=lambda value: state.__setitem__("no_wait", value),
        get_long_wait_fn=lambda: state["long_wait"],
        get_short_wait_fn=lambda: state["short_wait"],
        set_short_wait_fn=lambda value: state.__setitem__("short_wait", value),
        on_exit_fn=on_exit,
    )

    orchestrator.run()

    assert calls["step"] == 2
    assert regular_delay.call_count == 2
    on_exit.assert_called_once_with()


def test_run_sets_no_wait_true_when_step_raises_then_applies_delay_result():
    stop_event = threading.Event()
    step = MagicMock(side_effect=RuntimeError("boom"))
    on_exit = MagicMock()
    state = {"no_wait": False, "long_wait": False, "short_wait": False}

    def _regular_delay(no_wait, long_wait, short_wait, _stop_event):
        assert no_wait is True
        assert long_wait is False
        assert short_wait is False
        stop_event.set()
        return False, True

    regular_delay = MagicMock(side_effect=_regular_delay)
    orchestrator = RunForeverOrchestrator(
        stop_event=stop_event,
        step_fn=step,
        regular_delay_fn=regular_delay,
        get_no_wait_fn=lambda: state["no_wait"],
        set_no_wait_fn=lambda value: state.__setitem__("no_wait", value),
        get_long_wait_fn=lambda: state["long_wait"],
        get_short_wait_fn=lambda: state["short_wait"],
        set_short_wait_fn=lambda value: state.__setitem__("short_wait", value),
        on_exit_fn=on_exit,
    )

    orchestrator.run()

    step.assert_called_once_with()
    regular_delay.assert_called_once_with(True, False, False, stop_event)
    assert state["no_wait"] is False
    assert state["short_wait"] is True
    on_exit.assert_called_once_with()


def test_run_exits_immediately_when_stop_already_set():
    stop_event = threading.Event()
    stop_event.set()
    step = MagicMock()
    regular_delay = MagicMock()
    on_exit = MagicMock()
    orchestrator = RunForeverOrchestrator(
        stop_event=stop_event,
        step_fn=step,
        regular_delay_fn=regular_delay,
        get_no_wait_fn=lambda: False,
        set_no_wait_fn=lambda _value: None,
        get_long_wait_fn=lambda: False,
        get_short_wait_fn=lambda: False,
        set_short_wait_fn=lambda _value: None,
        on_exit_fn=on_exit,
    )

    orchestrator.run()

    step.assert_not_called()
    regular_delay.assert_not_called()
    on_exit.assert_called_once_with()


@pytest.mark.parametrize("error", [ActionBlockedError("unresolved"), ActionBusyError("live action")])
def test_action_barrier_stops_or_waits_without_a_fast_retry(error):
    stop_event = threading.Event()
    step = MagicMock(side_effect=error)
    on_exit = MagicMock()
    no_wait = []

    def delay(*args):
        stop_event.set()
        return False, False

    regular_delay = MagicMock(side_effect=delay)
    orchestrator = RunForeverOrchestrator(
        stop_event=stop_event, step_fn=step, regular_delay_fn=regular_delay,
        get_no_wait_fn=lambda: no_wait[-1], set_no_wait_fn=no_wait.append,
        get_long_wait_fn=lambda: False, get_short_wait_fn=lambda: False,
        set_short_wait_fn=lambda value: None, on_exit_fn=on_exit,
    )
    if isinstance(error, ActionBlockedError):
        with pytest.raises(ActionBlockedError):
            orchestrator.run()
        regular_delay.assert_not_called()
    else:
        orchestrator.run()
        regular_delay.assert_called_once_with(False, False, False, stop_event)
    assert stop_event.is_set()
    step.assert_called_once_with()
    on_exit.assert_called_once_with()
