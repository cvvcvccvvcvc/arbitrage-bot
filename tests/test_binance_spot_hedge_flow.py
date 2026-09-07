import pytest
from unittest.mock import Mock

from domain.models.exchange import SellExecutionResult
from domain.models.spot_hedge import SpotHedgePlan
from app.services.spot_hedge_action_service import SpotHedgeActionService
from adapters.exchange.binance.binance_trading_service import BinanceTradingService


def test_failed_conversion_is_not_rebalanced_or_reported_as_completed_hedge():
    client = BinanceTradingService.__new__(BinanceTradingService)
    client.deposit_token_name = "USDC"
    client.paired_token_name = "THE"
    client.get_price = lambda specific_symbol=None: 10.0
    client.get_balance = lambda asset, spot_or_futures="spot", **kwargs: 5 if spot_or_futures == "spot" else 0
    client.market_sell = Mock(return_value=SellExecutionResult(
        5, 0, "THE", "USDC", {"orderId": 1}, skip_reason="route_leg_2_incomplete",
    ))
    rebalance = Mock()
    service = SpotHedgeActionService(
        exchange=client, rebalance_with_result_fn=rebalance,
        sleep_fn=Mock(), balance_wait_timeout_sec=10,
    )

    result = service.execute(SpotHedgePlan("hedge", "test", 0))

    assert result.state == "changed"
    assert result.submitted is True
    assert result.reason == "sell_failed:route_leg_2_incomplete"
    client.market_sell.assert_called_once_with(quantity=5)
    rebalance.assert_not_called()


def test_spot_hedge_plan_and_execute_sell_flow():
    client = BinanceTradingService.__new__(BinanceTradingService)
    client.deposit_token_name = "USDC"
    client.paired_token_name = "THE"

    def _get_balance(deposit_or_paired, spot_or_futures="spot", specific_symbol=None):
        if deposit_or_paired == "paired" and spot_or_futures == "spot":
            return 5.0
        if deposit_or_paired == "paired" and spot_or_futures == "futures":
            return -6.5
        raise AssertionError("unexpected get_balance call")

    sell_calls = []

    client.get_balance = _get_balance
    client.get_price = lambda specific_symbol=None: 10.0
    client.market_sell = lambda quantity: sell_calls.append(quantity) or SellExecutionResult(
        sold=quantity,
        received=quantity * 10.0,
        sold_asset="THE",
        received_asset="USDC",
        raw={"id": 1},
    )

    decision = client.plan_spot_hedge_sell_if_needed(wallet_paired_balance=3.0)
    assert decision.action == "sell"
    assert decision.quantity == pytest.approx(1.5)
    assert decision.notional_usd == pytest.approx(15.0)

    result = client.execute_spot_hedge_sell(decision)
    assert result.submitted is True
    assert result.action == "sell"
    assert result.remaining_quantity == pytest.approx(0.0)
    assert len(sell_calls) == 1
    assert sell_calls[0] == pytest.approx(1.5)
    assert result.sell_result is not None
    assert result.sell_result.sold == pytest.approx(1.5)


def test_spot_hedge_execute_sells_only_available_spot_balance():
    client = BinanceTradingService.__new__(BinanceTradingService)
    client.deposit_token_name = "USDC"
    client.paired_token_name = "THE"

    def _get_balance(deposit_or_paired, spot_or_futures="spot", specific_symbol=None):
        if deposit_or_paired == "paired" and spot_or_futures == "spot":
            return 5.0
        if deposit_or_paired == "paired" and spot_or_futures == "futures":
            return -1.0
        raise AssertionError("unexpected get_balance call")

    sell_calls = []

    client.get_balance = _get_balance
    client.get_price = lambda specific_symbol=None: 10.0
    client.market_sell = lambda quantity: sell_calls.append(quantity) or SellExecutionResult(
        sold=quantity,
        received=quantity * 10.0,
        sold_asset="THE",
        received_asset="USDC",
        raw={"id": 1},
    )

    decision = client.plan_spot_hedge_sell_if_needed(wallet_paired_balance=3.0)
    assert decision.action == "sell"
    assert decision.quantity == pytest.approx(7.0)

    result = client.execute_spot_hedge_sell(decision)

    assert result.submitted is True
    assert result.action == "sell"
    assert result.reason == "partial_spot_only"
    assert result.remaining_quantity == pytest.approx(2.0)
    assert len(sell_calls) == 1
    assert sell_calls[0] == pytest.approx(5.0)


def test_spot_hedge_wrapper_skips_when_no_positive_diff():
    client = BinanceTradingService.__new__(BinanceTradingService)
    client.deposit_token_name = "USDC"
    client.paired_token_name = "THE"
    client.get_balance = (
        lambda deposit_or_paired, spot_or_futures="spot", specific_symbol=None: 0.0
        if deposit_or_paired == "paired"
        else (_ for _ in ()).throw(AssertionError("unexpected asset"))
    )
    client.get_price = lambda specific_symbol=None: 10.0
    client.market_sell = lambda quantity: (_ for _ in ()).throw(
        AssertionError("market_sell should not be called for skip path")
    )

    result = client.sell_spot_if_needed(wallet_paired_balance=0.0)
    assert result.action == "skip"
    assert result.reason == "non_positive_diff"
    assert result.submitted is False
    assert result.sell_result is None


def test_spot_hedge_non_stable_uses_deposit_usd_price_with_usdc_fallback():
    client = BinanceTradingService.__new__(BinanceTradingService)
    client.deposit_token_name = "ETH"
    client.paired_token_name = "THE"

    def _get_balance(deposit_or_paired, spot_or_futures="spot", specific_symbol=None):
        if deposit_or_paired == "paired" and spot_or_futures == "spot":
            return 5.0
        if deposit_or_paired == "paired" and spot_or_futures == "futures":
            return -6.5
        raise AssertionError("unexpected get_balance call")

    price_calls = []

    def _get_price(specific_symbol=None):
        price_calls.append(specific_symbol)
        if specific_symbol is None:
            return 0.005  # THEETH
        if specific_symbol == "ETHUSDT":
            raise RuntimeError("ETHUSDT unavailable")
        if specific_symbol == "ETHUSDC":
            return 2000.0
        raise AssertionError(f"unexpected symbol {specific_symbol}")

    client.get_balance = _get_balance
    client.get_price = _get_price
    client.market_sell = lambda quantity: (_ for _ in ()).throw(
        AssertionError("market_sell should not be called in planning test")
    )

    decision = client.plan_spot_hedge_sell_if_needed(wallet_paired_balance=3.0)
    assert decision.action == "sell"
    assert decision.quantity == pytest.approx(1.5)
    assert decision.notional_usd == pytest.approx(15.0)
    assert "ETHUSDT" in price_calls
    assert "ETHUSDC" in price_calls
