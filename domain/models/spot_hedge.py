"""
Typed models for bot-level spot hedge flow.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class SpotHedgePlan:
    action: Literal["skip", "hedge"]
    reason: str
    wallet_paired_balance: float


@dataclass(frozen=True)
class SpotHedgeExecutionResult:
    action: Literal["skip", "hedge"]
    reason: str
    submitted: bool
    state: Literal["ok", "changed"]
