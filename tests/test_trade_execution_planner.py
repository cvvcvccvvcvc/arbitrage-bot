from domain.planners.trade_execution import plan_trade_amount


def test_plan_trade_amount_leaves_one_base_unit_when_config_is_full():
    plan = plan_trade_amount(
        configured_amount="full",
        wallet_deposit_with_decimals=123456789,
        deposit_token_decimals=6,
    )

    assert plan.action == "execute"
    assert plan.reason == "ok"
    assert plan.amount_with_decimals == 123456788
    assert plan.amount_token == 123.456788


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


def test_plan_trade_amount_skips_when_full_wallet_only_has_reserved_unit():
    plan = plan_trade_amount(
        configured_amount="full",
        wallet_deposit_with_decimals=1,
        deposit_token_decimals=6,
    )

    assert plan.action == "skip"
    assert plan.reason == "non_positive_amount"
    assert plan.amount_with_decimals == 0
