from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.rebalance_action_service import RebalanceActionService
from domain.models.rebalance import RebalancePlan


def _service(resolve_price=None):
    if resolve_price is None:
        resolve_price = MagicMock(return_value=2.5)
    rpc = MagicMock()
    rpc.is_wrapped_native_deposit_token.return_value = False
    rpc.is_wrapped_native_paired_token.return_value = False
    exchange = MagicMock()
    service = RebalanceActionService(
        rpc=rpc,
        exchange=exchange,
        resolve_deposit_token_price_usd_fn=resolve_price,
    )
    return service, rpc, exchange, resolve_price


def test_missing_withdraw_method_fails_before_wallet_transfer():
    rpc = SimpleNamespace(execute_deposit_to_binance=MagicMock())
    exchange = SimpleNamespace(withdraw_for_rebalance=None)
    resolve_price = MagicMock()
    service = RebalanceActionService(
        rpc=rpc,
        exchange=exchange,
        resolve_deposit_token_price_usd_fn=resolve_price,
    )
    plan = RebalancePlan("paired_and_deposit", "run", True, 0.0, 1000.0)

    with pytest.raises(TypeError, match="withdraw_for_rebalance must be callable"):
        service.execute(plan)

    rpc.execute_deposit_to_binance.assert_not_called()
    resolve_price.assert_not_called()


def test_execute_paired_only_uses_price_when_required():
    service, rpc, exchange, resolve_price = _service()
    rpc.execute_deposit_to_binance.return_value = SimpleNamespace(
        submitted=True,
        amount_token=12.5,
    )
    plan = RebalancePlan(
        action="paired_only",
        reason="run",
        requires_deposit_price_usd=True,
        wallet_balance_token=10.0,
        max_deposit_amnt=100.0,
    )

    result = service.execute(plan)

    resolve_price.assert_called_once()
    rpc.execute_deposit_to_binance.assert_called_once_with(
        deposit_or_paired="paired",
        deposit_token_price_usd=2.5,
    )
    exchange.withdraw_for_rebalance.assert_not_called()
    assert result.submitted is True
    assert result.reason == "paired_rebalanced"
    assert result.paired_sent_amount_token == 12.5


def test_execute_full_rebalance_without_price_uses_none_and_withdraws():
    service, rpc, exchange, resolve_price = _service()
    rpc.execute_deposit_to_binance.return_value = SimpleNamespace(
        submitted=True,
        amount_token=8.25,
    )
    plan = RebalancePlan(
        action="paired_and_deposit",
        reason="run",
        requires_deposit_price_usd=False,
        wallet_balance_token=8.0,
        max_deposit_amnt=100.0,
    )

    result = service.execute(plan)

    resolve_price.assert_not_called()
    rpc.execute_deposit_to_binance.assert_called_once_with(
        deposit_or_paired="paired",
        deposit_token_price_usd=None,
    )
    exchange.withdraw_for_rebalance.assert_called_once_with(
        deposit_or_paired="deposit",
        wallet_balance=8.0,
        max_deposit_amnt=100.0,
        retain_until_destination=False,
    )
    assert result.submitted is True
    assert result.reason == "full_rebalanced"
    assert result.paired_sent_amount_token == 8.25


def test_execute_full_rebalance_uses_canonical_withdraw_method():
    rpc = MagicMock()
    rpc.is_wrapped_native_deposit_token.return_value = False
    rpc.is_wrapped_native_paired_token.return_value = False
    rpc.execute_deposit_to_binance.return_value = SimpleNamespace(
        submitted=True,
        amount_token=4.5,
    )
    exchange = SimpleNamespace(withdraw_for_rebalance=MagicMock())
    resolve_price = MagicMock(return_value=1.0)
    service = RebalanceActionService(
        rpc=rpc,
        exchange=exchange,
        resolve_deposit_token_price_usd_fn=resolve_price,
    )
    plan = RebalancePlan(
        action="paired_and_deposit",
        reason="run",
        requires_deposit_price_usd=True,
        wallet_balance_token=6.0,
        max_deposit_amnt=90.0,
    )

    result = service.execute(plan)

    resolve_price.assert_called_once()
    rpc.execute_deposit_to_binance.assert_called_once_with(
        deposit_or_paired="paired",
        deposit_token_price_usd=1.0,
    )
    exchange.withdraw_for_rebalance.assert_called_once_with(
        deposit_or_paired="deposit",
        wallet_balance=6.0,
        max_deposit_amnt=90.0,
        retain_until_destination=False,
    )
    assert result.submitted is True
    assert result.paired_sent_amount_token == 4.5


def test_wrapped_native_paired_transfer_uses_exchange_price_without_rpc_price_call():
    service, rpc, exchange, _ = _service()
    rpc.is_wrapped_native_paired_token.return_value = True
    rpc.execute_deposit_to_binance.return_value = SimpleNamespace(
        submitted=True,
        amount_token=100.0,
    )
    exchange.get_price.return_value = 0.03

    service.execute(RebalancePlan("paired_only", "run", False, 0.0, 1000.0))

    rpc.execute_deposit_to_binance.assert_called_once_with(
        deposit_or_paired="paired",
        deposit_token_price_usd=None,
        paired_token_price_in_deposit=0.03,
    )
