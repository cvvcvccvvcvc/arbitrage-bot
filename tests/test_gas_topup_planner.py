import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.models.gas_topup import GasTopUpSnapshot
from domain.planners.gas_topup import plan_gas_top_up, resolve_gas_token


def test_resolve_gas_token_disables_sonic_and_defaults_to_eth():
    assert resolve_gas_token("SONIC") is None
    assert resolve_gas_token("BSC") == "BNB"
    assert resolve_gas_token("ETHEREUM") == "ETH"


def test_plan_gas_top_up_skips_when_network_is_disabled():
    snapshot = GasTopUpSnapshot(
        network="SONIC",
        gas_token=None,
        wallet_gas_balance=0.0,
        gas_token_price_usdt=1.0,
        exchange_gas_balance=0.0,
        exchange_usdt_balance=0.0,
        exchange_usdc_balance=0.0,
    )

    plan = plan_gas_top_up(snapshot)

    assert plan.action == "skip"
    assert plan.reason == "unsupported_network_or_disabled"


def test_plan_gas_top_up_skips_when_wallet_gas_is_sufficient():
    snapshot = GasTopUpSnapshot(
        network="BSC",
        gas_token="BNB",
        wallet_gas_balance=0.01,
        gas_token_price_usdt=300.0,
        exchange_gas_balance=0.0,
        exchange_usdt_balance=0.0,
        exchange_usdc_balance=0.0,
    )

    plan = plan_gas_top_up(snapshot)

    assert plan.action == "skip"
    assert plan.reason == "sufficient_wallet_gas"
    assert plan.gas_balance_usdt == 3.0


def test_plan_gas_top_up_prefers_withdraw_when_exchange_has_enough_gas():
    snapshot = GasTopUpSnapshot(
        network="BSC",
        gas_token="BNB",
        wallet_gas_balance=0.0001,
        gas_token_price_usdt=300.0,
        exchange_gas_balance=0.05,
        exchange_usdt_balance=0.0,
        exchange_usdc_balance=0.0,
    )

    plan = plan_gas_top_up(snapshot)

    assert plan.action == "withdraw_only"
    assert plan.reason == "sufficient_exchange_gas"
    assert plan.withdraw_cap_token == pytest.approx(0.0285)


def test_plan_gas_top_up_uses_usdt_before_usdc():
    snapshot = GasTopUpSnapshot(
        network="BSC",
        gas_token="BNB",
        wallet_gas_balance=0.0,
        gas_token_price_usdt=300.0,
        exchange_gas_balance=0.0,
        exchange_usdt_balance=20.0,
        exchange_usdc_balance=20.0,
    )

    plan = plan_gas_top_up(snapshot)

    assert plan.action == "buy_then_withdraw"
    assert plan.reason == "buy_with_usdt"
    assert plan.buy_symbol == "BNBUSDT"
    assert plan.buy_asset_to_sell == "USDT"
    assert plan.buy_quote_amount_usd == 9.0


def test_plan_gas_top_up_falls_back_to_usdc_when_usdt_is_not_enough():
    snapshot = GasTopUpSnapshot(
        network="ETH",
        gas_token="ETH",
        wallet_gas_balance=0.0,
        gas_token_price_usdt=3000.0,
        exchange_gas_balance=0.0,
        exchange_usdt_balance=1.0,
        exchange_usdc_balance=20.0,
    )

    plan = plan_gas_top_up(snapshot)

    assert plan.action == "buy_then_withdraw"
    assert plan.reason == "buy_with_usdc"
    assert plan.buy_symbol == "ETHUSDC"
    assert plan.buy_asset_to_sell == "USDC"


def test_plan_gas_top_up_skips_when_no_exchange_usd_balance():
    snapshot = GasTopUpSnapshot(
        network="BSC",
        gas_token="BNB",
        wallet_gas_balance=0.0,
        gas_token_price_usdt=300.0,
        exchange_gas_balance=0.0,
        exchange_usdt_balance=1.0,
        exchange_usdc_balance=2.0,
    )

    plan = plan_gas_top_up(snapshot)

    assert plan.action == "skip"
    assert plan.reason == "insufficient_exchange_usd"
