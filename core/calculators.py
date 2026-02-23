"""
Deterministic calculation helpers used by orchestration and executors.

Public function names are kept stable for backward compatibility.
"""

from __future__ import annotations

from core.types import DiscrepancyResult, OrderPlan, PnLResult, VolatilityCheck


def calculate_discrepancy(
    pool_price: float,
    binance_price: float,
    taker_fee: float,
) -> DiscrepancyResult:
    """Return signed discrepancy and tradeability using net Binance sell price."""
    net_binance_price = binance_price * (1 - taker_fee)

    if pool_price <= 0:
        return DiscrepancyResult(is_tradeable=False, discrepancy_pct=0.0)

    discrepancy = (net_binance_price / pool_price - 1) * 100
    return DiscrepancyResult(is_tradeable=discrepancy > 0, discrepancy_pct=discrepancy)


def evaluate_volatility_conditions(
    volatility: float,
    vol_threshold: float,
    current_price: float,
    twap: float,
    twap_drawdown_limit: float,
) -> VolatilityCheck:
    """Evaluate volatility/TWAP gate conditions."""
    if volatility == 0:
        return VolatilityCheck(
            should_skip=True,
            volatility=volatility,
            twap=twap,
            reason="no_data",
        )

    if volatility >= vol_threshold:
        return VolatilityCheck(
            should_skip=True,
            volatility=volatility,
            twap=twap,
            reason="high_vol",
        )

    if twap and twap > 0 and current_price > 0:
        drawdown_ratio = (current_price - twap) / current_price
        if drawdown_ratio < twap_drawdown_limit:
            return VolatilityCheck(
                should_skip=True,
                volatility=volatility,
                twap=twap,
                reason="downtrend",
            )

    return VolatilityCheck(
        should_skip=False,
        volatility=volatility,
        twap=twap,
        reason="ok",
    )


def calculate_expected_pnl(
    deposit_amount: float,
    deposit_returned: float,
    paired_returned: float,
    binance_price: float,
    taker_fee: float,
    gas_cost: float,
    total_value_in_bot: float,
) -> PnLResult:
    """
    Legacy pure PnL helper kept for compatibility tests.

    Notes:
    - `taker_fee` is intentionally kept in signature for compatibility.
    - math mirrors historical behavior.
    """
    _ = taker_fee

    get_deposit_binance = paired_returned * binance_price

    deposit_left = deposit_returned + get_deposit_binance
    paired_left = paired_returned - paired_returned
    total_value_left = deposit_left + paired_left * binance_price

    pnl = total_value_left - deposit_amount
    pnl_pct = (pnl / total_value_in_bot) * 100 if total_value_in_bot > 0 else 0.0
    pnl_with_gas = pnl - gas_cost

    realized_buy_price = (
        (deposit_amount - deposit_returned) / paired_returned if paired_returned > 0 else 0.0
    )
    realized_sell_price = binance_price
    realized_discrepancy_pct = (
        (realized_sell_price / realized_buy_price - 1) * 100 if realized_buy_price > 0 else 0.0
    )

    return PnLResult(
        pnl=pnl,
        pnl_with_gas=pnl_with_gas,
        pnl_pct=pnl_pct,
        realized_discrepancy_pct=realized_discrepancy_pct,
    )


def plan_orders(
    paired_needed: float,
    paired_available: float,
    taker_fee: float,
    min_notional: float,
    price: float,
) -> OrderPlan:
    """
    Plan sell execution mode: single / split / wait_then_single.

    Behavior is intentionally unchanged from historical implementation.
    """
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
