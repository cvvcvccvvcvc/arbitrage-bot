import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.gas_topup_action_service import GasTopUpActionService
from domain.models.gas_topup import GasTopUpPlan


def test_execute_skip_plan_does_nothing():
    exchange = SimpleNamespace(
        get_balance=MagicMock(),
        withdraw_asset=MagicMock(),
        deal_on_exchange=MagicMock(),
    )
    scheduler = SimpleNamespace(sleep_stepped=MagicMock())
    service = GasTopUpActionService(
        exchange=exchange,
        scheduler=scheduler,
        stop_event=object(),
    )
    plan = GasTopUpPlan(
        action="skip",
        reason="sufficient_wallet_gas",
        gas_token="BNB",
        gas_balance_usdt=2.0,
        threshold_usd=1.5,
        withdraw_share=0.7,
    )

    result = service.execute(plan)

    assert result.submitted is False
    exchange.deal_on_exchange.assert_not_called()
    exchange.withdraw_asset.assert_not_called()
    scheduler.sleep_stepped.assert_not_called()


def test_execute_withdraw_only_withdraws_and_sleeps():
    exchange = SimpleNamespace(
        get_balance=MagicMock(return_value=0.05),
        withdraw_asset=MagicMock(return_value={"id": 1}),
        deal_on_exchange=MagicMock(),
    )
    scheduler = SimpleNamespace(sleep_stepped=MagicMock())
    service = GasTopUpActionService(
        exchange=exchange,
        scheduler=scheduler,
        stop_event=object(),
    )
    plan = GasTopUpPlan(
        action="withdraw_only",
        reason="sufficient_exchange_gas",
        gas_token="BNB",
        gas_balance_usdt=0.2,
        threshold_usd=1.5,
        withdraw_share=0.7,
        withdraw_cap_token=0.02,
    )

    result = service.execute(plan)

    assert result.submitted is True
    assert result.buy_submitted is False
    assert result.withdraw_amount == 0.02
    exchange.deal_on_exchange.assert_not_called()
    exchange.withdraw_asset.assert_called_once_with(coin="BNB", amount=0.02)
    scheduler.sleep_stepped.assert_called_once()


def test_execute_buy_then_withdraw_uses_deal_on_exchange_by_default():
    exchange = SimpleNamespace(
        get_balance=MagicMock(return_value=0.05),
        withdraw_asset=MagicMock(return_value={"id": 2}),
        deal_on_exchange=MagicMock(return_value={"received": 0.03}),
    )
    scheduler = SimpleNamespace(sleep_stepped=MagicMock())
    service = GasTopUpActionService(
        exchange=exchange,
        scheduler=scheduler,
        stop_event=object(),
    )
    plan = GasTopUpPlan(
        action="buy_then_withdraw",
        reason="buy_with_usdt",
        gas_token="BNB",
        gas_balance_usdt=0.0,
        threshold_usd=1.5,
        withdraw_share=0.7,
        buy_symbol="BNBUSDT",
        buy_asset_to_sell="USDT",
        buy_quote_amount_usd=9.0,
    )

    result = service.execute(plan)

    assert result.submitted is True
    assert result.buy_submitted is True
    assert result.bought_amount == 0.03
    assert result.withdraw_amount == 0.021
    exchange.deal_on_exchange.assert_called_once_with(
        symbol="BNBUSDT",
        quantity=9.0,
        asset_to_sell="USDT",
    )
    exchange.withdraw_asset.assert_called_once_with(coin="BNB", amount=0.021)


def test_execute_buy_then_withdraw_prefers_deal_on_binance_alias_when_present():
    deal_on_binance = MagicMock(return_value={"received": 0.03})
    exchange = SimpleNamespace(
        get_balance=MagicMock(return_value=0.05),
        withdraw_asset=MagicMock(return_value={"id": 3}),
        deal_on_binance=deal_on_binance,
        deal_on_exchange=MagicMock(),
    )
    scheduler = SimpleNamespace(sleep_stepped=MagicMock())
    service = GasTopUpActionService(
        exchange=exchange,
        scheduler=scheduler,
        stop_event=object(),
    )
    plan = GasTopUpPlan(
        action="buy_then_withdraw",
        reason="buy_with_usdc",
        gas_token="BNB",
        gas_balance_usdt=0.0,
        threshold_usd=1.5,
        withdraw_share=0.7,
        buy_symbol="BNBUSDC",
        buy_asset_to_sell="USDC",
        buy_quote_amount_usd=9.0,
    )

    service.execute(plan)

    deal_on_binance.assert_called_once_with(
        symbol="BNBUSDC",
        quantity=9.0,
        asset_to_sell="USDC",
    )
    exchange.deal_on_exchange.assert_not_called()


def test_execute_returns_not_submitted_when_withdraw_fails():
    exchange = SimpleNamespace(
        get_balance=MagicMock(return_value=0.05),
        withdraw_asset=MagicMock(side_effect=RuntimeError("insufficient balance")),
        deal_on_exchange=MagicMock(),
    )
    scheduler = SimpleNamespace(sleep_stepped=MagicMock())
    service = GasTopUpActionService(
        exchange=exchange,
        scheduler=scheduler,
        stop_event=object(),
    )
    plan = GasTopUpPlan(
        action="withdraw_only",
        reason="sufficient_exchange_gas",
        gas_token="BNB",
        gas_balance_usdt=0.2,
        threshold_usd=1.5,
        withdraw_share=0.7,
        withdraw_cap_token=0.02,
    )

    result = service.execute(plan)

    assert result.submitted is False
    assert result.reason.startswith("withdraw_failed:")
    assert result.withdraw_amount == 0.02
    scheduler.sleep_stepped.assert_not_called()
