"""
Pure planners for pre-trade guard decisions.
"""

from domain.models.pre_trade import (
    UnhealthyBalanceRecoveryDecision,
    WalletMinimumDecision,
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
