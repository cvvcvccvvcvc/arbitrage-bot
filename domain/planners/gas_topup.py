"""
Pure planner for gas top-up decisions.
"""

from domain.models.gas_topup import GasTopUpPlan, GasTopUpSnapshot

GAS_TOKEN_BY_NETWORK = {
    "BSC": "BNB",
    "SONIC": "S",
}


def resolve_gas_token(network: str) -> str | None:
    gas_token = GAS_TOKEN_BY_NETWORK.get(str(network).upper(), "ETH")
    if gas_token == "S":
        # Sonic gas top-up flow is intentionally disabled.
        return None
    return gas_token


def plan_gas_top_up(
    snapshot: GasTopUpSnapshot,
    *,
    threshold_default_usd: float = 1.5,
    threshold_sonic_usd: float = 0.2,
    purchase_usd: float = 9.0,
    exchange_reserve_factor: float = 0.901,
    withdraw_share: float = 0.7,
    withdraw_only_cap_factor: float = 0.95,
) -> GasTopUpPlan:
    if snapshot.gas_token is None:
        return GasTopUpPlan(
            action="skip",
            reason="unsupported_network_or_disabled",
            gas_token=None,
            gas_balance_usdt=0.0,
            threshold_usd=0.0,
            withdraw_share=withdraw_share,
        )

    gas_balance_usdt = snapshot.wallet_gas_balance * snapshot.gas_token_price_usdt
    threshold_usd = (
        threshold_sonic_usd if snapshot.gas_token == "S" else threshold_default_usd
    )
    if gas_balance_usdt >= threshold_usd:
        return GasTopUpPlan(
            action="skip",
            reason="sufficient_wallet_gas",
            gas_token=snapshot.gas_token,
            gas_balance_usdt=gas_balance_usdt,
            threshold_usd=threshold_usd,
            withdraw_share=withdraw_share,
        )

    exchange_gas_minimum = (
        purchase_usd / snapshot.gas_token_price_usdt * exchange_reserve_factor
    )
    if snapshot.exchange_gas_balance > exchange_gas_minimum:
        return GasTopUpPlan(
            action="withdraw_only",
            reason="sufficient_exchange_gas",
            gas_token=snapshot.gas_token,
            gas_balance_usdt=gas_balance_usdt,
            threshold_usd=threshold_usd,
            withdraw_share=withdraw_share,
            withdraw_cap_token=(
                purchase_usd
                / snapshot.gas_token_price_usdt
                * withdraw_only_cap_factor
            ),
        )

    if snapshot.exchange_usdt_balance > purchase_usd:
        return GasTopUpPlan(
            action="buy_then_withdraw",
            reason="buy_with_usdt",
            gas_token=snapshot.gas_token,
            gas_balance_usdt=gas_balance_usdt,
            threshold_usd=threshold_usd,
            withdraw_share=withdraw_share,
            buy_symbol=f"{snapshot.gas_token}USDT",
            buy_asset_to_sell="USDT",
            buy_quote_amount_usd=purchase_usd,
        )

    if snapshot.exchange_usdc_balance > purchase_usd:
        return GasTopUpPlan(
            action="buy_then_withdraw",
            reason="buy_with_usdc",
            gas_token=snapshot.gas_token,
            gas_balance_usdt=gas_balance_usdt,
            threshold_usd=threshold_usd,
            withdraw_share=withdraw_share,
            buy_symbol=f"{snapshot.gas_token}USDC",
            buy_asset_to_sell="USDC",
            buy_quote_amount_usd=purchase_usd,
        )

    return GasTopUpPlan(
        action="skip",
        reason="insufficient_exchange_usd",
        gas_token=snapshot.gas_token,
        gas_balance_usdt=gas_balance_usdt,
        threshold_usd=threshold_usd,
        withdraw_share=withdraw_share,
    )
