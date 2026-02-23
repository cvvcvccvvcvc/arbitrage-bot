import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.reserve_state_orchestrator import ReserveStateOrchestrator


def _exchange(
    *,
    paired_balance: float,
    paired_price: float,
):
    return SimpleNamespace(
        deposit_token_name="USDC",
        paired_token_name="THE",
        get_balance=MagicMock(
            side_effect=lambda deposit_or_paired, **kwargs: (
                100.0 if deposit_or_paired == "deposit" else paired_balance
            )
        ),
        get_price=MagicMock(return_value=paired_price),
    )


def _rpc(*, wallet_deposit_with_decimals: int):
    return SimpleNamespace(
        deposit_token_decimals=18,
        get_balance=MagicMock(
            side_effect=lambda asset: wallet_deposit_with_decimals if asset == "deposit" else 0
        ),
    )


def test_run_returns_ok_when_reserves_are_good():
    rpc = _rpc(wallet_deposit_with_decimals=100 * 10**18)
    exchange = _exchange(paired_balance=20.0, paired_price=1.0)
    reserve_action = SimpleNamespace(execute=MagicMock())
    orchestrator = ReserveStateOrchestrator(
        rpc=rpc,
        exchange=exchange,
        reserve_recovery_action_service=reserve_action,
        min_deposit_wallet_to_rebalance=10.0,
        min_paired_pct_binance=0.1,
    )

    state = orchestrator.run()

    assert state == "ok"
    reserve_action.execute.assert_not_called()


def test_run_calls_action_service_when_reserves_are_bad():
    rpc = _rpc(wallet_deposit_with_decimals=100 * 10**18)
    exchange = _exchange(paired_balance=1.0, paired_price=1.0)
    reserve_action = SimpleNamespace(
        execute=MagicMock(return_value=SimpleNamespace(reason="ok", state=False))
    )
    orchestrator = ReserveStateOrchestrator(
        rpc=rpc,
        exchange=exchange,
        reserve_recovery_action_service=reserve_action,
        min_deposit_wallet_to_rebalance=10.0,
        min_paired_pct_binance=0.1,
    )

    state = orchestrator.run()

    assert state is False
    reserve_action.execute.assert_called_once()
    plan = reserve_action.execute.call_args.args[0]
    assert plan.action == "rebalance"
    assert plan.reason == "reserves_bad"


def test_run_propagates_ok_state_when_rebalance_submitted():
    rpc = _rpc(wallet_deposit_with_decimals=5 * 10**18)
    exchange = _exchange(paired_balance=1.0, paired_price=1.0)
    reserve_action = SimpleNamespace(
        execute=MagicMock(return_value=SimpleNamespace(reason="ok", state="ok"))
    )
    orchestrator = ReserveStateOrchestrator(
        rpc=rpc,
        exchange=exchange,
        reserve_recovery_action_service=reserve_action,
        min_deposit_wallet_to_rebalance=10.0,
        min_paired_pct_binance=0.1,
    )

    state = orchestrator.run()

    assert state == "ok"
    reserve_action.execute.assert_called_once()
