"""
Pure planners for volatility-gate warmup behavior.
"""

from domain.models.volatility_gate import VolatilityWarmupPlan


def plan_volatility_warmup(
    *,
    skip_vol_check: bool,
    first_step: bool,
    vol_window_seconds: int,
    twap_period: int,
) -> VolatilityWarmupPlan:
    if skip_vol_check:
        return VolatilityWarmupPlan(
            action="skip_gate",
            reason="skip_vol_check_enabled",
            sleep_seconds=0,
        )

    if not first_step:
        return VolatilityWarmupPlan(
            action="proceed",
            reason="already_warmed_up",
            sleep_seconds=0,
        )

    longest_twap = (
        500 + vol_window_seconds
        if vol_window_seconds > twap_period
        else twap_period
    )
    return VolatilityWarmupPlan(
        action="sleep_then_proceed",
        reason="initial_warmup",
        sleep_seconds=int(longest_twap),
    )

