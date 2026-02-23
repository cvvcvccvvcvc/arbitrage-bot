import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.lp_unwind_orchestrator import LpUnwindOrchestrator


def _rpc(*, lp_balance_with_decimals: int):
    return SimpleNamespace(
        lp_token_decimals=18,
        paired_token_decimals=18,
        get_balance=MagicMock(
            side_effect=lambda deposit_or_paired=None, **kwargs: (
                lp_balance_with_decimals if deposit_or_paired == "lp" else 0
            )
        ),
    )


def test_run_returns_true_without_action_when_balance_below_minimum():
    rpc = _rpc(lp_balance_with_decimals=0)
    exchange = SimpleNamespace(paired_token_name="THE")
    action_service = SimpleNamespace(execute=MagicMock())
    orchestrator = LpUnwindOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
        min_lp_balance_with_decimals=0.01,
    )

    result = orchestrator.run()

    assert result is True
    action_service.execute.assert_not_called()


def test_run_executes_action_when_lp_balance_exists():
    rpc = _rpc(lp_balance_with_decimals=1 * 10**18)
    exchange = SimpleNamespace(paired_token_name="THE")
    action_service = SimpleNamespace(
        execute=MagicMock(
            return_value=SimpleNamespace(
                reason="ok",
                submitted=True,
                paired_returned_with_decimals=5 * 10**18,
            )
        )
    )
    orchestrator = LpUnwindOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
        min_lp_balance_with_decimals=0.01,
    )

    result = orchestrator.run()

    assert result is True
    action_service.execute.assert_called_once()
    plan = action_service.execute.call_args.args[0]
    assert plan.action == "withdraw_and_sell"
    assert plan.lp_balance_with_decimals == 1 * 10**18


def test_run_returns_false_when_action_not_submitted():
    rpc = _rpc(lp_balance_with_decimals=1 * 10**18)
    exchange = SimpleNamespace(paired_token_name="THE")
    action_service = SimpleNamespace(
        execute=MagicMock(
            return_value=SimpleNamespace(
                reason="withdraw_failed:rpc down",
                submitted=False,
                paired_returned_with_decimals=0,
            )
        )
    )
    orchestrator = LpUnwindOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
        min_lp_balance_with_decimals=0.01,
    )

    result = orchestrator.run()

    assert result is False
    action_service.execute.assert_called_once()
