from domain.planners.pre_trade import (
    plan_unhealthy_balance_recovery,
    plan_wallet_minimum_guard,
)


def test_plan_wallet_minimum_guard_forces_reset_retry_when_lp_exists():
    decision = plan_wallet_minimum_guard(
        wallet_deposit=1.0,
        minimum_required=10.0,
        lp_balance=5.0,
    )
    assert decision.action == "force_reset_retry"
    assert decision.reason == "wallet_low_with_lp_balance"


def test_plan_wallet_minimum_guard_sets_long_wait_when_lp_is_absent():
    decision = plan_wallet_minimum_guard(
        wallet_deposit=1.0,
        minimum_required=10.0,
        lp_balance=0.0,
    )
    assert decision.action == "long_wait_skip"
    assert decision.reason == "wallet_low_without_lp_balance"


def test_plan_wallet_minimum_guard_continues_when_wallet_is_enough():
    decision = plan_wallet_minimum_guard(
        wallet_deposit=10.0,
        minimum_required=10.0,
        lp_balance=0.0,
    )
    assert decision.action == "continue"
    assert decision.reason == "wallet_minimum_ok"


def test_plan_unhealthy_balance_recovery_requests_retry_only_for_false_state():
    retry_decision = plan_unhealthy_balance_recovery(balance_state=False)
    continue_decision = plan_unhealthy_balance_recovery(balance_state="ok")

    assert retry_decision.action == "retry_rebalance"
    assert retry_decision.reason == "previous_rebalance_failed"
    assert continue_decision.action == "continue"
    assert continue_decision.reason == "balance_state_ok"
