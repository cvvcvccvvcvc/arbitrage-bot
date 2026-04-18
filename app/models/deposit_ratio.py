"""Runtime DTOs for deposit-ratio measurements."""

from dataclasses import dataclass


@dataclass(frozen=True)
class DepositRatioSnapshot:
    deposit_ratio: float
    vault_deposit_amount: float
    vault_paired_amount: float
    paired_price_in_deposit: float
