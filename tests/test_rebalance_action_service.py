import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.rebalance_action_service import RebalanceActionService
from domain.models.rebalance import RebalancePlan


def _service(resolve_price=None):
    if resolve_price is None:
        resolve_price = MagicMock(return_value=2.5)
    rpc = MagicMock()
    exchange = MagicMock()
    service = RebalanceActionService(
        rpc=rpc,
        exchange=exchange,
        resolve_deposit_token_price_usd_fn=resolve_price,
    )
    return service, rpc, exchange, resolve_price


def test_execute_paired_only_uses_price_when_required():
    service, rpc, exchange, resolve_price = _service()
    rpc.deposit_to_binance.return_value = SimpleNamespace(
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
    rpc.deposit_to_binance.assert_called_once_with(
        deposit_or_paired="paired",
        deposit_token_price_usd=2.5,
    )
    exchange.withdraw_token_from_binance.assert_not_called()
    assert result.submitted is True
    assert result.reason == "paired_rebalanced"
    assert result.paired_sent_amount_token == 12.5


def test_execute_full_rebalance_without_price_uses_none_and_withdraws():
    service, rpc, exchange, resolve_price = _service()
    rpc.deposit_to_binance.return_value = SimpleNamespace(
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
    rpc.deposit_to_binance.assert_called_once_with(
        deposit_or_paired="paired",
        deposit_token_price_usd=None,
    )
    exchange.withdraw_token_from_binance.assert_called_once_with(
        deposit_or_paired="deposit",
        wallet_balance=8.0,
        max_deposit_amnt=100.0,
    )
    assert result.submitted is True
    assert result.reason == "full_rebalanced"
    assert result.paired_sent_amount_token == 8.25


def test_execute_full_rebalance_supports_legacy_withdraw_method():
    rpc = MagicMock()
    rpc.deposit_to_binance.return_value = SimpleNamespace(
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
    rpc.deposit_to_binance.assert_called_once_with(
        deposit_or_paired="paired",
        deposit_token_price_usd=1.0,
    )
    exchange.withdraw_for_rebalance.assert_called_once_with(
        deposit_or_paired="deposit",
        wallet_balance=6.0,
        max_deposit_amnt=90.0,
    )
    assert result.submitted is True
    assert result.paired_sent_amount_token == 4.5
