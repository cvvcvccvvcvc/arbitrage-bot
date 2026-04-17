"""
RPC capability contracts (ports) for dependency inversion.
"""

from typing import Any, Protocol, runtime_checkable

from app.ports.rpc_models import (
    ApproveDepositTokenExecutionResult,
    DepositToBinanceExecutionResult,
    ExcessDepositTransferExecutionResult,
    WrappedNativeDepositSyncExecutionResult,
)
from app.models.trade_runtime import TradeInfo


@runtime_checkable
class RpcReadPort(Protocol):
    MY_ADDRESS: str
    SECOND_ADDRESS: str | None

    deposit_token_decimals: int
    paired_token_decimals: int
    lp_token_decimals: int

    paired_token_name: str
    paired_token_adress: str
    paired_token_contract: Any

    w3: Any
    vault_address: str
    vault_contract: Any

    paired_last: float

    def get_balance(self, deposit_or_paired): ...

    def get_price(self) -> float: ...

    def fetch_output(self, receipt) -> dict[str, int]: ...

    def get_total_amounts_in_vault(self) -> tuple[float, float]: ...

    def refresh_paired_cache(self) -> None: ...

    def get_secondary_paired_balance(self) -> int: ...

    def get_native_gas_balance(self) -> int: ...

    def is_wrapped_native_paired_token(self) -> bool: ...

    def is_wrapped_native_deposit_token(self) -> bool: ...

    def should_skip_gas_topup(self) -> bool: ...


@runtime_checkable
class RpcActionPort(Protocol):
    def trade(self, deposit_token_amount, with_decimal: bool = False) -> TradeInfo: ...

    def execute_deposit_to_binance(
        self,
        deposit_or_paired,
        deposit_token_price_usd: float | None = None,
    ) -> DepositToBinanceExecutionResult: ...

    def deposit_to_binance(
        self,
        deposit_or_paired,
        deposit_token_price_usd: float | None = None,
    ) -> DepositToBinanceExecutionResult: ...

    def execute_excess_deposit_transfer(
        self,
        max_deposit_amnt,
        deposit_token_price_usd=None,
        threshold_usd=50,
        flush_tail_below_threshold: bool = False,
    ) -> ExcessDepositTransferExecutionResult: ...

    def send_excess_deposit_to_binance(
        self,
        max_deposit_amnt,
        deposit_token_price_usd=None,
        threshold_usd=50,
        flush_tail_below_threshold: bool = False,
    ) -> bool: ...

    def execute_approve_deposit_token(self, amount=None) -> ApproveDepositTokenExecutionResult: ...

    def approve_deposit_token(self, amount=None) -> ApproveDepositTokenExecutionResult: ...

    def execute_sync_wrapped_native_deposit(
        self,
        *,
        native_balance_before_with_decimals: int | None = None,
        wait_for_incoming: bool = False,
        timeout_sec: int = 120,
        poll_sec: int = 2,
    ) -> WrappedNativeDepositSyncExecutionResult: ...

    def withdraw_lp(self, lp_amount_with_decimals): ...


@runtime_checkable
class RpcPort(RpcReadPort, RpcActionPort, Protocol):
    pass
