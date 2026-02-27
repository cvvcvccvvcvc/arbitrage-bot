"""
Typed contracts for volatility-gate planning and orchestration.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class VolatilityConditionCheck:
    """Pure volatility/TWAP condition decision."""

    should_skip: bool
    reason: str
    volatility: float
    twap: float


@dataclass(frozen=True)
class VolatilityWarmupPlan:
    action: Literal["skip_gate", "proceed", "sleep_then_proceed"]
    reason: str
    sleep_seconds: int


@dataclass(frozen=True)
class VolatilityGateResult:
    should_skip: bool
    reason: str
    first_step: bool
    last_vol: float
    last_twap: float
