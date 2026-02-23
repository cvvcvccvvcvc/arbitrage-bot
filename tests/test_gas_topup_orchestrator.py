import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.gas_topup_orchestrator import GasTopUpOrchestrator
from domain.models.gas_topup import GasTopUpExecutionResult


def _exec_result(action: str, reason: str) -> GasTopUpExecutionResult:
    return GasTopUpExecutionResult(
        action=action,
        reason=reason,
        submitted=action != "skip",
        gas_token="BNB",
        buy_submitted=action == "buy_then_withdraw",
        bought_amount=0.03 if action == "buy_then_withdraw" else 0.0,
        withdraw_amount=0.035 if action != "skip" else 0.0,
        raw_buy=None,
        raw_withdraw=None,
    )


def test_run_stops_on_preliminary_sufficient_wallet_gas():
    rpc = SimpleNamespace(get_native_gas_balance=lambda: int(0.01 * 10**18))
    exchange = SimpleNamespace(
        get_price=MagicMock(return_value=300.0),
        get_balance=MagicMock(),
    )
    action_service = SimpleNamespace(execute=MagicMock(return_value=_exec_result("skip", "sufficient_wallet_gas")))
    orchestrator = GasTopUpOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
    )

    result = orchestrator.run(network="BSC")

    action_service.execute.assert_called_once()
    assert action_service.execute.call_args.args[0].reason == "sufficient_wallet_gas"
    exchange.get_balance.assert_not_called()
    assert result.final_plan is None


def test_run_withdraws_when_exchange_has_enough_gas():
    rpc = SimpleNamespace(get_native_gas_balance=lambda: int(0.0001 * 10**18))

    def _get_balance(deposit_or_paired=None, specific_symbol=None):
        if specific_symbol == "BNB":
            return 0.05
        if specific_symbol == "USDT":
            return 0.0
        if specific_symbol == "USDC":
            return 0.0
        return 0.0

    exchange = SimpleNamespace(
        get_price=MagicMock(return_value=300.0),
        get_balance=MagicMock(side_effect=_get_balance),
    )
    action_service = SimpleNamespace(execute=MagicMock(return_value=_exec_result("withdraw_only", "ok")))
    orchestrator = GasTopUpOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
    )

    result = orchestrator.run(network="BSC")

    assert result.final_plan is not None
    assert result.final_plan.action == "withdraw_only"
    assert result.final_plan.reason == "sufficient_exchange_gas"
    action_service.execute.assert_called_once_with(result.final_plan)


def test_run_buys_with_usdt_when_exchange_has_usdt():
    rpc = SimpleNamespace(get_native_gas_balance=lambda: int(0.0001 * 10**18))

    def _get_balance(deposit_or_paired=None, specific_symbol=None):
        if specific_symbol == "BNB":
            return 0.0
        if specific_symbol == "USDT":
            return 20.0
        if specific_symbol == "USDC":
            return 0.0
        return 0.0

    exchange = SimpleNamespace(
        get_price=MagicMock(return_value=300.0),
        get_balance=MagicMock(side_effect=_get_balance),
    )
    action_service = SimpleNamespace(
        execute=MagicMock(return_value=_exec_result("buy_then_withdraw", "ok"))
    )
    orchestrator = GasTopUpOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=action_service,
    )

    result = orchestrator.run(network="BSC")

    assert result.final_plan is not None
    assert result.final_plan.action == "buy_then_withdraw"
    assert result.final_plan.reason == "buy_with_usdt"
    assert result.final_plan.buy_symbol == "BNBUSDT"
    action_service.execute.assert_called_once_with(result.final_plan)
