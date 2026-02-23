"""
Typed contracts for pre-trade gate planning.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class DepositRatioDecision:
    action: Literal["continue", "sleep_and_skip"]
    reason: str
    sleep_seconds: int


@dataclass(frozen=True)
class WalletMinimumDecision:
    action: Literal["continue", "force_reset_retry", "long_wait_skip"]
    reason: str


@dataclass(frozen=True)
class WalletMinimumExecutionResult:
    action: Literal["continue", "force_reset_retry", "long_wait_skip"]
    reason: str
    should_stop: bool
    new_balance_state: str | bool | None
    set_no_wait: bool | None
    set_long_wait: bool | None


@dataclass(frozen=True)
class UnhealthyBalanceRecoveryDecision:
    action: Literal["continue", "retry_rebalance"]
    reason: str


@dataclass(frozen=True)
class UnhealthyBalanceRecoveryExecutionResult:
    action: Literal["continue", "retry_rebalance"]
    reason: str
    should_stop: bool
    set_long_wait: bool
    new_balance_state: str | bool | None
