"""
Typed contracts for trade execution planning.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class TradeAmountPlan:
    action: Literal["skip", "execute"]
    reason: str
    amount_with_decimals: int
    amount_token: float

