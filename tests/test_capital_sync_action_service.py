from types import SimpleNamespace
from dataclasses import replace
from unittest.mock import MagicMock

import pytest

from app.services.capital_sync_action_service import CapitalSyncActionService
from app.ports.rpc_models import ExcessDepositTransferExecutionResult
from domain.models.capital_sync import CapitalSyncPlan
from domain.models.exchange import DepositFundingExecutionResult, WithdrawDecision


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


def test_execute_withdraw_uses_plan_and_execute_without_legacy_aliases():
    decision = WithdrawDecision("withdraw", "ok", 400.0, 400.0)
    execute_withdraw = MagicMock(
        return_value={
            "action": "withdraw",
            "reason": "ok",
            "token_amount": 400.0,
            "usd_amount": 400.0,
        }
    )
    exchange = SimpleNamespace(
        plan_policy_sync_withdraw=MagicMock(return_value=decision),
        execute_policy_sync_withdraw=execute_withdraw,
        withdraw_token_for_policy_sync=MagicMock(side_effect=AssertionError("legacy path")),
        withdraw_for_policy_sync=MagicMock(side_effect=AssertionError("combined path")),
    )
    rpc = SimpleNamespace(execute_excess_deposit_transfer=MagicMock())
    service = CapitalSyncActionService(rpc=rpc, exchange=exchange)

    result = service.execute(_plan("withdraw_from_exchange", stable=True))

    assert result.action == "withdraw"
    assert result.submitted is True
    exchange.plan_policy_sync_withdraw.assert_called_once_with(
        deposit_or_paired="deposit",
        wallet_balance=1200.0,
        target_usd=1000.0,
        deadband_usd=100.0,
        min_withdraw_usd=100.0,
    )
    execute_withdraw.assert_called_once_with(
        decision,
        retain_until_destination=False,
    )
    exchange.withdraw_token_for_policy_sync.assert_not_called()
    exchange.withdraw_for_policy_sync.assert_not_called()


def test_withdraw_rejects_invalid_plan_before_any_action():
    exchange = SimpleNamespace(
        plan_policy_sync_withdraw=MagicMock(return_value=None),
        execute_policy_sync_withdraw=MagicMock(),
        fund_deposit_token_for_policy_sync=MagicMock(),
    )
    service = CapitalSyncActionService(rpc=SimpleNamespace(), exchange=exchange)

    with pytest.raises(TypeError, match="must return WithdrawDecision"):
        service.execute(_plan("withdraw_from_exchange"))

    exchange.execute_policy_sync_withdraw.assert_not_called()
    exchange.fund_deposit_token_for_policy_sync.assert_not_called()


def test_missing_withdraw_executor_fails_before_planning_or_funding():
    exchange = SimpleNamespace(
        plan_policy_sync_withdraw=MagicMock(),
        execute_policy_sync_withdraw=None,
        fund_deposit_token_for_policy_sync=MagicMock(),
    )
    service = CapitalSyncActionService(rpc=SimpleNamespace(), exchange=exchange)

    with pytest.raises(TypeError, match="execute_policy_sync_withdraw must be callable"):
        service.execute(_plan("withdraw_from_exchange", stable=False))

    exchange.plan_policy_sync_withdraw.assert_not_called()
    exchange.fund_deposit_token_for_policy_sync.assert_not_called()


@pytest.mark.parametrize("funding_method", [None, MagicMock(return_value=None)])
def test_invalid_funding_contract_does_not_proceed_to_withdraw(funding_method):
    decision = WithdrawDecision("skip", "insufficient_binance_balance", 0.0, 0.0)
    exchange = SimpleNamespace(
        symbol="THEETH",
        deposit_token_name="ETH",
        plan_policy_sync_withdraw=MagicMock(return_value=decision),
        execute_policy_sync_withdraw=MagicMock(),
        fund_deposit_token_for_policy_sync=funding_method,
    )
    service = CapitalSyncActionService(rpc=SimpleNamespace(), exchange=exchange)
    plan = replace(
        _plan("withdraw_from_exchange", stable=False),
        wallet_balance_token=0.0,
        wallet_usd=0.0,
        delta_usd=-1000.0,
    )

    with pytest.raises(TypeError, match="fund_deposit_token_for_policy_sync must"):
        service.execute(plan)

    exchange.execute_policy_sync_withdraw.assert_not_called()
    exchange.plan_policy_sync_withdraw.assert_called_once()


def test_execute_withdraw_funds_selected_deposit_token_before_retrying_withdraw():
    initial_decision = WithdrawDecision(
        action="withdraw",
        reason="ok",
        token_amount=0.25,
        usd_amount=500.0,
    )
    funded_decision = WithdrawDecision(
        action="withdraw",
        reason="ok",
        token_amount=0.85,
        usd_amount=1700.0,
    )
    funding_result = DepositFundingExecutionResult(
        action="buy",
        reason="ok",
        submitted=True,
        token_amount=0.6,
        usd_amount=1200.0,
        quote_asset="USDT",
        raw=None,
    )
    exchange = SimpleNamespace(
        symbol="THEETH",
        deposit_token_name="ETH",
        plan_policy_sync_withdraw=MagicMock(
            side_effect=[initial_decision, funded_decision]
        ),
        execute_policy_sync_withdraw=MagicMock(
            return_value={
                "action": "withdraw",
                "reason": "ok",
                "token_amount": 0.85,
                "usd_amount": 1700.0,
            }
        ),
        fund_deposit_token_for_policy_sync=MagicMock(return_value=funding_result),
    )
    rpc = SimpleNamespace(
        is_wrapped_native_deposit_token=lambda: False,
        execute_excess_deposit_transfer=MagicMock(),
    )
    service = CapitalSyncActionService(rpc=rpc, exchange=exchange)

    result = service.execute(
        CapitalSyncPlan(
            action="withdraw_from_exchange",
            reason="below_target",
            target_usd=1700.0,
            wallet_balance_token=0.0,
            wallet_usd=0.0,
            delta_usd=-1700.0,
            deadband_usd=100.0,
            deposit_price_usd=2000.0,
            is_stable_deposit_token=False,
        )
    )

    exchange.fund_deposit_token_for_policy_sync.assert_called_once_with(
        amount_usd=1200.0
    )
    assert exchange.plan_policy_sync_withdraw.call_count == 2
    exchange.execute_policy_sync_withdraw.assert_called_once_with(
        funded_decision,
        retain_until_destination=False,
    )
    assert result.action == "withdraw"
    assert result.submitted is True


def test_execute_withdraw_does_not_fund_non_selected_symbol():
    initial_decision = WithdrawDecision(
        action="withdraw",
        reason="ok",
        token_amount=0.25,
        usd_amount=500.0,
    )
    exchange = SimpleNamespace(
        symbol="OTHERETH",
        deposit_token_name="ETH",
        plan_policy_sync_withdraw=MagicMock(return_value=initial_decision),
        execute_policy_sync_withdraw=MagicMock(
            return_value={
                "action": "withdraw",
                "reason": "ok",
                "token_amount": 0.25,
                "usd_amount": 500.0,
            }
        ),
        fund_deposit_token_for_policy_sync=MagicMock(),
    )
    rpc = SimpleNamespace(
        is_wrapped_native_deposit_token=lambda: False,
        execute_excess_deposit_transfer=MagicMock(),
    )
    service = CapitalSyncActionService(rpc=rpc, exchange=exchange)

    service.execute(
        CapitalSyncPlan(
            action="withdraw_from_exchange",
            reason="below_target",
            target_usd=1700.0,
            wallet_balance_token=0.0,
            wallet_usd=0.0,
            delta_usd=-1700.0,
            deadband_usd=100.0,
            deposit_price_usd=2000.0,
            is_stable_deposit_token=False,
        )
    )

    exchange.fund_deposit_token_for_policy_sync.assert_not_called()
    exchange.execute_policy_sync_withdraw.assert_called_once_with(
        initial_decision,
        retain_until_destination=False,
    )


def test_execute_withdraw_continues_with_original_decision_when_funding_fails():
    initial_decision = WithdrawDecision(
        action="skip",
        reason="insufficient_binance_balance",
        token_amount=0.0,
        usd_amount=0.0,
    )
    funding_result = DepositFundingExecutionResult(
        action="skip",
        reason="insufficient_quote_balance",
        submitted=False,
        token_amount=0.0,
        usd_amount=0.0,
    )
    exchange = SimpleNamespace(
        symbol="THEBNB",
        deposit_token_name="BNB",
        plan_policy_sync_withdraw=MagicMock(return_value=initial_decision),
        execute_policy_sync_withdraw=MagicMock(
            return_value={
                "action": "skip",
                "reason": "insufficient_binance_balance",
                "token_amount": 0.0,
                "usd_amount": 0.0,
            }
        ),
        fund_deposit_token_for_policy_sync=MagicMock(return_value=funding_result),
    )
    rpc = SimpleNamespace(
        is_wrapped_native_deposit_token=lambda: False,
        execute_excess_deposit_transfer=MagicMock(),
    )
    service = CapitalSyncActionService(rpc=rpc, exchange=exchange)

    result = service.execute(
        CapitalSyncPlan(
            action="withdraw_from_exchange",
            reason="below_target",
            target_usd=1500.0,
            wallet_balance_token=0.0,
            wallet_usd=0.0,
            delta_usd=-1500.0,
            deadband_usd=100.0,
            deposit_price_usd=650.0,
            is_stable_deposit_token=False,
        )
    )

    exchange.fund_deposit_token_for_policy_sync.assert_called_once_with(
        amount_usd=1500.0
    )
    assert exchange.plan_policy_sync_withdraw.call_count == 1
    exchange.execute_policy_sync_withdraw.assert_called_once_with(
        initial_decision,
        retain_until_destination=False,
    )
    assert result.action == "skip"
    assert result.submitted is False
