"""
Exchange capability contracts (ports) for dependency inversion.
"""

from typing import Any, Protocol, runtime_checkable

from domain.models.exchange import (
    DepositFundingExecutionResult,
    MarketExitContext,
    MarketExitQuote,
    MarketSellContext,
    MarketSellQuote,
    OrderFill,
    RebalanceWithdrawExecutionResult,
    SellExecutionResult,
    SpotHedgeSellExecutionResult,
    WithdrawDecision,
)


@runtime_checkable
class ExchangeReadPort(Protocol):
    taker_fee: float
    deposit_token_name: str
    paired_token_name: str
    symbol: str
    paired_futures_last: float
    paired_spot_last: float
    deposit_spot_last: float

    def get_price(self, specific_symbol: str | None = None) -> float: ...

    def get_best_bid_price(self) -> float: ...

    def get_best_market_exit_price(self) -> float: ...

    def get_market_sell_quote(self, paired_amount: float) -> MarketSellQuote: ...

    def get_market_sell_context(self) -> MarketSellContext: ...

    def refresh_market_sell_context(
        self,
        context: MarketSellContext,
    ) -> MarketSellContext: ...

    def quote_market_sell_context(
        self,
        context: MarketSellContext,
        paired_amount: float,
    ) -> MarketSellQuote: ...

    def get_market_exit_contexts(self) -> tuple[MarketExitContext, ...]: ...

    def refresh_market_exit_contexts(
        self,
        contexts: tuple[MarketExitContext, ...],
    ) -> tuple[MarketExitContext, ...]: ...

    def quote_market_exit_contexts(
        self,
        contexts: tuple[MarketExitContext, ...],
        paired_amount: float,
        *,
        deposit_price_usd: float,
        route_min_increment_usd: float,
    ) -> tuple[MarketExitQuote, dict[str, MarketExitQuote]]: ...

    def get_recent_1s_price_points(self, limit: int) -> tuple[tuple[float, float], ...]: ...

    def get_token_price_usd(self, token_name: str) -> float: ...

    def get_balance(
        self,
        deposit_or_paired,
        spot_or_futures: str = "spot",
        specific_symbol=None,
    ) -> float: ...

    def refresh_balance_cache(self) -> None: ...


@runtime_checkable
class ExchangeActionPort(Protocol):
    def market_sell(self, quantity: float, route_plan=None) -> SellExecutionResult: ...

    def deal_on_exchange(self, symbol: str, quantity: float, asset_to_sell: str) -> OrderFill: ...

    def withdraw_for_rebalance(
        self,
        deposit_or_paired,
        wallet_balance,
        max_deposit_amnt=None,
        retain_until_destination: bool = False,
    ) -> RebalanceWithdrawExecutionResult: ...

    def withdraw_for_policy_sync(
        self,
        deposit_or_paired,
        wallet_balance,
        target_usd,
        deadband_usd=100,
        min_withdraw_usd=100,
    ) -> dict[str, Any]: ...

    def plan_policy_sync_withdraw(
        self,
        deposit_or_paired,
        wallet_balance,
        target_usd,
        deadband_usd=100,
        min_withdraw_usd=100,
    ) -> WithdrawDecision: ...

    def execute_policy_sync_withdraw(
        self,
        decision: WithdrawDecision,
        retain_until_destination: bool = False,
    ) -> dict[str, Any]: ...

    def fund_deposit_token_for_policy_sync(
        self,
        *,
        amount_usd: float,
        min_order_usd: float = 10.0,
    ) -> DepositFundingExecutionResult: ...

    def hedge_spot_if_needed(self, wallet_paired_balance) -> SpotHedgeSellExecutionResult: ...

    def withdraw_asset(
        self,
        coin,
        amount,
        address=None,
        network=None,
        retain_until_destination: bool = False,
    ): ...

    def confirm_withdrawal_action(self, operation_id: str) -> None: ...


@runtime_checkable
class ExchangePort(ExchangeReadPort, ExchangeActionPort, Protocol):
    pass


@runtime_checkable
class ExchangeSellExecutionPort(Protocol):
    taker_fee: float
    paired_token_name: str
    deposit_token_name: str

    def get_price(self, specific_symbol: str | None = None) -> float: ...

    def get_balance(
        self,
        deposit_or_paired,
        spot_or_futures: str = "spot",
        specific_symbol=None,
    ) -> float: ...

    def market_sell(self, quantity: float, route_plan=None) -> SellExecutionResult: ...
