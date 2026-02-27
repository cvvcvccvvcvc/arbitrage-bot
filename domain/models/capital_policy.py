"""Typed contracts for capital-policy target update decisions."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class CapitalPolicyUpdateDecision:
    action: Literal["apply", "skip"]
    reason: str
    current_target: float
    new_target: float
    change_pct: float

