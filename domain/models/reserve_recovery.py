"""
Typed contracts for reserve-state planning and recovery execution.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ReserveStateSnapshot:
    deposit_balance_wallet: float
    paired_balance_exchange: float
    paired_price_in_deposit: float
    min_deposit_wallet_to_rebalance: float
    min_paired_pct_binance: float


@dataclass(frozen=True)
class ReserveRecoveryPlan:
    action: Literal["ok", "rebalance"]
    reason: str
    deposit_balance_wallet: float
    paired_balance_in_deposit: float
    paired_pct: float
    wallet_ok: bool
    paired_pct_ok: bool


@dataclass(frozen=True)
class ReserveRecoveryExecutionResult:
    action: str
    reason: str
    submitted: bool
    state: str | bool

