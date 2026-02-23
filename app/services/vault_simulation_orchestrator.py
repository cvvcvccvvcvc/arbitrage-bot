"""
Vault simulation orchestration service.
"""

from typing import Callable

from domain.models.vault_slots import VaultSlotState


class VaultSimulationOrchestrator:
    def __init__(self, *, simulation_service):
        self.simulation_service = simulation_service

    def discover_slots(
        self,
        *,
        test_deposit_token_amount: float,
        deposit_token_decimals: int,
        to_base_units_fn: Callable[[float, int], int],
    ) -> VaultSlotState:
        test_amount_with_decimals = to_base_units_fn(
            test_deposit_token_amount,
            deposit_token_decimals,
        )
        self.simulation_service.discover_vault_slots(
            test_deposit_amount_with_decimals=test_amount_with_decimals
        )
        return VaultSlotState(
            supply_slot=self.simulation_service.supply_slot,
            balance_slot=self.simulation_service.balance_slot,
            last_slot_discovery_attempt=self.simulation_service.last_slot_discovery_attempt,
        )

    def simulate_trade(
        self,
        *,
        deposit_amount_with_decimals: int,
        ensure_slots_ready_fn: Callable[[], bool],
        get_slots_fn: Callable[[], tuple[int | None, int | None]],
    ) -> tuple[float, float, float]:
        if not ensure_slots_ready_fn():
            raise RuntimeError("Vault storage slots not discovered. Cannot simulate.")

        supply_slot, balance_slot = get_slots_fn()
        return self.simulation_service.simulate_trade(
            deposit_amount_with_decimals,
            supply_slot=supply_slot,
            balance_slot=balance_slot,
        )
