"""
Pure planner for LP unwind flow.
"""

from domain.models.lp_unwind import LpUnwindPlan, LpUnwindSnapshot


def plan_lp_unwind(snapshot: LpUnwindSnapshot) -> LpUnwindPlan:
    if snapshot.lp_balance_with_decimals <= snapshot.min_lp_balance_with_decimals:
        return LpUnwindPlan(
            action="skip",
            reason="below_min_lp_balance",
            lp_balance_with_decimals=snapshot.lp_balance_with_decimals,
        )

    return LpUnwindPlan(
        action="withdraw_and_sell",
        reason="lp_balance_present",
        lp_balance_with_decimals=snapshot.lp_balance_with_decimals,
    )
