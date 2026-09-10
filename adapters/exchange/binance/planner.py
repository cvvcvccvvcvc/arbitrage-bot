"""
Pure plan-phase helpers for Binance execution and capital sync.
"""

from decimal import Decimal, ROUND_DOWN
import math

from domain.models.exchange import (
    HedgeSellDecision,
    OrderRequest,
    RebalanceWithdrawDecision,
    SellRouteLeg,
    SellRoutePlan,
    SymbolMeta,
    WithdrawDecision,
)
from domain.planners.market_sell_quote import normalize_market_sell_quantity


def floor_to_step(qty: Decimal, step: Decimal) -> Decimal:
    if step == 0:
        return qty
    n = (qty / step).to_integral_value(rounding=ROUND_DOWN)
    return (n * step).normalize()


def round_quote(qty: Decimal, quote_precision: int) -> Decimal:
    q = Decimal("1e-" + str(quote_precision))
    return qty.quantize(q, rounding=ROUND_DOWN)


def floor_legacy(value: float, precision: int) -> float:
    """Preserve historical Binance withdraw rounding semantics."""
    return (int(value * 10**precision - 1)) / 10**precision


def build_market_order_request(
    symbol_meta: SymbolMeta,
    amount_to_sell: Decimal,
    asset_to_sell: str,
) -> OrderRequest:
    qty = round_quote(amount_to_sell, symbol_meta.quote_precision)

    if asset_to_sell == symbol_meta.base_asset:
        adj_qty = normalize_market_sell_quantity(qty, symbol_meta)
        return OrderRequest(
            symbol=symbol_meta.symbol,
            side="SELL",
            quantity=format(adj_qty, "f"),
            quote_order_qty=None,
            sold_asset=symbol_meta.base_asset,
            received_asset=symbol_meta.quote_asset,
        )

    if asset_to_sell == symbol_meta.quote_asset:
        return OrderRequest(
            symbol=symbol_meta.symbol,
            side="BUY",
            quantity=None,
            quote_order_qty=format(qty, "f"),
            sold_asset=symbol_meta.quote_asset,
            received_asset=symbol_meta.base_asset,
        )

    raise ValueError(f"Asset {asset_to_sell} not in trading pair {symbol_meta.symbol}")


def plan_withdraw_for_policy_sync(
    *,
    wallet_balance: float,
    target_usd: float,
    binance_balance: float,
    price_usd: float,
    deadband_usd: float = 100.0,
    min_withdraw_usd: float = 100.0,
    precision: int = 6,
) -> WithdrawDecision:
    if price_usd <= 0:
        return WithdrawDecision(
            action="skip",
            reason="invalid_price",
            token_amount=0.0,
            usd_amount=0.0,
        )

    balance_binance = math.floor(max(binance_balance, 0.0) * 10**precision) / 10**precision
    effective_target_token = target_usd / price_usd

    need_withdraw_token = effective_target_token - wallet_balance
    if need_withdraw_token <= 0:
        return WithdrawDecision(
            action="skip",
            reason="target_reached",
            token_amount=0.0,
            usd_amount=0.0,
        )

    need_withdraw_usd = need_withdraw_token * price_usd
    if need_withdraw_usd < deadband_usd:
        return WithdrawDecision(
            action="skip",
            reason="below_deadband",
            token_amount=0.0,
            usd_amount=need_withdraw_usd,
        )

    token_amount = min(need_withdraw_token, balance_binance)
    token_amount = math.floor(max(token_amount, 0.0) * 10**precision) / 10**precision
    if token_amount <= 0:
        return WithdrawDecision(
            action="skip",
            reason="insufficient_binance_balance",
            token_amount=0.0,
            usd_amount=0.0,
        )

    usd_amount = token_amount * price_usd
    remaining_usd = (balance_binance - token_amount) * price_usd
    if 0 < remaining_usd < deadband_usd:
        token_amount = floor_legacy(balance_binance, precision)
        usd_amount = token_amount * price_usd

    if usd_amount < min_withdraw_usd:
        return WithdrawDecision(
            action="skip",
            reason="below_min_withdraw",
            token_amount=token_amount,
            usd_amount=usd_amount,
        )

    return WithdrawDecision(
        action="withdraw",
        reason="ok",
        token_amount=token_amount,
        usd_amount=usd_amount,
    )


def plan_spot_hedge_sell(
    *,
    wallet_paired_balance: float,
    spot_paired_balance: float,
    futures_paired_balance: float,
    spot_price: float,
    min_notional_usd: float = 6.0,
    precision: int = 4,
) -> HedgeSellDecision:
    if spot_price <= 0:
        return HedgeSellDecision(
            action="skip",
            reason="invalid_price",
            quantity=0.0,
            notional_usd=0.0,
        )

    position_diff = spot_paired_balance + wallet_paired_balance + futures_paired_balance
    notional_usd = position_diff * spot_price
    quantity = math.floor(max(position_diff, 0.0) * 10**precision) / 10**precision

    if quantity <= 0:
        return HedgeSellDecision(
            action="skip",
            reason="non_positive_diff",
            quantity=0.0,
            notional_usd=notional_usd,
        )

    if notional_usd <= min_notional_usd:
        return HedgeSellDecision(
            action="skip",
            reason="below_min_notional",
            quantity=quantity,
            notional_usd=notional_usd,
        )

    return HedgeSellDecision(
        action="sell",
        reason="ok",
        quantity=quantity,
        notional_usd=notional_usd,
    )


def plan_market_sell_route(
    *,
    symbol: str,
    paired_token_name: str,
    additional_pair,
    main_pair,
    additional_token_name,
    taker_fee_main: float = 0.0,
    taker_fee_additional: float = 0.0,
) -> SellRoutePlan:
    # Fee is modeled in trade planning. Execution should forward full proceeds
    # between legs and let Binance charge commission according to account settings.
    del taker_fee_main, taker_fee_additional

    if additional_pair:
        if not main_pair:
            raise ValueError("main_pair is required when additional_pair is enabled")
        if not additional_token_name:
            raise ValueError("additional_token_name is required when additional_pair is enabled")
        return SellRoutePlan(
            legs=(
                SellRouteLeg(
                    symbol=str(main_pair),
                    asset_to_sell=paired_token_name,
                    amount_source="input",
                    amount_multiplier=1.0,
                ),
                SellRouteLeg(
                    symbol=str(additional_pair),
                    asset_to_sell=str(additional_token_name),
                    amount_source="previous_received",
                    amount_multiplier=1.0,
                ),
            )
        )

    return SellRoutePlan(
        legs=(
            SellRouteLeg(
                symbol=symbol.upper(),
                asset_to_sell=paired_token_name,
                amount_source="input",
                amount_multiplier=1.0,
            ),
        )
    )


def plan_withdraw_for_rebalance(
    *,
    wallet_balance: float,
    target_token_balance: float,
    binance_balance: float,
    token_price_usd: float,
    min_withdraw_usd: float = 500.0,
    precision: int = 6,
) -> RebalanceWithdrawDecision:
    balance_binance = floor_legacy(binance_balance, precision)
    need_withdraw = target_token_balance - wallet_balance
    token_amount = min(need_withdraw, balance_binance)
    token_amount = floor_legacy(token_amount, precision)
    usd_amount = token_amount * token_price_usd

    if token_amount <= 0:
        return RebalanceWithdrawDecision(
            action="skip",
            reason="non_positive_amount",
            token_amount=token_amount,
            usd_amount=usd_amount,
            need_withdraw=need_withdraw,
            balance_binance=balance_binance,
        )

    remaining_usd = (balance_binance - token_amount) * token_price_usd
    if usd_amount > min_withdraw_usd and 0 < remaining_usd < min_withdraw_usd:
        token_amount = floor_legacy(balance_binance, precision)
        usd_amount = token_amount * token_price_usd

    if usd_amount <= min_withdraw_usd:
        return RebalanceWithdrawDecision(
            action="skip",
            reason="below_min_withdraw",
            token_amount=token_amount,
            usd_amount=usd_amount,
            need_withdraw=need_withdraw,
            balance_binance=balance_binance,
        )

    return RebalanceWithdrawDecision(
        action="withdraw",
        reason="ok",
        token_amount=token_amount,
        usd_amount=usd_amount,
        need_withdraw=need_withdraw,
        balance_binance=balance_binance,
    )
