"""
Pure calculation functions for the arbitrage bot.

All functions in this module are deterministic and side-effect-free.
They can be unit tested without touching real APIs or moving money.
"""
from .types import DiscrepancyResult, VolatilityCheck, TradeDecision, PnLResult, OrderPlan


def calculate_discrepancy(
    pool_price: float,
    binance_price: float,
    taker_fee: float
) -> DiscrepancyResult:
    """
    Calculate arbitrage opportunity between on-chain pool and exchange.

    Args:
        pool_price: Current price on the on-chain pool (buy side)
        binance_price: Current price on Binance (sell side)
        taker_fee: Binance taker fee as decimal (e.g., 0.001 for 0.1%)

    Returns:
        DiscrepancyResult with tradeable flag and percentage discrepancy
    """
    # Price we'd receive on Binance after fees
    net_binance_price = binance_price * (1 - taker_fee)

    # Profitable if we can sell on Binance for more than pool price
    tradeable = net_binance_price > pool_price

    if tradeable:
        discrepancy = abs(net_binance_price / pool_price - 1) * 100
    else:
        discrepancy = 0.0

    return DiscrepancyResult(is_tradeable=tradeable, discrepancy_pct=discrepancy)


def evaluate_volatility_conditions(
    volatility: float,
    vol_threshold: float,
    current_price: float,
    twap: float,
    twap_drawdown_limit: float
) -> VolatilityCheck:
    """
    Evaluate whether market conditions are favorable for trading.

    Args:
        volatility: Current annualized volatility (0 means no data)
        vol_threshold: Maximum acceptable volatility
        current_price: Current market price
        twap: Time-weighted average price
        twap_drawdown_limit: Maximum acceptable (price - twap) / price ratio

    Returns:
        VolatilityCheck with skip decision and reason
    """
    # No data condition
    if volatility == 0:
        return VolatilityCheck(
            should_skip=True,
            volatility=volatility,
            twap=twap,
            reason="no_data"
        )

    # High volatility condition
    if volatility >= vol_threshold:
        return VolatilityCheck(
            should_skip=True,
            volatility=volatility,
            twap=twap,
            reason="high_vol"
        )
    if twap:
        # Downtrend condition: (price - twap) / price < limit means price dropped below TWAP
        if twap > 0 and current_price > 0:
            drawdown_ratio = (current_price - twap) / current_price
            if drawdown_ratio < twap_drawdown_limit:
                return VolatilityCheck(
                    should_skip=True,
                    volatility=volatility,
                    twap=twap,
                    reason="downtrend"
                )

    return VolatilityCheck(
        should_skip=False,
        volatility=volatility,
        twap=twap,
        reason="ok"
    )


def decide_trade_action(
    pnl_with_gas: float,
    min_expected_pnl: float,
    realized_discrepancy: float,
    suspicious_threshold: float
) -> TradeDecision:
    """
    Decide whether to exit safe mode and how long to wait.

    Args:
        pnl_with_gas: Expected P&L after gas costs
        min_expected_pnl: Minimum acceptable P&L to exit safe mode
        realized_discrepancy: Actual discrepancy achieved in test trade
        suspicious_threshold: Discrepancy above this is considered suspicious

    Returns:
        TradeDecision with safe_mode, no_wait, short_wait, long_wait flags
    """
    # Suspicious discrepancy - something's wrong, wait long
    if realized_discrepancy > suspicious_threshold:
        return TradeDecision(
            safe_mode=True,
            no_wait=False,
            short_wait=False,
            long_wait=True
        )

    # Profitable trade - exit safe mode immediately
    if pnl_with_gas >= min_expected_pnl:
        return TradeDecision(
            safe_mode=False,
            no_wait=True,
            short_wait=False,
            long_wait=False
        )

    # Marginally profitable - stay safe, wait long
    if 0 < pnl_with_gas < min_expected_pnl:
        return TradeDecision(
            safe_mode=True,
            no_wait=False,
            short_wait=False,
            long_wait=True
        )

    # Negative P&L - stay safe, wait long
    return TradeDecision(
        safe_mode=True,
        no_wait=False,
        short_wait=False,
        long_wait=True
    )


def calculate_expected_pnl(
    deposit_amount: float,
    deposit_returned: float,
    paired_returned: float,
    binance_price: float,
    taker_fee: float,
    gas_cost: float,
    total_value_in_bot: float
) -> PnLResult:
    """
    Calculate expected profit/loss from a trade.

    Args:
        deposit_amount: Amount deposited into vault (no decimals)
        deposit_returned: Amount of deposit token returned
        paired_returned: Amount of paired token received
        binance_price: Current Binance price
        taker_fee: Binance taker fee (not used in test trade calc, kept for consistency)
        gas_cost: Total gas cost in deposit token units
        total_value_in_bot: Total capital in the bot for percentage calculation

    Returns:
        PnLResult with raw pnl, pnl after gas, percentage, and realized discrepancy
    """
    # What we'd get selling on Binance (at current price, assuming instant execution)
    get_deposit_binance = paired_returned * binance_price

    # Total value left after trade
    deposit_left = deposit_returned + get_deposit_binance
    paired_left = paired_returned - paired_returned  # We sell all paired tokens
    total_value_left = deposit_left + paired_left * binance_price

    # P&L calculation
    pnl = total_value_left - deposit_amount
    pnl_pct = (pnl / total_value_in_bot) * 100 if total_value_in_bot > 0 else 0
    pnl_with_gas = pnl - gas_cost

    # Realized discrepancy: sell price / buy price - 1
    realized_buy_price = (deposit_amount - deposit_returned) / paired_returned if paired_returned > 0 else 0
    realized_sell_price = binance_price
    realized_discrepancy_pct = (realized_sell_price / realized_buy_price - 1) * 100 if realized_buy_price > 0 else 0

    return PnLResult(
        pnl=pnl,
        pnl_with_gas=pnl_with_gas,
        pnl_pct=pnl_pct,
        realized_discrepancy_pct=realized_discrepancy_pct
    )


def plan_orders(
    paired_needed: float,
    paired_available: float,
    taker_fee: float,
    min_notional: float,
    price: float
) -> OrderPlan:
    """
    Plan how to execute sell orders given available balance.

    Args:
        paired_needed: Amount of paired token to sell
        paired_available: Amount available on exchange
        taker_fee: Exchange taker fee
        min_notional: Minimum order value in quote currency
        price: Current price for notional calculation

    Returns:
        OrderPlan with order type, quantities, and rebalance flag
    """
    # Account for fees when checking if we have enough
    needed_with_buffer = paired_needed * (1 + taker_fee)

    # Case 1: Enough balance for single order
    if needed_with_buffer <= paired_available:
        return OrderPlan(
            order_type='single',
            quantities=(paired_needed,),
            needs_rebalance_first=False
        )

    # Case 2: Need to split or wait
    trade_fees = paired_available * taker_fee
    first_trade_amount = paired_available - trade_fees
    second_trade_amount = paired_needed - first_trade_amount

    first_notional = first_trade_amount * price
    second_notional = second_trade_amount * price

    # Both parts above minimum - can split
    if first_notional > min_notional and second_notional > min_notional:
        return OrderPlan(
            order_type='split',
            quantities=(first_trade_amount, second_trade_amount),
            needs_rebalance_first=False
        )

    # One or both below minimum - need to rebalance and do single order
    return OrderPlan(
        order_type='wait_then_single',
        quantities=(paired_needed,),
        needs_rebalance_first=True
    )
