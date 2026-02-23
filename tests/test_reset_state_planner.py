import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.models.reset_state import ResetStateSnapshot
from domain.planners.reset_state import plan_reset_state


def test_plan_reset_state_skips_gas_topup_for_wrapped_native_pairs():
    plan = plan_reset_state(
        ResetStateSnapshot(is_wrapped_native_paired_token=True)
    )
    assert plan.action == "run"
    assert plan.should_top_up_gas is False


def test_plan_reset_state_requests_gas_topup_for_non_wrapped_pairs():
    plan = plan_reset_state(
        ResetStateSnapshot(is_wrapped_native_paired_token=False)
    )
    assert plan.action == "run"
    assert plan.should_top_up_gas is True

