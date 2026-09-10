from decimal import Decimal
from types import SimpleNamespace

import pytest

from adapters.exchange.binance.binance_action_service import BinanceActionService
from adapters.exchange.binance.binance_executor import BinanceOrderExecutor
from adapters.exchange.binance.binance_gateway import BinanceGateway
from app.ports.rpc_models import WrappedNativeDepositSyncExecutionResult
from app.services.capital_sync_action_service import CapitalSyncActionService
from app.services.capital_sync_orchestrator import CapitalSyncOrchestrator
from domain.models.exchange import (
    ExchangeFee,
    OrderFill,
    SellRouteLeg,
    SellRoutePlan,
    SymbolMeta,
)


def test_market_sell_direct_pair_uses_single_leg_plan():
    client = BinanceActionService.__new__(BinanceActionService)
    client.symbol = "theusdc"
    client.paired_token_name = "THE"
    client.deposit_token_name = "USDC"
    client.additional_pair = False
    client.main_pair = False
    client.additional_token_name = ""
    client.taker_fee = 0.001
    calls = []

    def _deal(symbol, quantity, asset_to_sell):
        calls.append((symbol, quantity, asset_to_sell))
        return OrderFill(
            sold=quantity,
            received=quantity * 10.0,
            sold_asset=asset_to_sell,
            received_asset="USDC",
            raw={"leg": 1},
            fees=(ExchangeFee("BNB", 0.001),),
        )

    client.deal_on_binance = _deal

    result = client.market_sell(quantity=2.5)

    assert calls == [("THEUSDC", 2.5, "THE")]
    assert result.sold == pytest.approx(2.5)
    assert result.received == pytest.approx(25.0)
    assert result.raw == {"leg": 1}
    assert result.fees == (ExchangeFee("BNB", 0.001),)


def _two_leg_client(
    *,
    free_usdt: float,
    symbol: str = "THEBNB",
    deposit_token_name: str = "BNB",
    additional_pair: str = "BNBUSDT",
    second_leg_received_asset: str = "BNB",
    second_leg_received: float = 1.7,
):
    client = BinanceActionService.__new__(BinanceActionService)
    client.symbol = symbol
    client.paired_token_name = "THE"
    client.deposit_token_name = deposit_token_name
    client.additional_pair = additional_pair
    client.main_pair = "THEUSDT"
    client.additional_token_name = "USDT"
    client.taker_fee_main = 0.001
    client.taker_fee_additional = 0.001
    client.calls = []

    def _get_balance(deposit_or_paired=None, spot_or_futures="spot", specific_symbol=None):
        if specific_symbol == "USDT":
            return free_usdt
        raise AssertionError("unexpected balance lookup")

    def _deal(symbol, quantity, asset_to_sell):
        client.calls.append(
            SimpleNamespace(
                symbol=symbol,
                quantity=quantity,
                asset_to_sell=asset_to_sell,
            )
        )
        if symbol == "THEUSDT":
            return OrderFill(
                sold=quantity,
                received=1000.0,
                sold_asset="THE",
                received_asset="USDT",
                raw={"symbol": symbol},
                fees=(ExchangeFee("BNB", 0.001),),
            )
        if symbol == additional_pair:
            return OrderFill(
                sold=quantity,
                received=second_leg_received,
                sold_asset="USDT",
                received_asset=second_leg_received_asset,
                raw={"symbol": symbol},
                fees=(ExchangeFee("USDT", 0.5),),
            )
        raise AssertionError(f"unexpected symbol {symbol}")

    client.get_balance = _get_balance
    client.deal_on_binance = _deal
    return client


def test_two_leg_market_sell_forwards_full_proceeds_when_fee_is_paid_in_bnb():
    client = _two_leg_client(free_usdt=2000.0)

    result = client.market_sell(quantity=12345.0)

    assert [call.symbol for call in client.calls] == ["THEUSDT", "BNBUSDT"]
    assert client.calls[0].quantity == pytest.approx(12345.0)
    assert client.calls[1].quantity == pytest.approx(1000.0)
    assert result.sold == pytest.approx(12345.0)
    assert result.received == pytest.approx(1.7)
    assert result.received_asset == "BNB"
    assert result.raw == {"symbol": "THEUSDT"}
    assert result.raw1 == {"symbol": "BNBUSDT"}
    assert result.fees == (
        ExchangeFee("BNB", 0.001),
        ExchangeFee("USDT", 0.5),
    )


def test_second_leg_keeps_exact_fill_precision_and_records_owned_residual():
    client = _two_leg_client(
        free_usdt=2000, symbol="THEUSDC", deposit_token_name="USDC",
        additional_pair="USDCUSDT", second_leg_received_asset="USDC",
    )
    def deal(symbol, quantity, asset_to_sell):
        if symbol == "THEUSDT":
            return OrderFill(
                10, 1000.12345678, "THE", "USDT",
                {"side": "SELL", "executedQty": "10", "cummulativeQuoteQty": "1000.12345678",
                 "fills": [{"commissionAsset": "USDT", "commission": "0.00000001"}]},
                fees=(ExchangeFee("USDT", 0.00000001),),
            )
        assert quantity == Decimal("1000.12345677")
        return OrderFill(1000, 1000, "USDT", "USDC", None)
    client.deal_on_binance = deal
    result = client.market_sell(10)
    assert result.received == 1000
    assert result.intermediate_residuals[0].amount == pytest.approx(0.12345677)
    assert result.fees_in_proceeds == (ExchangeFee("USDT", 0.00000001),)


def test_empty_route_is_rejected_before_submitting_an_order():
    client = _two_leg_client(free_usdt=2000)
    with pytest.raises(ValueError, match="one or two"):
        client.market_sell(10, SellRoutePlan(legs=()))
    assert client.calls == []


def test_unconfigured_route_is_rejected_before_submitting_an_order():
    client = _two_leg_client(free_usdt=2000)
    route = SellRoutePlan((
        SellRouteLeg("THEETH", "THE", "input", 1.0),
        SellRouteLeg("BNBUSDT", "USDT", "previous_received", 1.0),
    ))
    with pytest.raises(ValueError, match="configured exchange route"):
        client.market_sell(10, route)
    assert client.calls == []


def test_two_leg_market_sell_forwards_full_proceeds_to_eth_route():
    client = _two_leg_client(
        free_usdt=2000.0,
        symbol="THEETH",
        deposit_token_name="ETH",
        additional_pair="ETHUSDT",
        second_leg_received_asset="ETH",
        second_leg_received=0.25,
    )

    result = client.market_sell(quantity=12345.0)

    assert [call.symbol for call in client.calls] == ["THEUSDT", "ETHUSDT"]
    assert client.calls[1].quantity == pytest.approx(1000.0)
    assert result.received == pytest.approx(0.25)
    assert result.received_asset == "ETH"


def test_two_leg_market_sell_caps_second_leg_to_available_intermediate_balance():
    client = _two_leg_client(free_usdt=990.0)

    client.market_sell(quantity=12345.0)

    assert client.calls[1].quantity == pytest.approx(990.0)


def test_two_leg_market_sell_subtracts_confirmed_intermediate_asset_fee():
    client = _two_leg_client(free_usdt=2000.0)

    original_deal = client.deal_on_binance

    def deal_with_usdt_fee(symbol, quantity, asset_to_sell):
        fill = original_deal(symbol, quantity, asset_to_sell)
        if symbol == "THEUSDT":
            return OrderFill(
                **{
                    **fill.__dict__,
                    "fees": (ExchangeFee("USDT", 0.75),),
                }
            )
        return fill

    client.deal_on_binance = deal_with_usdt_fee
    client.market_sell(quantity=12345.0)

    assert client.calls[1].quantity == pytest.approx(999.25)


def test_market_sell_executes_explicit_plan_instead_of_static_configuration():
    client = _two_leg_client(free_usdt=2000.0)
    client.additional_pair = False
    client.main_pair = False
    client.alternative_main_pair = "THEUSDT"
    client.alternative_additional_pair = "BNBUSDT"
    client.alternative_token_name = "USDT"
    route = SellRoutePlan(
        (
            SellRouteLeg("THEUSDT", "THE", "input", 1.0),
            SellRouteLeg("BNBUSDT", "USDT", "previous_received", 1.0),
        ),
        name="selected_route",
    )

    result = client.market_sell(quantity=12345.0, route_plan=route)

    assert [call.symbol for call in client.calls] == ["THEUSDT", "BNBUSDT"]
    assert result.received == pytest.approx(1.7)


def test_route_rejects_an_unexpected_received_asset():
    client = _two_leg_client(free_usdt=2000, second_leg_received_asset="ETH")

    result = client.market_sell(10)

    assert result.skip_reason is not None
    assert result.received == 0  # No confirmed BNB fill.


@pytest.mark.parametrize("failure_stage", ["first_partial", "second_partial", "second_response_lost"])
def test_incomplete_route_preserves_confirmed_amounts_and_stops(failure_stage):
    client = _two_leg_client(free_usdt=20)
    effects = []
    balances = {"THE": 10.0, "USDT": 0.0, "BNB": 0.0}

    def deal(symbol, quantity, asset_to_sell):
        effects.append(symbol)
        if symbol == "THEUSDT":
            sold = 3 if failure_stage == "first_partial" else 10
            balances["THE"] -= sold
            balances["USDT"] += sold * 2
            return OrderFill(sold, sold * 2, "THE", "USDT", {"orderId": 1}, completed=sold == 10)
        sold = 10 if failure_stage == "second_partial" else float(quantity)
        balances["USDT"] -= sold
        balances["BNB"] += sold / 2
        if failure_stage == "second_response_lost":
            raise TimeoutError("response lost after conversion")
        return OrderFill(sold, sold / 2, "USDT", "BNB", {"orderId": 2}, completed=False)

    client.deal_on_binance = deal

    result = client.market_sell(10)

    assert result.skip_reason is not None
    assert result.executed is True
    assert result.sold_asset == "THE"
    assert result.received_asset == "BNB"
    assert result.raw == {"orderId": 1}
    if failure_stage == "first_partial":
        assert effects == ["THEUSDT"]
        assert (result.sold, result.received) == (3, 0)
        assert balances == {"THE": 7, "USDT": 6, "BNB": 0}
    else:
        assert effects == ["THEUSDT", "BNBUSDT"]
        assert result.sold == 10
        if failure_stage == "second_partial":
            assert result.received == 5
            assert balances == {"THE": 0, "USDT": 10, "BNB": 5}
            assert result.raw1 == {"orderId": 2}
        else:
            assert balances["BNB"] > 0  # Effect exists but was never confirmed to our client.
            assert result.received == 0  # Only confirmed final-asset proceeds are reported.


def test_confirmed_partial_route_is_completed_by_capital_sync_from_residual_usdt():
    balances = {"THE": Decimal("1000"), "USDT": Decimal("0"), "BNB": Decimal("0")}
    effects = []

    class Client:
        def __init__(self):
            self.orders = []

        def create_order(self, **parameters):
            self.orders.append(parameters.copy())
            operation_id = parameters["newClientOrderId"]
            symbol = parameters["symbol"]
            if len(self.orders) == 1:
                assert parameters == {
                    "symbol": "THEUSDT", "side": "SELL", "type": "MARKET",
                    "newOrderRespType": "FULL", "newClientOrderId": operation_id,
                    "quantity": "1000",
                }
                balances["THE"] -= Decimal("1000")
                balances["USDT"] += Decimal("2000")
                effects.append(("sell", "THE", Decimal("1000")))
                return {
                    "executedQty": "1000", "cummulativeQuoteQty": "2000",
                    "status": "FILLED", "clientOrderId": operation_id,
                    "symbol": symbol, "side": "SELL",
                    "fills": [{"commission": "0.001", "commissionAsset": "BNB"}],
                }
            if len(self.orders) == 2:
                assert parameters == {
                    "symbol": "BNBUSDT", "side": "BUY", "type": "MARKET",
                    "newOrderRespType": "FULL", "newClientOrderId": operation_id,
                    "quoteOrderQty": "2000.00000000",
                }
                balances["USDT"] -= Decimal("500")
                balances["BNB"] += Decimal("1")
                effects.append(("partial_buy", "BNB", Decimal("1")))
                return {
                    "executedQty": "1", "cummulativeQuoteQty": "500",
                    "status": "EXPIRED", "clientOrderId": operation_id,
                    "symbol": symbol, "side": "BUY",
                    "fills": [{"commission": "0.001", "commissionAsset": "BNB"}],
                }
            assert parameters == {
                "symbol": "BNBUSDT", "side": "BUY", "type": "MARKET",
                "newOrderRespType": "FULL", "newClientOrderId": operation_id,
                "quoteOrderQty": "1200.00000000",
            }
            balances["USDT"] -= Decimal("1200")
            balances["BNB"] += Decimal("2.4")
            effects.append(("recovery_buy", "BNB", Decimal("2.4")))
            return {
                "executedQty": "2.4", "cummulativeQuoteQty": "1200",
                "status": "FILLED", "clientOrderId": operation_id,
                "symbol": symbol, "side": "BUY",
                "fills": [{"commission": "0.001", "commissionAsset": "BNB"}],
            }

        def withdraw(self, **parameters):
            assert parameters["coin"] == "BNB"
            assert parameters["amount"] == pytest.approx(3.4)
            assert parameters["withdrawOrderId"].startswith("arb-")
            balances["BNB"] -= Decimal("3.4")
            effects.append(("withdraw", "BNB", Decimal("3.4")))
            return {"id": "withdraw-1"}

    client = Client()
    def get_balance(deposit_or_paired=None, spot_or_futures="spot", specific_symbol=None):
        del spot_or_futures
        if specific_symbol is not None:
            return float(balances[specific_symbol])
        assert deposit_or_paired == "deposit"
        return float(balances["BNB"])

    def make_exchange():
        owner = BinanceActionService.__new__(BinanceActionService)
        owner.symbol = "THEBNB"
        owner.paired_token_name = "THE"
        owner.deposit_token_name = "BNB"
        owner.additional_pair = "BNBUSDT"
        owner.main_pair = "THEUSDT"
        owner.additional_token_name = "USDT"
        owner.taker_fee_main = 0.001
        owner.taker_fee_additional = 0.001
        owner.MY_ADDRESS = "0xabc"
        owner.network = "BSC"
        owner.get_symbol_meta = lambda symbol: {
            "THEUSDT": SymbolMeta("THEUSDT", "THE", "USDT", Decimal("0.0001"), 8),
            "BNBUSDT": SymbolMeta("BNBUSDT", "BNB", "USDT", Decimal("0.001"), 8),
        }[symbol]
        owner.get_balance = get_balance
        owner.get_token_price_usd = lambda token: 500.0
        owner._init_action_service(
            gateway=BinanceGateway(client),
            order_executor=BinanceOrderExecutor(client),
        )
        return owner

    exchange = make_exchange()

    routed = exchange.market_sell(1000)

    assert routed.skip_reason == "route_leg_2_incomplete"
    assert (routed.sold, routed.received) == pytest.approx((1000, 1))
    assert balances == {
        "THE": Decimal("0"), "USDT": Decimal("1500"), "BNB": Decimal("1"),
    }

    # A restart has only remote balances and the cleared terminal-action record;
    # it must not need an in-memory route result to recover the residual USDT.
    exchange = make_exchange()

    class Rpc:
        deposit_token_decimals = 18

        @staticmethod
        def get_balance(asset):
            assert asset == "deposit"
            return 0

        @staticmethod
        def is_wrapped_native_deposit_token():
            return True

        @staticmethod
        def get_native_gas_balance():
            return 0

        @staticmethod
        def execute_sync_wrapped_native_deposit(**parameters):
            confirm_destination = parameters.pop("on_incoming_observed")
            assert parameters == {
                "native_balance_before_with_decimals": 0,
                "wait_for_incoming": True,
            }
            confirm_destination()
            effects.append(("wrap", "BNB", Decimal("3.4")))
            return WrappedNativeDepositSyncExecutionResult(
                action="wrap", reason="ok", submitted=True,
                amount_with_decimals=3_400_000_000_000_000_000,
                amount_token=3.4, waited_for_incoming=True, raw={"status": 1},
            )

    rpc = Rpc()
    recovery = CapitalSyncOrchestrator(
        rpc=rpc,
        exchange=exchange,
        action_service=CapitalSyncActionService(rpc=rpc, exchange=exchange),
        resolve_deposit_token_price_usd_fn=lambda: 500.0,
        get_target_usd_fn=lambda: 1700.0,
        is_stable_token_fn=lambda token: False,
        deadband_usd=100.0,
    )

    recovered = recovery.run()

    assert recovered.action == "withdraw"
    assert recovered.submitted is True
    assert recovered.token_amount == pytest.approx(3.4)
    assert balances == {
        "THE": Decimal("0"), "USDT": Decimal("300"), "BNB": Decimal("0"),
    }
    assert [effect[0] for effect in effects] == [
        "sell", "partial_buy", "recovery_buy", "withdraw", "wrap",
    ]
