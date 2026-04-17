"""
Pure planner for hourly wallet/exchange capital sync.
"""

from domain.models.capital_sync import CapitalSyncPlan, CapitalSyncSnapshot


def plan_capital_sync(snapshot: CapitalSyncSnapshot) -> CapitalSyncPlan:
    wallet_usd = snapshot.wallet_balance_token * snapshot.deposit_price_usd
    delta_usd = wallet_usd - snapshot.target_usd

    if delta_usd >= snapshot.deadband_usd or (
        snapshot.target_usd == 0 and wallet_usd > 0
    ):
        return CapitalSyncPlan(
            action="send_excess",
            reason="above_target",
            target_usd=snapshot.target_usd,
            wallet_balance_token=snapshot.wallet_balance_token,
            wallet_usd=wallet_usd,
            delta_usd=delta_usd,
            deadband_usd=snapshot.deadband_usd,
            deposit_price_usd=snapshot.deposit_price_usd,
            is_stable_deposit_token=snapshot.is_stable_deposit_token,
            flush_tail_below_threshold=True,
        )

    if delta_usd <= -snapshot.deadband_usd:
        return CapitalSyncPlan(
            action="withdraw_from_exchange",
            reason="below_target",
            target_usd=snapshot.target_usd,
            wallet_balance_token=snapshot.wallet_balance_token,
            wallet_usd=wallet_usd,
            delta_usd=delta_usd,
            deadband_usd=snapshot.deadband_usd,
            deposit_price_usd=snapshot.deposit_price_usd,
            is_stable_deposit_token=snapshot.is_stable_deposit_token,
            flush_tail_below_threshold=True,
        )

    return CapitalSyncPlan(
        action="skip",
        reason="within_deadband",
        target_usd=snapshot.target_usd,
        wallet_balance_token=snapshot.wallet_balance_token,
        wallet_usd=wallet_usd,
        delta_usd=delta_usd,
        deadband_usd=snapshot.deadband_usd,
        deposit_price_usd=snapshot.deposit_price_usd,
        is_stable_deposit_token=snapshot.is_stable_deposit_token,
        flush_tail_below_threshold=True,
    )
