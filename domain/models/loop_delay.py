"""Typed contracts for run-loop delay planning."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class LoopDelayPlan:
    reason: Literal["no_wait", "long_wait", "short_wait", "regular"]
    delay_seconds: float

