"""
Typed execution result contracts for RPC action port.
"""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ExcessDepositTransferExecutionResult:
    """
    Effectful execution result for wallet->exchange excess transfer.
    """

    action: str
    reason: str
    submitted: bool
    amount_with_decimals: int
    sent_usd: float
    wallet_usd: float
    effective_max_usd: float
    threshold_usd: float
    token_price_usd: float


@dataclass(frozen=True)
class DepositToBinanceExecutionResult:
    """
    Effectful execution result for wallet->exchange transfer.
    """

    action: str
    reason: str
    submitted: bool
    deposit_or_paired: str
    token_name: str
    amount_with_decimals: int
    amount_token: float
    notional_in_deposit: float
    unwrap_submitted: bool
    raw: Any | None


@dataclass(frozen=True)
class ApproveDepositTokenExecutionResult:
    """
    Effectful execution result for deposit-token approval.
    """

    action: str
    reason: str
    submitted: bool
    amount_with_decimals: int
    amount_token: float
    raw: Any | None


@dataclass(frozen=True)
class WrappedNativeDepositSyncExecutionResult:
    """
    Effectful execution result for syncing native gas balance into wrapped deposit token.
    """

    action: str
    reason: str
    submitted: bool
    amount_with_decimals: int
    amount_token: float
    waited_for_incoming: bool
    raw: Any | None
