"""Runtime DTOs shared by orchestration, adapters, and logging."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TradeInfo:
    """Result of on-chain trade cycle (deposit + withdraw)."""

    deposit_returned: float
    paired_returned: float
    realized_price: float
    deposit_receipt: dict[str, Any]
    withdraw_receipt: dict[str, Any]


@dataclass(frozen=True)
class BalanceSnapshot:
    """Explicit balance snapshot for trade logging."""

    paired_futures: float
    paired_spot: float
    deposit_spot: float
    wallet_paired: float

