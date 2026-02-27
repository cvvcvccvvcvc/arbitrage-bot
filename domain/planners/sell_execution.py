"""Pure planner for exchange sell execution flow."""

from domain.models.sell_execution import OrderPlan


def plan_orders(
    paired_needed: float,
    paired_available: float,
    taker_fee: float,
    min_notional: float,
    price: float,
) -> OrderPlan:
    """Plan sell execution mode: single / split / wait_then_single."""
    needed_with_buffer = paired_needed * (1 + taker_fee)

    if needed_with_buffer <= paired_available:
        return OrderPlan(
            order_type="single",
            quantities=(paired_needed,),
            needs_rebalance_first=False,
        )

    trade_fees = paired_available * taker_fee
    first_trade_amount = paired_available - trade_fees
    second_trade_amount = paired_needed - first_trade_amount

    first_notional = first_trade_amount * price
    second_notional = second_trade_amount * price

    if first_notional > min_notional and second_notional > min_notional:
        return OrderPlan(
            order_type="split",
            quantities=(first_trade_amount, second_trade_amount),
            needs_rebalance_first=False,
        )

    return OrderPlan(
        order_type="wait_then_single",
        quantities=(paired_needed,),
        needs_rebalance_first=True,
    )

