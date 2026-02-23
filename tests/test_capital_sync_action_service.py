import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.capital_sync_action_service import CapitalSyncActionService
from app.ports.rpc_models import ExcessDepositTransferExecutionResult
from domain.models.capital_sync import CapitalSyncPlan


def _plan(action: str, *, stable: bool = True) -> CapitalSyncPlan:
    return CapitalSyncPlan(
        action=action,
        reason="test",
        target_usd=1000.0,
        wallet_balance_token=1200.0,
        wallet_usd=1200.0,
        delta_usd=200.0,
        deadband_usd=100.0,
        deposit_price_usd=2.0,
        is_stable_deposit_token=stable,
        flush_tail_below_threshold=True,
    )


def test_execute_skip_plan_does_nothing():
    rpc = SimpleNamespace(execute_excess_deposit_transfer=MagicMock())
    exchange = SimpleNamespace(withdraw_for_policy_sync=MagicMock())
    service = CapitalSyncActionService(rpc=rpc, exchange=exchange)

    result = service.execute(_plan("skip"))

    assert result.action == "skip"
    assert result.submitted is False
    rpc.execute_excess_deposit_transfer.assert_not_called()
    exchange.withdraw_for_policy_sync.assert_not_called()


def test_execute_send_excess_uses_none_price_for_stable_token():
    transfer_result = ExcessDepositTransferExecutionResult(
        action="send",
        reason="ok",
        submitted=True,
        amount_with_decimals=200000000,
        sent_usd=200.0,
        wallet_usd=1200.0,
        effective_max_usd=1000.0,
        threshold_usd=100.0,
        token_price_usd=1.0,
    )
    rpc = SimpleNamespace(
        execute_excess_deposit_transfer=MagicMock(return_value=transfer_result)
    )
    exchange = SimpleNamespace(withdraw_for_policy_sync=MagicMock())
    service = CapitalSyncActionService(rpc=rpc, exchange=exchange)

    result = service.execute(_plan("send_excess", stable=True))

    assert result.action == "send"
    assert result.submitted is True
    rpc.execute_excess_deposit_transfer.assert_called_once_with(
        max_deposit_amnt=1000.0,
        deposit_token_price_usd=None,
        threshold_usd=100.0,
        flush_tail_below_threshold=True,
    )


def test_execute_send_excess_uses_price_for_non_stable_token():
    transfer_result = ExcessDepositTransferExecutionResult(
        action="send",
        reason="ok",
        submitted=True,
        amount_with_decimals=100000000000000000,
        sent_usd=200.0,
        wallet_usd=1200.0,
        effective_max_usd=1000.0,
        threshold_usd=100.0,
        token_price_usd=2.0,
    )
    rpc = SimpleNamespace(
        execute_excess_deposit_transfer=MagicMock(return_value=transfer_result)
    )
    exchange = SimpleNamespace(withdraw_for_policy_sync=MagicMock())
    service = CapitalSyncActionService(rpc=rpc, exchange=exchange)

    service.execute(_plan("send_excess", stable=False))

    rpc.execute_excess_deposit_transfer.assert_called_once_with(
        max_deposit_amnt=1000.0,
        deposit_token_price_usd=2.0,
        threshold_usd=100.0,
        flush_tail_below_threshold=True,
    )


def test_execute_withdraw_from_exchange_uses_legacy_alias_when_available():
    withdraw_alias = MagicMock(
        return_value={
            "action": "withdraw",
            "reason": "ok",
            "token_amount": 400.0,
            "usd_amount": 400.0,
        }
    )
    exchange = SimpleNamespace(
        withdraw_token_for_policy_sync=withdraw_alias,
        withdraw_for_policy_sync=MagicMock(),
    )
    rpc = SimpleNamespace(execute_excess_deposit_transfer=MagicMock())
    service = CapitalSyncActionService(rpc=rpc, exchange=exchange)

    result = service.execute(_plan("withdraw_from_exchange", stable=True))

    assert result.action == "withdraw"
    assert result.submitted is True
    withdraw_alias.assert_called_once_with(
        deposit_or_paired="deposit",
        wallet_balance=1200.0,
        target_usd=1000.0,
        deadband_usd=100.0,
        min_withdraw_usd=100.0,
    )
    exchange.withdraw_for_policy_sync.assert_not_called()

