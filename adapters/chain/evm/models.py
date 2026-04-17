"""
Value objects for on-chain RPC planning.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ExcessDepositTransferPlan:
    """
    Plan for wallet->exchange excess deposit transfer.

    Amount fields:
    - amount_with_decimals: integer base units of deposit token.
    - sent_usd / wallet_usd: USD notional values.
    """

    action: str
    reason: str
    amount_with_decimals: int
    sent_usd: float
    wallet_usd: float
    effective_max_usd: float
    threshold_usd: float
    token_price_usd: float


@dataclass(frozen=True)
class WithdrawAmountsResolution:
    """
    Resolved withdraw token outputs in base units.

    source:
    - "events": on-chain transfer logs
    - "balances": wallet balance deltas
    - "none": no positive outputs detected
    """

    deposit_returned_with_decimals: int
    paired_returned_with_decimals: int
    source: str


@dataclass(frozen=True)
class TradeOutcomeMetrics:
    """
    Derived trade outcome metrics for logging/decision support.
    """

    realized_price: float
    paired_returned_h: float
    paired_returned_pct: float


@dataclass(frozen=True)
class WalletTokenTransferPlan:
    """
    Pure decision for transferring full wallet token balance to exchange.
    """

    action: str
    reason: str
    amount_with_decimals: int
    amount_token: float
    notional_in_deposit: float
    min_notional_in_deposit: float


@dataclass(frozen=True)
class NativeTokenTransferPlan:
    """
    Pure decision for sending native token amount to exchange while keeping reserve.
    """

    action: str
    reason: str
    amount_with_decimals: int
    amount_token: float
    balance_token: float
    balance_in_deposit: float
    reserve_in_deposit: float
    min_transfer_token: float


@dataclass(frozen=True)
class NativeWrapPlan:
    """
    Pure decision for wrapping native gas-token surplus into wrapped deposit token.
    """

    action: str
    reason: str
    amount_with_decimals: int
    amount_token: float
    balance_token: float
    reserve_token: float
