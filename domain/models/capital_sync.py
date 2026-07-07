"""
Typed contracts for capital sync planning and execution.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class CapitalSyncSnapshot:
    target_usd: float
    wallet_balance_token: float
    deposit_price_usd: float
    deadband_usd: float
    is_stable_deposit_token: bool


@dataclass(frozen=True)
class CapitalSyncPlan:
    action: Literal["skip", "send_excess", "withdraw_from_exchange"]
    reason: str
    target_usd: float
    wallet_balance_token: float
    wallet_usd: float
    delta_usd: float
    deadband_usd: float
    deposit_price_usd: float
    is_stable_deposit_token: bool
    flush_tail_below_threshold: bool = True


@dataclass(frozen=True)
class DepositFundingPlan:
    action: Literal["skip", "buy"]
    reason: str
    amount_usd: float
    missing_after_exchange_usd: float


@dataclass(frozen=True)
class CapitalSyncExecutionResult:
    action: str
    reason: str
    submitted: bool
    token_amount: float
    usd_amount: float
