"""
Typed contracts for vault-slot readiness planning.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class VaultSlotReadinessPlan:
    action: Literal["ready", "rediscover", "not_ready"]
    reason: str
    elapsed_seconds: float


@dataclass(frozen=True)
class VaultSlotState:
    supply_slot: int | None
    balance_slot: int | None
    last_slot_discovery_attempt: float
