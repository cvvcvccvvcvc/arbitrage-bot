"""
Typed models for LP unwind planning and execution.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class LpUnwindSnapshot:
    lp_balance_with_decimals: int
    min_lp_balance_with_decimals: float


@dataclass(frozen=True)
class LpUnwindPlan:
    action: Literal["skip", "withdraw_and_sell"]
    reason: str
    lp_balance_with_decimals: int


@dataclass(frozen=True)
class LpUnwindExecutionResult:
    action: Literal["skip", "withdraw_and_sell"]
    reason: str
    submitted: bool
    paired_returned_with_decimals: int
    sell_attempted: bool
