import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.chain.evm.rpc_simulation_service import RpcSimulationService


def _make_rpc_for_simulation(*, t0_deposit=True):
    rpc = SimpleNamespace()
    rpc.MY_ADDRESS = "0x" + "11" * 20
    rpc.vault_address = "0x" + "22" * 20
    rpc.t0_deposit = t0_deposit
    rpc.deposit_token_decimals = 0
    rpc.paired_token_decimals = 0

    vault_functions = MagicMock()
    vault_contract = SimpleNamespace(functions=vault_functions)

    # simulate deposit() -> shares
    deposit_call = MagicMock()
    deposit_call.call.return_value = 1000
    vault_functions.deposit.return_value = deposit_call

    # total supply before simulation
    total_supply_call = MagicMock()
    total_supply_call.call.return_value = 5000
    vault_functions.totalSupply.return_value = total_supply_call

    # simulate withdraw(shares) -> amount0, amount1
    withdraw_call = MagicMock()
    if t0_deposit:
        withdraw_call.call.return_value = (900, 100)
    else:
        withdraw_call.call.return_value = (100, 900)
    vault_functions.withdraw.return_value = withdraw_call

    rpc.vault_contract = vault_contract
    return rpc


def test_simulate_trade_requires_discovered_slots():
    rpc = _make_rpc_for_simulation()
    service = RpcSimulationService(rpc=rpc)

    with pytest.raises(RuntimeError, match="slots not discovered"):
        service.simulate_trade(1000, supply_slot=None, balance_slot=None)


def test_simulate_trade_returns_expected_components_t0_deposit():
    rpc = _make_rpc_for_simulation(t0_deposit=True)
    service = RpcSimulationService(rpc=rpc)

    realized_price, deposit_returned_h, paired_returned_h = service.simulate_trade(
        1000,
        supply_slot=2,
        balance_slot=0,
    )

    assert realized_price == pytest.approx(1.0)
    assert deposit_returned_h == pytest.approx(900.0)
    assert paired_returned_h == pytest.approx(100.0)


def test_simulate_trade_returns_expected_components_t1_deposit():
    rpc = _make_rpc_for_simulation(t0_deposit=False)
    service = RpcSimulationService(rpc=rpc)

    realized_price, deposit_returned_h, paired_returned_h = service.simulate_trade(
        1000,
        supply_slot=2,
        balance_slot=0,
    )

    assert realized_price == pytest.approx(1.0)
    assert deposit_returned_h == pytest.approx(900.0)
    assert paired_returned_h == pytest.approx(100.0)
