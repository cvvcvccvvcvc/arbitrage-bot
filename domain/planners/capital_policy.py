"""Pure planner for deciding whether capital target update should be applied."""

from domain.models.capital_policy import CapitalPolicyUpdateDecision


def plan_capital_policy_update(
    *,
    current_target: float,
    new_target: float,
    update_threshold: float = 0.1,
) -> CapitalPolicyUpdateDecision:
    if new_target == 0:
        if current_target != 0:
            return CapitalPolicyUpdateDecision(
                action="apply",
                reason="disable_trading",
                current_target=float(current_target),
                new_target=0.0,
                change_pct=100.0,
            )
        return CapitalPolicyUpdateDecision(
            action="skip",
            reason="already_disabled",
            current_target=float(current_target),
            new_target=0.0,
            change_pct=0.0,
        )

    if current_target == 0:
        change_pct = 100.0
    else:
        change_pct = abs(new_target - current_target) / float(new_target) * 100.0

    if change_pct > update_threshold * 100:
        return CapitalPolicyUpdateDecision(
            action="apply",
            reason="change_above_threshold",
            current_target=float(current_target),
            new_target=float(new_target),
            change_pct=change_pct,
        )

    return CapitalPolicyUpdateDecision(
        action="skip",
        reason="change_below_threshold",
        current_target=float(current_target),
        new_target=float(new_target),
        change_pct=change_pct,
    )

