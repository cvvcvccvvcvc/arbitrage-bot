import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.models.rebalance import RebalanceSnapshot
from domain.planners.rebalance import plan_rebalance


def test_plan_rebalance_for_only_deposit():
    snapshot = RebalanceSnapshot(
        only_deposit=True,
        is_stable_deposit_token=True,
        wallet_balance_token=10.0,
        max_deposit_amnt=100.0,
    )

    plan = plan_rebalance(snapshot)

    assert plan.action == "paired_only"
    assert plan.requires_deposit_price_usd is False


def test_plan_rebalance_for_full_path_with_non_stable_deposit():
    snapshot = RebalanceSnapshot(
        only_deposit=False,
        is_stable_deposit_token=False,
        wallet_balance_token=10.0,
        max_deposit_amnt=100.0,
    )

    plan = plan_rebalance(snapshot)

    assert plan.action == "paired_and_deposit"
    assert plan.requires_deposit_price_usd is True
