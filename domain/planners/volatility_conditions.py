"""Pure planner for volatility/TWAP market condition checks."""

from domain.models.volatility_gate import VolatilityConditionCheck


def evaluate_volatility_conditions(
    volatility: float,
    vol_threshold: float,
    current_price: float,
    twap: float,
    twap_drawdown_limit: float,
) -> VolatilityConditionCheck:
    """Evaluate volatility and drawdown constraints."""
    if volatility == 0:
        return VolatilityConditionCheck(
            should_skip=True,
            reason="no_data",
            volatility=volatility,
            twap=twap,
        )

    if volatility >= vol_threshold:
        return VolatilityConditionCheck(
            should_skip=True,
            reason="high_vol",
            volatility=volatility,
            twap=twap,
        )

    if twap and twap > 0 and current_price > 0:
        drawdown_ratio = (current_price - twap) / current_price
        if drawdown_ratio < twap_drawdown_limit:
            return VolatilityConditionCheck(
                should_skip=True,
                reason="downtrend",
                volatility=volatility,
                twap=twap,
            )

    return VolatilityConditionCheck(
        should_skip=False,
        reason="ok",
        volatility=volatility,
        twap=twap,
    )

