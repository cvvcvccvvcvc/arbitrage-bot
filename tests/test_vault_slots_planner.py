import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.planners.vault_slots import plan_vault_slot_readiness


def test_plan_returns_ready_when_both_slots_present():
    plan = plan_vault_slot_readiness(
        supply_slot=2,
        balance_slot=0,
        now=1000.0,
        last_slot_discovery_attempt=900.0,
        slot_rediscovery_interval_sec=300.0,
    )

    assert plan.action == "ready"
    assert plan.reason == "slots_present"


def test_plan_returns_rediscover_when_interval_elapsed():
    plan = plan_vault_slot_readiness(
        supply_slot=None,
        balance_slot=None,
        now=1000.0,
        last_slot_discovery_attempt=600.0,
        slot_rediscovery_interval_sec=300.0,
    )

    assert plan.action == "rediscover"
    assert plan.reason == "rediscovery_interval_elapsed"
    assert plan.elapsed_seconds == 400.0


def test_plan_returns_not_ready_when_interval_not_elapsed():
    plan = plan_vault_slot_readiness(
        supply_slot=None,
        balance_slot=None,
        now=1000.0,
        last_slot_discovery_attempt=900.0,
        slot_rediscovery_interval_sec=300.0,
    )

    assert plan.action == "not_ready"
    assert plan.reason == "waiting_for_rediscovery_interval"
    assert plan.elapsed_seconds == 100.0
