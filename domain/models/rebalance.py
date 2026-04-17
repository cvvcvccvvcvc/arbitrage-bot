"""
Typed models for rebalance planning and execution.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class RebalanceSnapshot:
    only_deposit: bool
    is_stable_deposit_token: bool
    wallet_balance_token: float
    max_deposit_amnt: float


@dataclass(frozen=True)
class RebalancePlan:
    action: Literal["paired_only", "paired_and_deposit"]
    reason: str
    requires_deposit_price_usd: bool
    wallet_balance_token: float
    max_deposit_amnt: float


@dataclass(frozen=True)
class RebalanceExecutionResult:
    action: Literal["paired_only", "paired_and_deposit"]
    reason: str
    submitted: bool
    paired_sent_amount_token: float = 0.0
