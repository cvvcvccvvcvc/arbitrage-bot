"""
Pure planners for pre-trade guard decisions.
"""

from domain.models.pre_trade import (
    DepositRatioDecision,
    UnhealthyBalanceRecoveryDecision,
    WalletMinimumDecision,
)


def plan_deposit_ratio_guard(
    *,
    deposit_ratio: float,
    threshold: float,
    sleep_seconds: int = 3600,
) -> DepositRatioDecision:
    if deposit_ratio > threshold:
        return DepositRatioDecision(
            action="sleep_and_skip",
            reason="deposit_ratio_above_threshold",
            sleep_seconds=sleep_seconds,
        )
    return DepositRatioDecision(
        action="continue",
        reason="deposit_ratio_ok",
        sleep_seconds=0,
    )


def plan_wallet_minimum_guard(
    *,
    wallet_deposit: float,
    minimum_required: float,
    lp_balance: float,
) -> WalletMinimumDecision:
    if wallet_deposit >= minimum_required:
        return WalletMinimumDecision(
            action="continue",
            reason="wallet_minimum_ok",
        )
    if lp_balance > 0:
        return WalletMinimumDecision(
            action="force_reset_retry",
            reason="wallet_low_with_lp_balance",
        )
    return WalletMinimumDecision(
        action="long_wait_skip",
        reason="wallet_low_without_lp_balance",
    )


def plan_unhealthy_balance_recovery(
    *,
    balance_state,
) -> UnhealthyBalanceRecoveryDecision:
    if balance_state is False:
        return UnhealthyBalanceRecoveryDecision(
            action="retry_rebalance",
            reason="previous_rebalance_failed",
        )
    return UnhealthyBalanceRecoveryDecision(
        action="continue",
        reason="balance_state_ok",
    )

