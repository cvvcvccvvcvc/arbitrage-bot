import os
import sys
from decimal import Decimal

import pytest

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.exchange.binance.planner import (
    build_market_order_request,
    plan_market_sell_route,
    plan_spot_hedge_sell,
    plan_withdraw_for_rebalance,
    plan_withdraw_for_policy_sync,
)
from domain.models.exchange import SymbolMeta


def test_build_market_order_request_sell_base_rounds_and_floors():
    meta = SymbolMeta(
        symbol="THEUSDC",
        base_asset="THE",
        quote_asset="USDC",
        step_size=Decimal("0.001"),
        quote_precision=8,
    )

    request = build_market_order_request(
        symbol_meta=meta,
        amount_to_sell=Decimal("1.234567899"),
        asset_to_sell="THE",
    )

    assert request.side == "SELL"
    assert request.quantity == "1.234"
    assert request.quote_order_qty is None
    assert request.sold_asset == "THE"
    assert request.received_asset == "USDC"


def test_build_market_order_request_buy_quote_uses_quote_order_qty():
    meta = SymbolMeta(
        symbol="THEUSDC",
        base_asset="THE",
        quote_asset="USDC",
        step_size=Decimal("0.001"),
        quote_precision=8,
    )

    request = build_market_order_request(
        symbol_meta=meta,
        amount_to_sell=Decimal("12.345678919"),
        asset_to_sell="USDC",
    )

    assert request.side == "BUY"
    assert request.quantity is None
    assert request.quote_order_qty == "12.34567891"
    assert request.sold_asset == "USDC"
    assert request.received_asset == "THE"


def test_build_market_order_request_rejects_unknown_asset():
    meta = SymbolMeta(
        symbol="THEUSDC",
        base_asset="THE",
        quote_asset="USDC",
        step_size=Decimal("0.001"),
        quote_precision=8,
    )

    with pytest.raises(ValueError):
        build_market_order_request(
            symbol_meta=meta,
            amount_to_sell=Decimal("1.0"),
            asset_to_sell="BNB",
        )


def test_plan_withdraw_for_policy_sync_withdraw_full_target_when_enough_balance():
    result = plan_withdraw_for_policy_sync(
        wallet_balance=0.0,
        target_usd=1700.0,
        binance_balance=2000.0,
        price_usd=1.0,
        deadband_usd=100.0,
        min_withdraw_usd=100.0,
    )

    assert result.action == "withdraw"
    assert result.reason == "ok"
    assert result.token_amount == pytest.approx(1700.0)
    assert result.usd_amount == pytest.approx(1700.0)


def test_plan_withdraw_for_policy_sync_partial_when_binance_balance_is_low():
    result = plan_withdraw_for_policy_sync(
        wallet_balance=0.0,
        target_usd=1700.0,
        binance_balance=500.0,
        price_usd=1.0,
        deadband_usd=100.0,
        min_withdraw_usd=100.0,
    )

    assert result.action == "withdraw"
    assert result.reason == "ok"
    assert result.token_amount == pytest.approx(500.0)
    assert result.usd_amount == pytest.approx(500.0)


def test_plan_withdraw_for_policy_sync_flushes_exchange_tail_below_deadband():
    result = plan_withdraw_for_policy_sync(
        wallet_balance=400.0,
        target_usd=1000.0,
        binance_balance=700.0,
        price_usd=1.0,
        deadband_usd=500.0,
        min_withdraw_usd=500.0,
    )

    assert result.action == "withdraw"
    assert result.reason == "ok"
    assert result.token_amount == pytest.approx(699.999999)
    assert result.usd_amount == pytest.approx(699.999999)
    assert result.token_amount < 700.0


def test_plan_withdraw_for_policy_sync_keeps_exchange_tail_above_deadband():
    result = plan_withdraw_for_policy_sync(
        wallet_balance=0.0,
        target_usd=1000.0,
        binance_balance=2000.0,
        price_usd=1.0,
        deadband_usd=500.0,
        min_withdraw_usd=500.0,
    )

    assert result.action == "withdraw"
    assert result.reason == "ok"
    assert result.token_amount == pytest.approx(1000.0)
    assert result.usd_amount == pytest.approx(1000.0)


def test_plan_withdraw_for_policy_sync_converts_target_for_non_stablecoin_price():
    result = plan_withdraw_for_policy_sync(
        wallet_balance=10.0,
        target_usd=1700.0,
        binance_balance=2000.0,
        price_usd=2.0,
        deadband_usd=100.0,
        min_withdraw_usd=100.0,
    )

    # Effective target in token = 850; need = 840
    assert result.action == "withdraw"
    assert result.token_amount == pytest.approx(840.0)
    assert result.usd_amount == pytest.approx(1680.0)


def test_plan_withdraw_for_policy_sync_flushes_non_stablecoin_tail_below_deadband():
    result = plan_withdraw_for_policy_sync(
        wallet_balance=0.4,
        target_usd=1500.0,
        binance_balance=0.45,
        price_usd=2000.0,
        deadband_usd=500.0,
        min_withdraw_usd=500.0,
    )

    assert result.action == "withdraw"
    assert result.reason == "ok"
    assert result.token_amount == pytest.approx(0.449999)
    assert result.usd_amount == pytest.approx(899.998)
    assert result.token_amount < 0.45


def test_plan_withdraw_for_policy_sync_skips_below_deadband():
    result = plan_withdraw_for_policy_sync(
        wallet_balance=1660.0,
        target_usd=1700.0,
        binance_balance=2000.0,
        price_usd=1.0,
        deadband_usd=100.0,
        min_withdraw_usd=100.0,
    )

    assert result.action == "skip"
    assert result.reason == "below_deadband"
    assert result.token_amount == 0.0
    assert result.usd_amount == pytest.approx(40.0)


def test_plan_withdraw_for_policy_sync_skips_invalid_price():
    result = plan_withdraw_for_policy_sync(
        wallet_balance=0.0,
        target_usd=1700.0,
        binance_balance=2000.0,
        price_usd=0.0,
        deadband_usd=100.0,
        min_withdraw_usd=100.0,
    )

    assert result.action == "skip"
    assert result.reason == "invalid_price"
    assert result.token_amount == 0.0
    assert result.usd_amount == 0.0


def test_plan_withdraw_for_policy_sync_skips_below_min_withdraw():
    result = plan_withdraw_for_policy_sync(
        wallet_balance=0.0,
        target_usd=1700.0,
        binance_balance=50.0,
        price_usd=1.0,
        deadband_usd=100.0,
        min_withdraw_usd=100.0,
    )

    assert result.action == "skip"
    assert result.reason == "below_min_withdraw"
    assert result.token_amount == pytest.approx(50.0)
    assert result.usd_amount == pytest.approx(50.0)


def test_plan_spot_hedge_sell_returns_sell_when_diff_above_threshold():
    decision = plan_spot_hedge_sell(
        wallet_paired_balance=3.0,
        spot_paired_balance=5.0,
        futures_paired_balance=-6.5,
        spot_price=10.0,
        min_notional_usd=6.0,
        precision=4,
    )

    assert decision.action == "sell"
    assert decision.reason == "ok"
    assert decision.quantity == pytest.approx(1.5)
    assert decision.notional_usd == pytest.approx(15.0)


def test_plan_spot_hedge_sell_skips_when_diff_is_non_positive():
    decision = plan_spot_hedge_sell(
        wallet_paired_balance=1.0,
        spot_paired_balance=1.0,
        futures_paired_balance=-2.5,
        spot_price=10.0,
        min_notional_usd=6.0,
    )

    assert decision.action == "skip"
    assert decision.reason == "non_positive_diff"
    assert decision.quantity == 0.0
    assert decision.notional_usd == pytest.approx(-5.0)


def test_plan_spot_hedge_sell_skips_when_below_min_notional():
    decision = plan_spot_hedge_sell(
        wallet_paired_balance=0.2,
        spot_paired_balance=0.3,
        futures_paired_balance=0.0,
        spot_price=10.0,
        min_notional_usd=6.0,
    )

    assert decision.action == "skip"
    assert decision.reason == "below_min_notional"
    assert decision.quantity == pytest.approx(0.5)
    assert decision.notional_usd == pytest.approx(5.0)


def test_plan_market_sell_route_for_direct_pair_has_single_leg():
    plan = plan_market_sell_route(
        symbol="theusdc",
        paired_token_name="THE",
        additional_pair=False,
        main_pair=False,
        additional_token_name=None,
    )

    assert len(plan.legs) == 1
    leg = plan.legs[0]
    assert leg.symbol == "THEUSDC"
    assert leg.asset_to_sell == "THE"
    assert leg.amount_source == "input"
    assert leg.amount_multiplier == pytest.approx(1.0)


def test_plan_market_sell_route_for_additional_pair_has_two_legs():
    plan = plan_market_sell_route(
        symbol="THEETH",
        paired_token_name="THE",
        additional_pair="ETHUSDT",
        main_pair="THEUSDT",
        additional_token_name="USDT",
        taker_fee_main=0.001,
        taker_fee_additional=0.002,
    )

    assert len(plan.legs) == 2
    first_leg, second_leg = plan.legs
    assert first_leg.symbol == "THEUSDT"
    assert first_leg.asset_to_sell == "THE"
    assert first_leg.amount_source == "input"
    assert first_leg.amount_multiplier == pytest.approx(0.999)
    assert second_leg.symbol == "ETHUSDT"
    assert second_leg.asset_to_sell == "USDT"
    assert second_leg.amount_source == "previous_received"
    assert second_leg.amount_multiplier == pytest.approx(0.998)


def test_plan_market_sell_route_for_additional_pair_requires_fields():
    with pytest.raises(ValueError):
        plan_market_sell_route(
            symbol="THEETH",
            paired_token_name="THE",
            additional_pair="ETHUSDT",
            main_pair=False,
            additional_token_name="USDT",
            taker_fee_main=0.001,
            taker_fee_additional=0.002,
        )

    with pytest.raises(ValueError):
        plan_market_sell_route(
            symbol="THEETH",
            paired_token_name="THE",
            additional_pair="ETHUSDT",
            main_pair="THEUSDT",
            additional_token_name=None,
            taker_fee_main=0.001,
            taker_fee_additional=0.002,
        )


def test_plan_withdraw_for_rebalance_withdraw_when_amount_above_minimum():
    decision = plan_withdraw_for_rebalance(
        wallet_balance=100.0,
        target_token_balance=1000.0,
        binance_balance=700.0,
        token_price_usd=1.0,
        min_withdraw_usd=500.0,
        precision=6,
    )

    assert decision.action == "withdraw"
    assert decision.reason == "ok"
    assert decision.need_withdraw == pytest.approx(900.0)
    assert decision.balance_binance == pytest.approx(699.999999)
    assert decision.token_amount == pytest.approx(699.999998)
    assert decision.usd_amount == pytest.approx(699.999998)


def test_plan_withdraw_for_rebalance_flushes_exchange_tail_below_minimum():
    decision = plan_withdraw_for_rebalance(
        wallet_balance=400.0,
        target_token_balance=1000.0,
        binance_balance=700.0,
        token_price_usd=1.0,
        min_withdraw_usd=500.0,
        precision=6,
    )

    assert decision.action == "withdraw"
    assert decision.reason == "ok"
    assert decision.need_withdraw == pytest.approx(600.0)
    assert decision.balance_binance == pytest.approx(699.999999)
    assert decision.token_amount == pytest.approx(699.999998)
    assert decision.usd_amount == pytest.approx(699.999998)
    assert decision.token_amount < 700.0


def test_plan_withdraw_for_rebalance_keeps_exchange_tail_above_minimum():
    decision = plan_withdraw_for_rebalance(
        wallet_balance=0.0,
        target_token_balance=1000.0,
        binance_balance=2000.0,
        token_price_usd=1.0,
        min_withdraw_usd=500.0,
        precision=6,
    )

    assert decision.action == "withdraw"
    assert decision.reason == "ok"
    assert decision.need_withdraw == pytest.approx(1000.0)
    assert decision.balance_binance == pytest.approx(1999.999999)
    assert decision.token_amount == pytest.approx(999.999999)
    assert decision.usd_amount == pytest.approx(999.999999)


def test_plan_withdraw_for_rebalance_does_not_flush_when_need_is_below_minimum():
    decision = plan_withdraw_for_rebalance(
        wallet_balance=600.0,
        target_token_balance=1000.0,
        binance_balance=700.0,
        token_price_usd=1.0,
        min_withdraw_usd=500.0,
        precision=6,
    )

    assert decision.action == "skip"
    assert decision.reason == "below_min_withdraw"
    assert decision.need_withdraw == pytest.approx(400.0)
    assert decision.token_amount == pytest.approx(399.999999)
    assert decision.usd_amount == pytest.approx(399.999999)


def test_plan_withdraw_for_rebalance_flushes_non_stablecoin_tail_below_minimum():
    decision = plan_withdraw_for_rebalance(
        wallet_balance=0.2,
        target_token_balance=0.5,
        binance_balance=0.4,
        token_price_usd=3000.0,
        min_withdraw_usd=500.0,
        precision=6,
    )

    assert decision.action == "withdraw"
    assert decision.reason == "ok"
    assert decision.need_withdraw == pytest.approx(0.3)
    assert decision.balance_binance == pytest.approx(0.399999)
    assert decision.token_amount == pytest.approx(0.399998)
    assert decision.usd_amount == pytest.approx(1199.994)
    assert decision.token_amount < 0.4


def test_plan_withdraw_for_rebalance_skips_when_below_minimum():
    decision = plan_withdraw_for_rebalance(
        wallet_balance=999.0,
        target_token_balance=1000.0,
        binance_balance=500.0,
        token_price_usd=1.0,
        min_withdraw_usd=500.0,
        precision=6,
    )

    assert decision.action == "skip"
    assert decision.reason == "below_min_withdraw"
    assert decision.token_amount == pytest.approx(0.999999)
    assert decision.usd_amount == pytest.approx(0.999999)


def test_plan_withdraw_for_rebalance_skips_when_needed_amount_is_non_positive():
    decision = plan_withdraw_for_rebalance(
        wallet_balance=1200.0,
        target_token_balance=1000.0,
        binance_balance=500.0,
        token_price_usd=1.0,
        min_withdraw_usd=500.0,
        precision=6,
    )

    assert decision.action == "skip"
    assert decision.reason == "non_positive_amount"
    assert decision.token_amount < 0
