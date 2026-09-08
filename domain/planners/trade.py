"""
Pure planning calculations for pre-trade decision making.

This module is intentionally side-effect-free to keep plan logic testable.
"""


def compute_net_sell_price(binance_price: float, taker_fee: float) -> float:
    """Price we can realize on Binance after taker fee."""
    return binance_price * (1 - taker_fee)


def compute_signed_discrepancy(base_price: float, compare_price: float) -> float:
    """
    Signed discrepancy in percent: positive when compare_price is better than base_price.
    """
    if base_price <= 0:
        return 0.0
    return (compare_price / base_price - 1) * 100


def compute_sim_pnl_pct(
    deposit_returned: float,
    paired_returned: float,
    sim_amount: float,
    net_sell_price: float
) -> float:
    """Simulation P&L in deposit-token percent for the simulated amount."""
    if sim_amount <= 0:
        return 0.0
    total_back = deposit_returned + paired_returned * net_sell_price
    return (total_back / sim_amount) - 1


def scale_pnl_usd(
    pnl_pct: float,
    target_amount: float,
    deposit_price_usd: float,
    gas_usd: float
) -> tuple[float, float]:
    """Scale percentage P&L to USD notional and subtract gas baseline."""
    gross = pnl_pct * target_amount * deposit_price_usd
    after_gas = gross - gas_usd
    return gross, after_gas


def compute_expected_pnl_usd(
    *,
    deposit_returned: float,
    market_sell_gross_quote: float,
    market_sell_net_quote: float,
    trade_amount: float,
    deposit_price_usd: float,
    gas_usd: float,
    latency_risk_bps: float,
) -> tuple[float, float, float]:
    """Return gross PnL, latency reserve, and final expected PnL in USD."""
    if trade_amount <= 0:
        raise ValueError("Trade amount must be positive")
    if deposit_price_usd <= 0:
        raise ValueError("Deposit-token USD price must be positive")
    if gas_usd < 0:
        raise ValueError("Gas cost cannot be negative")
    if latency_risk_bps < 0:
        raise ValueError("Latency risk cannot be negative")

    gross_pnl_usd = (
        deposit_returned + market_sell_net_quote - trade_amount
    ) * deposit_price_usd
    latency_risk_usd = (
        market_sell_gross_quote
        * deposit_price_usd
        * latency_risk_bps
        / 10_000
    )
    expected_after_costs_usd = gross_pnl_usd - gas_usd - latency_risk_usd
    return gross_pnl_usd, latency_risk_usd, expected_after_costs_usd


def passes_discrepancy_gate(discrepancy: float, threshold: float) -> bool:
    """Plan proceeds only when signed discrepancy is strictly above threshold."""
    return discrepancy > threshold


def passes_pnl_gate(pnl_usd_after_gas: float, min_expected_pnl: float) -> bool:
    """Plan proceeds only when scaled P&L passes configured minimum."""
    return pnl_usd_after_gas >= min_expected_pnl
