"""Typed on-chain state used by local vault sizing."""

from dataclasses import dataclass


@dataclass(frozen=True)
class VaultPlanningSnapshot:
    block_number: int
    oracle_config_block: int
    vault_deposit_amount: float
    vault_paired_amount: float
    pool_spot_price: float
    spot_tick_price: float
    twap_price: float
    aux_twap_price: float
    valuation_price: float
    twap_period: int
    aux_twap_period: int
    captured_at_monotonic: float
