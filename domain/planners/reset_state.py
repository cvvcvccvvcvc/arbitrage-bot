"""
Pure planner for reset-state flow.
"""

from domain.models.reset_state import ResetStatePlan, ResetStateSnapshot


def plan_reset_state(snapshot: ResetStateSnapshot) -> ResetStatePlan:
    return ResetStatePlan(
        action="run",
        reason="ok",
        should_top_up_gas=not snapshot.is_wrapped_native_paired_token,
    )

