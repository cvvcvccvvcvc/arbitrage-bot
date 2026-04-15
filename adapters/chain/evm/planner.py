"""
Pure plan-phase helpers for on-chain RPC actions.
"""

from decimal import Decimal, ROUND_DOWN

from adapters.chain.evm.models import (
    ExcessDepositTransferPlan,
    NativeWrapPlan,
    NativeTokenTransferPlan,
    TradeOutcomeMetrics,
    WalletTokenTransferPlan,
    WithdrawAmountsResolution,
)


def normalize_trade_deposit_amount(
    deposit_token_amount,
    *,
    with_decimal: bool,
    deposit_token_decimals: int,
    max_human_precision: int = 6,
) -> int:
    """
    Normalize trade input amount to integer base units.

    Historical behavior is preserved:
    - with_decimal=True: cast directly to int
    - with_decimal=False: floor to up to 6 human decimals first, then scale
    """
    if with_decimal:
        return int(deposit_token_amount)

    precision = min(max_human_precision, deposit_token_decimals)
    quant = Decimal(f"1e-{precision}")
    amount = Decimal(str(deposit_token_amount)).quantize(quant, rounding=ROUND_DOWN)
    scale = Decimal(10) ** deposit_token_decimals
    return int((amount * scale).to_integral_value(rounding=ROUND_DOWN))


def plan_excess_deposit_transfer(
    *,
    wallet_balance_with_decimals: int,
    deposit_token_decimals: int,
    deposit_token_name: str,
    max_deposit_amnt: float,
    deposit_token_price_usd: float | None = None,
    threshold_usd: float = 50.0,
    flush_tail_below_threshold: bool = False,
) -> ExcessDepositTransferPlan:
    """
    Build a pure plan for sending wallet deposit-token excess to exchange.

    max_deposit_amnt and threshold_usd are treated as USD values.
    """
    wallet_balance_token = wallet_balance_with_decimals / 10**deposit_token_decimals

    token_name = str(deposit_token_name or "").upper()
    stable = token_name in {"USDT", "USDC"}

    if stable:
        effective_token_price_usd = 1.0
    elif deposit_token_price_usd is None:
        raise ValueError(
            f"deposit_token_price_usd required for non-stablecoin deposit token {deposit_token_name}"
        )
    else:
        effective_token_price_usd = float(deposit_token_price_usd)
        if effective_token_price_usd <= 0:
            raise ValueError(
                f"deposit_token_price_usd must be > 0 for non-stablecoin deposit token {deposit_token_name}"
            )

    wallet_usd = wallet_balance_token * effective_token_price_usd
    effective_max = float(max_deposit_amnt)
    excess_usd = wallet_usd - effective_max

    if flush_tail_below_threshold and effective_max == 0 and wallet_balance_with_decimals > 0:
        return ExcessDepositTransferPlan(
            action="send",
            reason="policy_zero_flush",
            amount_with_decimals=int(wallet_balance_with_decimals),
            sent_usd=float(wallet_usd),
            wallet_usd=float(wallet_usd),
            effective_max_usd=effective_max,
            threshold_usd=float(threshold_usd),
            token_price_usd=float(effective_token_price_usd),
        )

    if excess_usd <= threshold_usd:
        return ExcessDepositTransferPlan(
            action="skip",
            reason="below_threshold",
            amount_with_decimals=0,
            sent_usd=0.0,
            wallet_usd=float(wallet_usd),
            effective_max_usd=effective_max,
            threshold_usd=float(threshold_usd),
            token_price_usd=float(effective_token_price_usd),
        )

    send_usd = excess_usd
    if flush_tail_below_threshold:
        remainder_usd = wallet_usd - send_usd
        if 0 < remainder_usd < threshold_usd:
            send_usd += remainder_usd

    send_usd = min(send_usd, wallet_usd)
    if send_usd <= 0:
        return ExcessDepositTransferPlan(
            action="skip",
            reason="non_positive_send_usd",
            amount_with_decimals=0,
            sent_usd=0.0,
            wallet_usd=float(wallet_usd),
            effective_max_usd=effective_max,
            threshold_usd=float(threshold_usd),
            token_price_usd=float(effective_token_price_usd),
        )

    amount_with_decimals = int(send_usd / effective_token_price_usd * 10**deposit_token_decimals)
    amount_with_decimals = min(amount_with_decimals, int(wallet_balance_with_decimals))
    if amount_with_decimals <= 0:
        return ExcessDepositTransferPlan(
            action="skip",
            reason="zero_amount_after_rounding",
            amount_with_decimals=0,
            sent_usd=0.0,
            wallet_usd=float(wallet_usd),
            effective_max_usd=effective_max,
            threshold_usd=float(threshold_usd),
            token_price_usd=float(effective_token_price_usd),
        )

    sent_usd = amount_with_decimals / 10**deposit_token_decimals * effective_token_price_usd
    return ExcessDepositTransferPlan(
        action="send",
        reason="ok",
        amount_with_decimals=int(amount_with_decimals),
        sent_usd=float(sent_usd),
        wallet_usd=float(wallet_usd),
        effective_max_usd=effective_max,
        threshold_usd=float(threshold_usd),
        token_price_usd=float(effective_token_price_usd),
    )


def plan_wallet_token_transfer_to_exchange(
    *,
    token_balance_with_decimals: int,
    token_decimals: int,
    token_price_in_deposit: float,
    min_notional_in_deposit: float = 2.0,
) -> WalletTokenTransferPlan:
    """
    Plan full-balance wallet token transfer to exchange based on notional threshold.
    """
    amount_with_decimals = int(max(token_balance_with_decimals, 0))
    amount_token = amount_with_decimals / 10**token_decimals
    notional_in_deposit = amount_token * float(token_price_in_deposit)

    if notional_in_deposit <= float(min_notional_in_deposit):
        return WalletTokenTransferPlan(
            action="skip",
            reason="below_min_notional",
            amount_with_decimals=0,
            amount_token=0.0,
            notional_in_deposit=float(notional_in_deposit),
            min_notional_in_deposit=float(min_notional_in_deposit),
        )

    return WalletTokenTransferPlan(
        action="send",
        reason="ok",
        amount_with_decimals=amount_with_decimals,
        amount_token=float(amount_token),
        notional_in_deposit=float(notional_in_deposit),
        min_notional_in_deposit=float(min_notional_in_deposit),
    )


def plan_native_token_transfer_to_exchange(
    *,
    native_balance_with_decimals: int,
    token_decimals: int,
    token_price_in_deposit: float,
    reserve_in_deposit: float = 3.0,
    min_transfer_token: float = 1.0,
) -> NativeTokenTransferPlan:
    """
    Plan native token transfer to exchange while retaining reserve in deposit token.
    """
    price = float(token_price_in_deposit)
    if price <= 0:
        return NativeTokenTransferPlan(
            action="skip",
            reason="invalid_price",
            amount_with_decimals=0,
            amount_token=0.0,
            balance_token=0.0,
            balance_in_deposit=0.0,
            reserve_in_deposit=float(reserve_in_deposit),
            min_transfer_token=float(min_transfer_token),
        )

    native_balance = int(max(native_balance_with_decimals, 0))
    balance_token = native_balance / 10**token_decimals
    balance_in_deposit = balance_token * price
    amount_token = (balance_in_deposit - float(reserve_in_deposit)) / price

    if amount_token <= float(min_transfer_token):
        return NativeTokenTransferPlan(
            action="skip",
            reason="below_min_send_amount",
            amount_with_decimals=0,
            amount_token=0.0,
            balance_token=float(balance_token),
            balance_in_deposit=float(balance_in_deposit),
            reserve_in_deposit=float(reserve_in_deposit),
            min_transfer_token=float(min_transfer_token),
        )

    amount_with_decimals = int(amount_token * 10**token_decimals)
    if amount_with_decimals <= 0:
        return NativeTokenTransferPlan(
            action="skip",
            reason="zero_after_rounding",
            amount_with_decimals=0,
            amount_token=0.0,
            balance_token=float(balance_token),
            balance_in_deposit=float(balance_in_deposit),
            reserve_in_deposit=float(reserve_in_deposit),
            min_transfer_token=float(min_transfer_token),
        )

    final_amount_token = amount_with_decimals / 10**token_decimals
    return NativeTokenTransferPlan(
        action="send",
        reason="ok",
        amount_with_decimals=amount_with_decimals,
        amount_token=float(final_amount_token),
        balance_token=float(balance_token),
        balance_in_deposit=float(balance_in_deposit),
        reserve_in_deposit=float(reserve_in_deposit),
        min_transfer_token=float(min_transfer_token),
    )


def plan_wrap_native_surplus(
    *,
    native_balance_with_decimals: int,
    token_decimals: int,
    reserve_token: float,
) -> NativeWrapPlan:
    """
    Plan wrapping native-token surplus into wrapped deposit token while keeping gas reserve.
    """
    native_balance = int(max(native_balance_with_decimals, 0))
    scale = Decimal(10) ** token_decimals
    balance_token_dec = Decimal(native_balance) / scale
    reserve_token_dec = Decimal(str(reserve_token))
    amount_token_dec = balance_token_dec - reserve_token_dec

    if amount_token_dec <= 0:
        return NativeWrapPlan(
            action="skip",
            reason="within_reserve",
            amount_with_decimals=0,
            amount_token=0.0,
            balance_token=float(balance_token_dec),
            reserve_token=float(reserve_token),
        )

    amount_with_decimals = int(
        (amount_token_dec * scale).to_integral_value(rounding=ROUND_DOWN)
    )
    if amount_with_decimals <= 0:
        return NativeWrapPlan(
            action="skip",
            reason="zero_after_rounding",
            amount_with_decimals=0,
            amount_token=0.0,
            balance_token=float(balance_token_dec),
            reserve_token=float(reserve_token),
        )

    final_amount_token = Decimal(amount_with_decimals) / scale
    return NativeWrapPlan(
        action="wrap",
        reason="ok",
        amount_with_decimals=amount_with_decimals,
        amount_token=float(final_amount_token),
        balance_token=float(balance_token_dec),
        reserve_token=float(reserve_token),
    )


def resolve_withdraw_amounts(
    *,
    event_deposit_returned_with_decimals: int,
    event_paired_returned_with_decimals: int,
    balance_deposit_before_with_decimals: int,
    balance_paired_before_with_decimals: int,
    balance_deposit_after_with_decimals: int,
    balance_paired_after_with_decimals: int,
) -> WithdrawAmountsResolution:
    """
    Resolve withdraw outputs from events first, then balance deltas as fallback.
    """
    event_dep = int(max(event_deposit_returned_with_decimals, 0))
    event_pair = int(max(event_paired_returned_with_decimals, 0))
    if event_dep > 0 or event_pair > 0:
        return WithdrawAmountsResolution(
            deposit_returned_with_decimals=event_dep,
            paired_returned_with_decimals=event_pair,
            source="events",
        )

    delta_dep = int(
        max(
            int(balance_deposit_after_with_decimals) - int(balance_deposit_before_with_decimals),
            0,
        )
    )
    delta_pair = int(
        max(
            int(balance_paired_after_with_decimals) - int(balance_paired_before_with_decimals),
            0,
        )
    )
    if delta_dep > 0 or delta_pair > 0:
        return WithdrawAmountsResolution(
            deposit_returned_with_decimals=delta_dep,
            paired_returned_with_decimals=delta_pair,
            source="balances",
        )

    return WithdrawAmountsResolution(
        deposit_returned_with_decimals=0,
        paired_returned_with_decimals=0,
        source="none",
    )


def compute_trade_outcome_metrics(
    *,
    deposit_in_with_decimals: int,
    deposit_returned_with_decimals: int,
    paired_returned_with_decimals: int,
    deposit_token_decimals: int,
    paired_token_decimals: int,
    pool_price: float,
) -> TradeOutcomeMetrics:
    """
    Compute realized price and paired-return share from raw base-unit amounts.
    """
    paired_returned_h = paired_returned_with_decimals / 10**paired_token_decimals
    if paired_returned_h > 0:
        realized_price = (
            (deposit_in_with_decimals - deposit_returned_with_decimals) / 10**deposit_token_decimals
        ) / paired_returned_h
    else:
        realized_price = float("inf")

    paired_returned_in_deposit = paired_returned_h * pool_price
    denominator = (
        deposit_returned_with_decimals / 10**deposit_token_decimals
        + paired_returned_in_deposit
    )
    paired_returned_pct = (
        paired_returned_in_deposit / denominator * 100 if denominator > 0 else 0.0
    )

    return TradeOutcomeMetrics(
        realized_price=float(realized_price),
        paired_returned_h=float(paired_returned_h),
        paired_returned_pct=float(paired_returned_pct),
    )
