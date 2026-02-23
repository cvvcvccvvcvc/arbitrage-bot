import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.spot_hedge_orchestrator import SpotHedgeOrchestrator


def test_run_skip_symbol_executes_skip_plan():
    rpc = SimpleNamespace(
        get_balance=MagicMock(),
        paired_token_decimals=18,
        get_secondary_paired_balance=MagicMock(),
        paired_token_name="THE",
    )
    exchange = SimpleNamespace(symbol="THEUSDC")
    action_service = SimpleNamespace(
        execute=MagicMock(return_value=SimpleNamespace(reason="skip_for_symbol", state="ok"))
    )
    orchestrator = SpotHedgeOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
    )

    state = orchestrator.run(symbol="THEUSDC")

    assert state == "ok"
    action_service.execute.assert_called_once()
    plan = action_service.execute.call_args.args[0]
    assert plan.action == "skip"
    rpc.get_balance.assert_not_called()


def test_run_builds_hedge_plan_with_secondary_wallet_for_the_pairs():
    rpc = SimpleNamespace(
        get_balance=MagicMock(return_value=100 * 10**18),
        paired_token_decimals=18,
        get_secondary_paired_balance=MagicMock(return_value=25 * 10**18),
        paired_token_name="THE",
    )
    exchange = SimpleNamespace(symbol="THEUSDC")
    action_service = SimpleNamespace(
        execute=MagicMock(return_value=SimpleNamespace(reason="ok", state="ok"))
    )
    orchestrator = SpotHedgeOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
    )

    state = orchestrator.run(symbol="AVNTUSDC")

    assert state == "ok"
    action_service.execute.assert_called_once()
    plan = action_service.execute.call_args.args[0]
    assert plan.action == "hedge"
    assert plan.wallet_paired_balance == 125.0


def test_run_builds_hedge_plan_without_secondary_for_non_the_pairs():
    rpc = SimpleNamespace(
        get_balance=MagicMock(return_value=100 * 10**18),
        paired_token_decimals=18,
        get_secondary_paired_balance=MagicMock(return_value=25 * 10**18),
        paired_token_name="AVNT",
    )
    exchange = SimpleNamespace(symbol="AVNTUSDC")
    action_service = SimpleNamespace(
        execute=MagicMock(return_value=SimpleNamespace(reason="ok", state="ok"))
    )
    orchestrator = SpotHedgeOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
    )

    state = orchestrator.run(symbol="AVNTUSDC")

    assert state == "ok"
    plan = action_service.execute.call_args.args[0]
    assert plan.action == "hedge"
    assert plan.wallet_paired_balance == 100.0
