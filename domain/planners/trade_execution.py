"""
Pure planner for action-phase trade amount.
"""

from decimal import Decimal, ROUND_DOWN

from domain.models.trade_execution import TradeAmountPlan


def _to_base_units(amount, decimals: int) -> int:
    scaled = Decimal(str(amount)) * (Decimal(10) ** decimals)
    return int(scaled.to_integral_value(rounding=ROUND_DOWN))


def from_base_units(amount_with_decimals: int, decimals: int) -> float:
    return float(Decimal(amount_with_decimals) / (Decimal(10) ** decimals))


def plan_trade_amount(
    *,
    configured_amount,
    wallet_deposit_with_decimals: int,
    deposit_token_decimals: int,
) -> TradeAmountPlan:
    if configured_amount == "full":
        # Leave one indivisible unit behind. RPC providers can briefly disagree
        # by one unit around a just-confirmed balance change; depositing the
        # literal balance would then make an otherwise valid simulation revert.
        amount_with_decimals = max(int(wallet_deposit_with_decimals) - 1, 0)
    else:
        amount_with_decimals = _to_base_units(configured_amount, deposit_token_decimals)

    amount_token = from_base_units(amount_with_decimals, deposit_token_decimals)
    if amount_with_decimals <= 0:
        return TradeAmountPlan(
            action="skip",
            reason="non_positive_amount",
            amount_with_decimals=amount_with_decimals,
            amount_token=amount_token,
        )

    return TradeAmountPlan(
        action="execute",
        reason="ok",
        amount_with_decimals=amount_with_decimals,
        amount_token=amount_token,
    )
