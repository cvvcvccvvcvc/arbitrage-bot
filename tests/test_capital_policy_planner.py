"""Unit tests for pure capital-policy update planner."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.planners.capital_policy import plan_capital_policy_update


def test_disable_trading_applies_immediately():
    decision = plan_capital_policy_update(
        current_target=1000.0,
        new_target=0.0,
        update_threshold=0.1,
    )
    assert decision.action == "apply"
    assert decision.reason == "disable_trading"
    assert decision.new_target == 0.0


def test_already_disabled_is_skipped():
    decision = plan_capital_policy_update(
        current_target=0.0,
        new_target=0.0,
        update_threshold=0.1,
    )
    assert decision.action == "skip"
    assert decision.reason == "already_disabled"


def test_change_above_threshold_applies():
    decision = plan_capital_policy_update(
        current_target=1000.0,
        new_target=1300.0,
        update_threshold=0.1,
    )
    assert decision.action == "apply"
    assert decision.reason == "change_above_threshold"


def test_change_below_threshold_is_skipped():
    decision = plan_capital_policy_update(
        current_target=1000.0,
        new_target=1050.0,
        update_threshold=0.1,
    )
    assert decision.action == "skip"
    assert decision.reason == "change_below_threshold"


def test_reenable_from_zero_applies():
    decision = plan_capital_policy_update(
        current_target=0.0,
        new_target=500.0,
        update_threshold=0.1,
    )
    assert decision.action == "apply"
    assert decision.change_pct == 100.0
