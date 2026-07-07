"""
Pure planner for hourly wallet/exchange capital sync.
"""

from domain.models.capital_sync import (
    CapitalSyncPlan,
    CapitalSyncSnapshot,
    DepositFundingPlan,
)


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


def plan_deposit_token_funding(
    *,
    enabled: bool,
    target_usd: float,
    wallet_usd: float,
    exchange_deposit_usd: float,
    deadband_usd: float,
) -> DepositFundingPlan:
    if not enabled:
        return DepositFundingPlan(
            action="skip",
            reason="disabled",
            amount_usd=0.0,
            missing_after_exchange_usd=0.0,
        )

    wallet_deficit_usd = max(float(target_usd) - float(wallet_usd), 0.0)
    if wallet_deficit_usd <= 0:
        return DepositFundingPlan(
            action="skip",
            reason="target_reached",
            amount_usd=0.0,
            missing_after_exchange_usd=0.0,
        )

    missing_after_exchange_usd = wallet_deficit_usd - max(
        float(exchange_deposit_usd), 0.0
    )
    if missing_after_exchange_usd < float(deadband_usd):
        return DepositFundingPlan(
            action="skip",
            reason="exchange_balance_sufficient",
            amount_usd=0.0,
            missing_after_exchange_usd=max(missing_after_exchange_usd, 0.0),
        )

    return DepositFundingPlan(
        action="buy",
        reason="below_target_after_exchange_balance",
        amount_usd=missing_after_exchange_usd,
        missing_after_exchange_usd=missing_after_exchange_usd,
    )
