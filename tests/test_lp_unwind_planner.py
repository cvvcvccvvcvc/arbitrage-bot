import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.models.lp_unwind import LpUnwindSnapshot
from domain.planners.lp_unwind import plan_lp_unwind


def test_plan_lp_unwind_skip_when_balance_below_threshold():
    snapshot = LpUnwindSnapshot(
        lp_balance_with_decimals=0,
        min_lp_balance_with_decimals=0.01,
    )

    plan = plan_lp_unwind(snapshot)

    assert plan.action == "skip"
    assert plan.reason == "below_min_lp_balance"


def test_plan_lp_unwind_executes_when_balance_present():
    snapshot = LpUnwindSnapshot(
        lp_balance_with_decimals=1 * 10**18,
        min_lp_balance_with_decimals=0.01,
    )

    plan = plan_lp_unwind(snapshot)

    assert plan.action == "withdraw_and_sell"
    assert plan.reason == "lp_balance_present"
    assert plan.lp_balance_with_decimals == 1 * 10**18
