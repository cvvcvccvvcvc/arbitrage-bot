"""
Typed contracts for gas top-up planning and execution.
"""

from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class GasTopUpSnapshot:
    network: str
    gas_token: str | None
    wallet_gas_balance: float
    gas_token_price_usdt: float
    exchange_gas_balance: float
    exchange_usdt_balance: float
    exchange_usdc_balance: float


@dataclass(frozen=True)
class GasTopUpPlan:
    action: Literal["skip", "withdraw_only", "buy_then_withdraw"]
    reason: str
    gas_token: str | None
    gas_balance_usdt: float
    threshold_usd: float
    withdraw_share: float
    withdraw_cap_token: float | None = None
    buy_symbol: str | None = None
    buy_asset_to_sell: str | None = None
    buy_quote_amount_usd: float = 0.0


@dataclass(frozen=True)
class GasTopUpExecutionResult:
    action: str
    reason: str
    submitted: bool
    gas_token: str | None
    buy_submitted: bool
    bought_amount: float
    withdraw_amount: float
    raw_buy: Any | None
    raw_withdraw: Any | None
