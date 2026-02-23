"""
Pure planner for reserve-state evaluation.
"""

from domain.models.reserve_recovery import ReserveRecoveryPlan, ReserveStateSnapshot


def plan_reserve_recovery(snapshot: ReserveStateSnapshot) -> ReserveRecoveryPlan:
    paired_balance_in_deposit = (
        snapshot.paired_balance_exchange * snapshot.paired_price_in_deposit
    )
    paired_pct = paired_balance_in_deposit / snapshot.deposit_balance_wallet
    wallet_ok = (
        snapshot.deposit_balance_wallet > snapshot.min_deposit_wallet_to_rebalance
    )
    paired_pct_ok = paired_pct > snapshot.min_paired_pct_binance

    if wallet_ok and paired_pct_ok:
        return ReserveRecoveryPlan(
            action="ok",
            reason="reserves_good",
            deposit_balance_wallet=snapshot.deposit_balance_wallet,
            paired_balance_in_deposit=paired_balance_in_deposit,
            paired_pct=paired_pct,
            wallet_ok=wallet_ok,
            paired_pct_ok=paired_pct_ok,
        )

    return ReserveRecoveryPlan(
        action="rebalance",
        reason="reserves_bad",
        deposit_balance_wallet=snapshot.deposit_balance_wallet,
        paired_balance_in_deposit=paired_balance_in_deposit,
        paired_pct=paired_pct,
        wallet_ok=wallet_ok,
        paired_pct_ok=paired_pct_ok,
    )

