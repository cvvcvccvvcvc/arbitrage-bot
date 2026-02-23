import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.vault_simulation_orchestrator import VaultSimulationOrchestrator


def test_discover_slots_uses_base_units_and_returns_state():
    simulation_service = SimpleNamespace(
        discover_vault_slots=MagicMock(),
        supply_slot=2,
        balance_slot=0,
        last_slot_discovery_attempt=123.0,
    )
    orchestrator = VaultSimulationOrchestrator(simulation_service=simulation_service)

    to_base_units = MagicMock(return_value=10**16)
    state = orchestrator.discover_slots(
        test_deposit_token_amount=0.01,
        deposit_token_decimals=18,
        to_base_units_fn=to_base_units,
    )

    to_base_units.assert_called_once_with(0.01, 18)
    simulation_service.discover_vault_slots.assert_called_once_with(
        test_deposit_amount_with_decimals=10**16
    )
    assert state.supply_slot == 2
    assert state.balance_slot == 0
    assert state.last_slot_discovery_attempt == 123.0


def test_simulate_trade_raises_when_slots_not_ready():
    simulation_service = SimpleNamespace(simulate_trade=MagicMock())
    orchestrator = VaultSimulationOrchestrator(simulation_service=simulation_service)

    with pytest.raises(RuntimeError):
        orchestrator.simulate_trade(
            deposit_amount_with_decimals=1000,
            ensure_slots_ready_fn=lambda: False,
            get_slots_fn=lambda: (None, None),
        )

    simulation_service.simulate_trade.assert_not_called()


def test_simulate_trade_delegates_to_simulation_service_with_slots():
    simulation_service = SimpleNamespace(
        simulate_trade=MagicMock(return_value=(1.0, 0.9, 0.1))
    )
    orchestrator = VaultSimulationOrchestrator(simulation_service=simulation_service)

    result = orchestrator.simulate_trade(
        deposit_amount_with_decimals=1000,
        ensure_slots_ready_fn=lambda: True,
        get_slots_fn=lambda: (2, 0),
    )

    assert result == (1.0, 0.9, 0.1)
    simulation_service.simulate_trade.assert_called_once_with(
        1000,
        supply_slot=2,
        balance_slot=0,
    )
