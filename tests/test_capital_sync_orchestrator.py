import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.capital_sync_orchestrator import CapitalSyncOrchestrator


def test_run_builds_send_excess_plan_and_executes_action():
    rpc = SimpleNamespace(
        deposit_token_decimals=6,
        get_balance=MagicMock(return_value=1200 * 10**6),
    )
    exchange = SimpleNamespace(
        deposit_token_name="USDC",
    )
    action_service = SimpleNamespace(
        execute=MagicMock(
            return_value=SimpleNamespace(
                action="send",
                reason="ok",
                token_amount=200.0,
                usd_amount=200.0,
            )
        )
    )
    orchestrator = CapitalSyncOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
        resolve_deposit_token_price_usd_fn=lambda: 1.0,
        get_target_usd_fn=lambda: 1000.0,
        is_stable_token_fn=lambda token: token == "USDC",
        deadband_usd=100.0,
    )

    result = orchestrator.run()

    action_service.execute.assert_called_once()
    plan = action_service.execute.call_args.args[0]
    assert plan.action == "send_excess"
    assert plan.target_usd == 1000.0
    assert plan.wallet_balance_token == 1200.0
    assert plan.is_stable_deposit_token is True
    assert result.action == "send"


def test_run_builds_withdraw_plan_for_wallet_below_target():
    rpc = SimpleNamespace(
        deposit_token_decimals=18,
        get_balance=MagicMock(return_value=int(0.2 * 10**18)),
    )
    exchange = SimpleNamespace(
        deposit_token_name="ETH",
    )
    action_service = SimpleNamespace(
        execute=MagicMock(
            return_value=SimpleNamespace(
                action="withdraw",
                reason="ok",
                token_amount=0.4,
                usd_amount=800.0,
            )
        )
    )
    orchestrator = CapitalSyncOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
        resolve_deposit_token_price_usd_fn=lambda: 2000.0,
        get_target_usd_fn=lambda: 1200.0,
        is_stable_token_fn=lambda token: token in {"USDT", "USDC"},
        deadband_usd=100.0,
    )

    result = orchestrator.run()

    plan = action_service.execute.call_args.args[0]
    assert plan.action == "withdraw_from_exchange"
    assert plan.is_stable_deposit_token is False
    assert plan.deposit_price_usd == 2000.0
    assert result.action == "withdraw"


def test_run_builds_skip_plan_within_deadband():
    rpc = SimpleNamespace(
        deposit_token_decimals=6,
        get_balance=MagicMock(return_value=950 * 10**6),
    )
    exchange = SimpleNamespace(
        deposit_token_name="USDT",
    )
    action_service = SimpleNamespace(
        execute=MagicMock(
            return_value=SimpleNamespace(
                action="skip",
                reason="within_deadband",
                token_amount=0.0,
                usd_amount=0.0,
            )
        )
    )
    orchestrator = CapitalSyncOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
        resolve_deposit_token_price_usd_fn=lambda: 1.0,
        get_target_usd_fn=lambda: 1000.0,
        is_stable_token_fn=lambda token: token in {"USDT", "USDC"},
        deadband_usd=100.0,
    )

    result = orchestrator.run()

    plan = action_service.execute.call_args.args[0]
    assert plan.action == "skip"
    assert plan.reason == "within_deadband"
    assert result.action == "skip"
