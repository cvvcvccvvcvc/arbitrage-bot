"""
Pure planner for vault-slot readiness checks.
"""

from domain.models.vault_slots import VaultSlotReadinessPlan


def plan_vault_slot_readiness(
    *,
    supply_slot,
    balance_slot,
    now: float,
    last_slot_discovery_attempt: float,
    slot_rediscovery_interval_sec: float,
) -> VaultSlotReadinessPlan:
    if supply_slot is not None and balance_slot is not None:
        return VaultSlotReadinessPlan(
            action="ready",
            reason="slots_present",
            elapsed_seconds=0.0,
        )

    elapsed = now - last_slot_discovery_attempt
    if elapsed >= slot_rediscovery_interval_sec:
        return VaultSlotReadinessPlan(
            action="rediscover",
            reason="rediscovery_interval_elapsed",
            elapsed_seconds=elapsed,
        )

    return VaultSlotReadinessPlan(
        action="not_ready",
        reason="waiting_for_rediscovery_interval",
        elapsed_seconds=elapsed,
    )
