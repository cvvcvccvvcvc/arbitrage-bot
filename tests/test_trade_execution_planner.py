import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.planners.trade_execution import plan_trade_amount


def test_plan_trade_amount_uses_full_wallet_when_config_is_full():
    plan = plan_trade_amount(
        configured_amount="full",
        wallet_deposit_with_decimals=123456789,
        deposit_token_decimals=6,
    )

    assert plan.action == "execute"
    assert plan.reason == "ok"
    assert plan.amount_with_decimals == 123456789
    assert plan.amount_token == 123.456789


def test_plan_trade_amount_converts_fixed_amount_to_base_units():
    plan = plan_trade_amount(
        configured_amount="20.1",
        wallet_deposit_with_decimals=10,
        deposit_token_decimals=18,
    )

    assert plan.action == "execute"
    assert plan.amount_with_decimals == 20100000000000000000
    assert plan.amount_token == 20.1


def test_plan_trade_amount_skips_when_result_is_non_positive():
    plan = plan_trade_amount(
        configured_amount="0",
        wallet_deposit_with_decimals=100,
        deposit_token_decimals=18,
    )

    assert plan.action == "skip"
    assert plan.reason == "non_positive_amount"
    assert plan.amount_with_decimals == 0
    assert plan.amount_token == 0.0

