import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.models.capital_sync import CapitalSyncSnapshot
from domain.planners.capital_sync import (
    plan_capital_sync,
    plan_deposit_token_funding,
)


def test_plan_capital_sync_skips_within_deadband():
    snapshot = CapitalSyncSnapshot(
        target_usd=1000.0,
        wallet_balance_token=950.0,
        deposit_price_usd=1.0,
        deadband_usd=100.0,
        is_stable_deposit_token=True,
    )

    plan = plan_capital_sync(snapshot)

    assert plan.action == "skip"
    assert plan.reason == "within_deadband"


def test_plan_capital_sync_sends_excess_above_target():
    snapshot = CapitalSyncSnapshot(
        target_usd=1000.0,
        wallet_balance_token=1300.0,
        deposit_price_usd=1.0,
        deadband_usd=100.0,
        is_stable_deposit_token=True,
    )

    plan = plan_capital_sync(snapshot)

    assert plan.action == "send_excess"
    assert plan.reason == "above_target"
    assert plan.delta_usd == 300.0


def test_plan_capital_sync_sends_excess_on_deadband_boundary():
    snapshot = CapitalSyncSnapshot(
        target_usd=1000.0,
        wallet_balance_token=1095.0,
        deposit_price_usd=1.0,
        deadband_usd=95.0,
        is_stable_deposit_token=True,
    )

    plan = plan_capital_sync(snapshot)

    assert plan.action == "send_excess"
    assert plan.reason == "above_target"
    assert plan.delta_usd == 95.0


def test_plan_capital_sync_sends_excess_when_target_is_zero():
    snapshot = CapitalSyncSnapshot(
        target_usd=0.0,
        wallet_balance_token=1.0,
        deposit_price_usd=1.0,
        deadband_usd=100.0,
        is_stable_deposit_token=True,
    )

    plan = plan_capital_sync(snapshot)

    assert plan.action == "send_excess"
    assert plan.reason == "above_target"


def test_plan_capital_sync_withdraws_when_wallet_is_below_target():
    snapshot = CapitalSyncSnapshot(
        target_usd=1000.0,
        wallet_balance_token=600.0,
        deposit_price_usd=1.0,
        deadband_usd=100.0,
        is_stable_deposit_token=True,
    )

    plan = plan_capital_sync(snapshot)

    assert plan.action == "withdraw_from_exchange"
    assert plan.reason == "below_target"
    assert plan.delta_usd == -400.0


def test_plan_capital_sync_withdraws_on_deadband_boundary():
    snapshot = CapitalSyncSnapshot(
        target_usd=1000.0,
        wallet_balance_token=905.0,
        deposit_price_usd=1.0,
        deadband_usd=95.0,
        is_stable_deposit_token=True,
    )

    plan = plan_capital_sync(snapshot)

    assert plan.action == "withdraw_from_exchange"
    assert plan.reason == "below_target"
    assert plan.delta_usd == -95.0


def test_plan_deposit_token_funding_skips_when_disabled():
    plan = plan_deposit_token_funding(
        enabled=False,
        target_usd=1500.0,
        wallet_usd=500.0,
        exchange_deposit_usd=0.0,
        deadband_usd=100.0,
    )

    assert plan.action == "skip"
    assert plan.reason == "disabled"
    assert plan.amount_usd == 0.0


def test_plan_deposit_token_funding_skips_when_exchange_covers_deadband():
    plan = plan_deposit_token_funding(
        enabled=True,
        target_usd=1500.0,
        wallet_usd=500.0,
        exchange_deposit_usd=940.0,
        deadband_usd=100.0,
    )

    assert plan.action == "skip"
    assert plan.reason == "exchange_balance_sufficient"
    assert plan.missing_after_exchange_usd == 60.0


def test_plan_deposit_token_funding_buys_missing_amount_after_exchange_balance():
    plan = plan_deposit_token_funding(
        enabled=True,
        target_usd=1500.0,
        wallet_usd=500.0,
        exchange_deposit_usd=250.0,
        deadband_usd=100.0,
    )

    assert plan.action == "buy"
    assert plan.amount_usd == 750.0
    assert plan.missing_after_exchange_usd == 750.0
