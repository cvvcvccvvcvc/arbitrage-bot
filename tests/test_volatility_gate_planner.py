import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.planners.volatility_gate import plan_volatility_warmup


def test_plan_volatility_warmup_skips_gate_when_config_disabled():
    plan = plan_volatility_warmup(
        skip_vol_check=True,
        first_step=True,
        vol_window_seconds=1200,
        twap_period=300,
    )

    assert plan.action == "skip_gate"
    assert plan.reason == "skip_vol_check_enabled"
    assert plan.sleep_seconds == 0


def test_plan_volatility_warmup_proceeds_without_sleep_after_first_step():
    plan = plan_volatility_warmup(
        skip_vol_check=False,
        first_step=False,
        vol_window_seconds=1200,
        twap_period=300,
    )

    assert plan.action == "proceed"
    assert plan.reason == "already_warmed_up"
    assert plan.sleep_seconds == 0


def test_plan_volatility_warmup_sleeps_on_first_step():
    plan = plan_volatility_warmup(
        skip_vol_check=False,
        first_step=True,
        vol_window_seconds=1200,
        twap_period=300,
    )

    assert plan.action == "sleep_then_proceed"
    assert plan.reason == "initial_warmup"
    assert plan.sleep_seconds == 1700

