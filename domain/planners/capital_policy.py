"""Pure planner for deciding whether capital target update should be applied."""

from domain.models.capital_policy import CapitalPolicyUpdateDecision


def plan_capital_policy_update(
    *,
    current_target: float,
    new_target: float,
    update_threshold: float = 0.1,
) -> CapitalPolicyUpdateDecision:
    _ = update_threshold
    current_target = float(current_target)
    new_target = float(new_target)

    if current_target == new_target:
        return CapitalPolicyUpdateDecision(
            action="skip",
            reason="unchanged",
            current_target=current_target,
            new_target=new_target,
            change_pct=0.0,
        )

    if new_target == 0:
        return CapitalPolicyUpdateDecision(
            action="apply",
            reason="disable_trading",
            current_target=current_target,
            new_target=0.0,
            change_pct=100.0,
        )

    if current_target == 0:
        change_pct = 100.0
    else:
        change_pct = abs(new_target - current_target) / abs(current_target) * 100.0

    return CapitalPolicyUpdateDecision(
        action="apply",
        reason="target_changed",
        current_target=current_target,
        new_target=new_target,
        change_pct=change_pct,
    )
