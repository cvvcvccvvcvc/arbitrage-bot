"""
Typed contracts for reset-state planning and execution.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ResetStateSnapshot:
    is_wrapped_native_paired_token: bool


@dataclass(frozen=True)
class ResetStatePlan:
    action: Literal["run"]
    reason: str
    should_top_up_gas: bool


@dataclass(frozen=True)
class ResetStateExecutionResult:
    action: str
    reason: str
    submitted: bool
    state: str | bool

