"""
Pure planner for rebalance flow.
"""

from domain.models.rebalance import RebalancePlan, RebalanceSnapshot


def plan_rebalance(snapshot: RebalanceSnapshot) -> RebalancePlan:
    return RebalancePlan(
        action="paired_only" if snapshot.only_deposit else "paired_and_deposit",
        reason="run",
        requires_deposit_price_usd=not snapshot.is_stable_deposit_token,
        wallet_balance_token=snapshot.wallet_balance_token,
        max_deposit_amnt=snapshot.max_deposit_amnt,
    )
