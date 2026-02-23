import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.models.reserve_recovery import ReserveStateSnapshot
from domain.planners.reserve_recovery import plan_reserve_recovery


def test_plan_reserve_recovery_returns_ok_when_wallet_and_ratio_are_good():
    snapshot = ReserveStateSnapshot(
        deposit_balance_wallet=1000.0,
        paired_balance_exchange=200.0,
        paired_price_in_deposit=1.0,
        min_deposit_wallet_to_rebalance=100.0,
        min_paired_pct_binance=0.1,
    )

    plan = plan_reserve_recovery(snapshot)

    assert plan.action == "ok"
    assert plan.reason == "reserves_good"
    assert plan.wallet_ok is True
    assert plan.paired_pct_ok is True


def test_plan_reserve_recovery_returns_rebalance_when_wallet_is_too_low():
    snapshot = ReserveStateSnapshot(
        deposit_balance_wallet=50.0,
        paired_balance_exchange=200.0,
        paired_price_in_deposit=1.0,
        min_deposit_wallet_to_rebalance=100.0,
        min_paired_pct_binance=0.1,
    )

    plan = plan_reserve_recovery(snapshot)

    assert plan.action == "rebalance"
    assert plan.wallet_ok is False


def test_plan_reserve_recovery_returns_rebalance_when_paired_ratio_is_too_low():
    snapshot = ReserveStateSnapshot(
        deposit_balance_wallet=1000.0,
        paired_balance_exchange=50.0,
        paired_price_in_deposit=1.0,
        min_deposit_wallet_to_rebalance=100.0,
        min_paired_pct_binance=0.1,
    )

    plan = plan_reserve_recovery(snapshot)

    assert plan.action == "rebalance"
    assert plan.paired_pct_ok is False

