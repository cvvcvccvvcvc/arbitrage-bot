import math
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.chain.evm.planner import (
    compute_trade_outcome_metrics,
    normalize_trade_deposit_amount,
    plan_native_token_transfer_to_exchange,
    plan_excess_deposit_transfer,
    plan_wallet_token_transfer_to_exchange,
    resolve_withdraw_amounts,
)


def test_normalize_trade_amount_with_decimal_false_floors_to_6_human_decimals():
    amount = normalize_trade_deposit_amount(
        225.39405098337297,
        with_decimal=False,
        deposit_token_decimals=18,
    )
    assert amount == 225394050000000000000


def test_normalize_trade_amount_with_decimal_true_casts_to_int():
    amount = normalize_trade_deposit_amount(
        12345.9,
        with_decimal=True,
        deposit_token_decimals=18,
    )
    assert amount == 12345


def test_plan_excess_transfer_sends_when_wallet_above_target():
    plan = plan_excess_deposit_transfer(
        wallet_balance_with_decimals=1250 * 10**18,
        deposit_token_decimals=18,
        deposit_token_name="USDT",
        max_deposit_amnt=1000.0,
        threshold_usd=100.0,
        flush_tail_below_threshold=True,
    )
    assert plan.action == "send"
    assert plan.reason == "ok"
    assert plan.amount_with_decimals == 250 * 10**18
    assert plan.sent_usd == pytest.approx(250.0)


def test_plan_excess_transfer_flushes_tail_below_threshold():
    plan = plan_excess_deposit_transfer(
        wallet_balance_with_decimals=180 * 10**18,
        deposit_token_decimals=18,
        deposit_token_name="USDT",
        max_deposit_amnt=60.0,
        threshold_usd=100.0,
        flush_tail_below_threshold=True,
    )
    assert plan.action == "send"
    assert plan.amount_with_decimals == 180 * 10**18
    assert plan.sent_usd == pytest.approx(180.0)


def test_plan_excess_transfer_skips_when_below_threshold():
    plan = plan_excess_deposit_transfer(
        wallet_balance_with_decimals=1070 * 10**18,
        deposit_token_decimals=18,
        deposit_token_name="USDT",
        max_deposit_amnt=1000.0,
        threshold_usd=100.0,
        flush_tail_below_threshold=True,
    )
    assert plan.action == "skip"
    assert plan.reason == "below_threshold"
    assert plan.amount_with_decimals == 0


def test_plan_excess_transfer_policy_zero_flushes_all():
    plan = plan_excess_deposit_transfer(
        wallet_balance_with_decimals=70 * 10**18,
        deposit_token_decimals=18,
        deposit_token_name="USDT",
        max_deposit_amnt=0.0,
        threshold_usd=100.0,
        flush_tail_below_threshold=True,
    )
    assert plan.action == "send"
    assert plan.reason == "policy_zero_flush"
    assert plan.amount_with_decimals == 70 * 10**18


def test_plan_excess_transfer_requires_price_for_non_stable_token():
    with pytest.raises(ValueError, match="deposit_token_price_usd required"):
        plan_excess_deposit_transfer(
            wallet_balance_with_decimals=1 * 10**18,
            deposit_token_decimals=18,
            deposit_token_name="ETH",
            max_deposit_amnt=1000.0,
            threshold_usd=100.0,
            flush_tail_below_threshold=True,
        )


def test_plan_excess_transfer_rejects_non_positive_price_for_non_stable_token():
    with pytest.raises(ValueError, match="deposit_token_price_usd must be > 0"):
        plan_excess_deposit_transfer(
            wallet_balance_with_decimals=1 * 10**18,
            deposit_token_decimals=18,
            deposit_token_name="ETH",
            max_deposit_amnt=1000.0,
            deposit_token_price_usd=0.0,
            threshold_usd=100.0,
            flush_tail_below_threshold=True,
        )


def test_plan_excess_transfer_uses_usd_price_for_non_stable_token():
    plan = plan_excess_deposit_transfer(
        wallet_balance_with_decimals=1 * 10**18,  # 1 ETH
        deposit_token_decimals=18,
        deposit_token_name="ETH",
        max_deposit_amnt=1500.0,
        deposit_token_price_usd=2000.0,
        threshold_usd=100.0,
        flush_tail_below_threshold=False,
    )
    # Excess is $500 => 0.25 ETH transfer
    assert plan.action == "send"
    assert plan.amount_with_decimals == 250000000000000000
    assert plan.sent_usd == pytest.approx(500.0)


def test_resolve_withdraw_amounts_prefers_event_values():
    resolved = resolve_withdraw_amounts(
        event_deposit_returned_with_decimals=12,
        event_paired_returned_with_decimals=34,
        balance_deposit_before_with_decimals=100,
        balance_paired_before_with_decimals=200,
        balance_deposit_after_with_decimals=100,
        balance_paired_after_with_decimals=200,
    )
    assert resolved.deposit_returned_with_decimals == 12
    assert resolved.paired_returned_with_decimals == 34
    assert resolved.source == "events"


def test_resolve_withdraw_amounts_falls_back_to_balance_deltas():
    resolved = resolve_withdraw_amounts(
        event_deposit_returned_with_decimals=0,
        event_paired_returned_with_decimals=0,
        balance_deposit_before_with_decimals=1000,
        balance_paired_before_with_decimals=2000,
        balance_deposit_after_with_decimals=1105,
        balance_paired_after_with_decimals=2300,
    )
    assert resolved.deposit_returned_with_decimals == 105
    assert resolved.paired_returned_with_decimals == 300
    assert resolved.source == "balances"


def test_resolve_withdraw_amounts_returns_none_on_non_positive_delta():
    resolved = resolve_withdraw_amounts(
        event_deposit_returned_with_decimals=0,
        event_paired_returned_with_decimals=0,
        balance_deposit_before_with_decimals=1000,
        balance_paired_before_with_decimals=2000,
        balance_deposit_after_with_decimals=999,
        balance_paired_after_with_decimals=2000,
    )
    assert resolved.deposit_returned_with_decimals == 0
    assert resolved.paired_returned_with_decimals == 0
    assert resolved.source == "none"


def test_compute_trade_outcome_metrics_calculates_expected_values():
    metrics = compute_trade_outcome_metrics(
        deposit_in_with_decimals=1_000_000_000,
        deposit_returned_with_decimals=200_000_000,
        paired_returned_with_decimals=400_000_000,
        deposit_token_decimals=6,
        paired_token_decimals=6,
        pool_price=2.0,
    )
    assert metrics.realized_price == pytest.approx(2.0)
    assert metrics.paired_returned_h == pytest.approx(400.0)
    assert metrics.paired_returned_pct == pytest.approx(80.0)


def test_compute_trade_outcome_metrics_handles_zero_paired_return():
    metrics = compute_trade_outcome_metrics(
        deposit_in_with_decimals=1_000_000,
        deposit_returned_with_decimals=500_000,
        paired_returned_with_decimals=0,
        deposit_token_decimals=6,
        paired_token_decimals=6,
        pool_price=1.0,
    )
    assert math.isinf(metrics.realized_price)
    assert metrics.paired_returned_h == 0.0
    assert metrics.paired_returned_pct == 0.0


def test_plan_wallet_token_transfer_to_exchange_sends_full_balance():
    plan = plan_wallet_token_transfer_to_exchange(
        token_balance_with_decimals=5 * 10**18,
        token_decimals=18,
        token_price_in_deposit=1.0,
        min_notional_in_deposit=2.0,
    )
    assert plan.action == "send"
    assert plan.reason == "ok"
    assert plan.amount_with_decimals == 5 * 10**18
    assert plan.amount_token == pytest.approx(5.0)
    assert plan.notional_in_deposit == pytest.approx(5.0)


def test_plan_wallet_token_transfer_to_exchange_skips_below_threshold():
    plan = plan_wallet_token_transfer_to_exchange(
        token_balance_with_decimals=2 * 10**18,
        token_decimals=18,
        token_price_in_deposit=1.0,
        min_notional_in_deposit=2.0,
    )
    assert plan.action == "skip"
    assert plan.reason == "below_min_notional"
    assert plan.amount_with_decimals == 0


def test_plan_native_token_transfer_to_exchange_sends_after_reserve():
    # balance=10, reserve=3 => send 7
    plan = plan_native_token_transfer_to_exchange(
        native_balance_with_decimals=10 * 10**18,
        token_decimals=18,
        token_price_in_deposit=2.0,
        reserve_in_deposit=6.0,
        min_transfer_token=1.0,
    )
    assert plan.action == "send"
    assert plan.amount_with_decimals == 7 * 10**18
    assert plan.amount_token == pytest.approx(7.0)


def test_plan_native_token_transfer_to_exchange_skips_when_below_min_send():
    plan = plan_native_token_transfer_to_exchange(
        native_balance_with_decimals=3 * 10**18,
        token_decimals=18,
        token_price_in_deposit=1.0,
        reserve_in_deposit=3.0,
        min_transfer_token=1.0,
    )
    assert plan.action == "skip"
    assert plan.reason == "below_min_send_amount"
    assert plan.amount_with_decimals == 0
