import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.reset_state_action_service import ResetStateActionService
from domain.models.reset_state import ResetStatePlan


def _plan(should_top_up_gas: bool) -> ResetStatePlan:
    return ResetStatePlan(
        action="run",
        reason="ok",
        should_top_up_gas=should_top_up_gas,
    )


def test_execute_runs_full_flow_and_returns_ok():
    calls = []
    service = ResetStateActionService(
        top_up_gas_fn=lambda: calls.append("gas"),
        unwind_lp_fn=lambda: calls.append("unwind") or True,
        hedge_spot_fn=lambda: calls.append("hedge") or "ok",
        ensure_reserves_state_fn=lambda: calls.append("reserves") or "ok",
    )

    result = service.execute(_plan(should_top_up_gas=True))

    assert calls == ["gas", "unwind", "hedge", "reserves"]
    assert result.state == "ok"
    assert result.submitted is True


def test_execute_skips_gas_when_plan_disables_it():
    calls = []
    service = ResetStateActionService(
        top_up_gas_fn=lambda: calls.append("gas"),
        unwind_lp_fn=lambda: calls.append("unwind") or True,
        hedge_spot_fn=lambda: calls.append("hedge") or "ok",
        ensure_reserves_state_fn=lambda: calls.append("reserves") or "ok",
    )

    result = service.execute(_plan(should_top_up_gas=False))

    assert calls == ["unwind", "hedge", "reserves"]
    assert result.state == "ok"


def test_execute_returns_false_when_lp_unwind_fails():
    calls = []
    service = ResetStateActionService(
        top_up_gas_fn=lambda: calls.append("gas"),
        unwind_lp_fn=lambda: calls.append("unwind") or False,
        hedge_spot_fn=lambda: calls.append("hedge") or "ok",
        ensure_reserves_state_fn=lambda: calls.append("reserves") or "ok",
    )

    result = service.execute(_plan(should_top_up_gas=True))

    assert calls == ["gas", "unwind"]
    assert result.state is False
    assert result.reason == "lp_unwind_failed"


def test_execute_returns_changed_when_hedge_changes_state():
    calls = []
    service = ResetStateActionService(
        top_up_gas_fn=lambda: calls.append("gas"),
        unwind_lp_fn=lambda: calls.append("unwind") or True,
        hedge_spot_fn=lambda: calls.append("hedge") or "changed",
        ensure_reserves_state_fn=lambda: calls.append("reserves") or "ok",
    )

    result = service.execute(_plan(should_top_up_gas=True))

    assert calls == ["gas", "unwind", "hedge"]
    assert result.state == "changed"
    assert result.reason == "hedge_changed_state"

