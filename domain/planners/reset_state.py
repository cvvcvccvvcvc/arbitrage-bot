"""
Pure planner for reset-state flow.
"""

from domain.models.reset_state import ResetStatePlan, ResetStateSnapshot


def plan_reset_state(snapshot: ResetStateSnapshot) -> ResetStatePlan:
    should_skip_gas_topup = (
        snapshot.should_skip_gas_topup
        if snapshot.should_skip_gas_topup is not None
        else snapshot.is_wrapped_native_paired_token
    )
    return ResetStatePlan(
        action="run",
        reason="ok",
        should_top_up_gas=not should_skip_gas_topup,
        should_sync_wrapped_native_deposit=snapshot.should_sync_wrapped_native_deposit,
    )
