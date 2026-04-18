"""
Pure planner for bot-level spot hedge decisions.
"""

from domain.models.spot_hedge import SpotHedgePlan

_HEDGE_SKIP_SYMBOLS = {"THEUSDC", "THEETH", "THEBNB"}


def should_skip_spot_hedge(symbol: str) -> bool:
    return symbol in _HEDGE_SKIP_SYMBOLS


def plan_spot_hedge(
    *,
    symbol: str,
    exchange_symbol: str,
    wallet_paired_balance: float,
    secondary_wallet_paired_balance: float,
) -> SpotHedgePlan:
    if should_skip_spot_hedge(symbol):
        return SpotHedgePlan(
            action="skip",
            reason="skip_for_symbol",
            wallet_paired_balance=0.0,
        )

    total_wallet_paired_balance = wallet_paired_balance
    if "THE" in exchange_symbol:
        total_wallet_paired_balance += secondary_wallet_paired_balance

    return SpotHedgePlan(
        action="hedge",
        reason="run",
        wallet_paired_balance=total_wallet_paired_balance,
    )
