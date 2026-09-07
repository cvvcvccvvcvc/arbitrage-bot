"""Order adapter + installed SDK, ending at the HTTP transport.

Synthetic FULL responses follow Binance's New Order schema:
https://developers.binance.com/docs/binance-spot-api-docs/rest-api/trading-endpoints
The SDK transport cases cover complete fills and error propagation. Parser
regressions cover partial fills; fee accounting and reconciliation are separate.
"""

import hashlib
import hmac
import json
from urllib.parse import parse_qs
from types import SimpleNamespace

import pytest
import requests
from binance.client import Client
from binance.exceptions import BinanceAPIException

from adapters.exchange.binance.binance_executor import BinanceOrderExecutor
from domain.models.exchange import ExchangeFee, OrderRequest


@pytest.mark.parametrize(
    "side,status,error_code",
    [
        pytest.param("SELL", 200, None, id="sell-complete-fill"),
        pytest.param("BUY", 200, None, id="buy-complete-fill"),
        pytest.param("SELL", 400, -2010, id="confirmed-rejection"),
        pytest.param("SELL", 504, -1007, id="unknown-execution-status"),
    ],
)
def test_market_order_signed_request_and_result(monkeypatch, side, status, error_code):
    order_request = OrderRequest(
        symbol="THEUSDC",
        side=side,
        quantity="1.234" if side == "SELL" else None,
        quote_order_qty="12.34" if side == "BUY" else None,
        sold_asset="THE" if side == "SELL" else "USDC",
        received_asset="USDC" if side == "SELL" else "THE",
    )
    calls = []
    payloads = []

    def respond(_session, request, **_kwargs):
        calls.append(request)
        fields = parse_qs(request.body)
        if error_code is None:
            payload = {
                "symbol": "THEUSDC",
                "orderId": 17,
                "orderListId": -1,
                "clientOrderId": fields["newClientOrderId"][0],
                "transactTime": 1_700_000_000_000,
                "price": "0.00000000",
                "origQty": "1.234",
                "executedQty": "1.234",
                "origQuoteOrderQty": "12.34" if side == "BUY" else "0",
                "cummulativeQuoteQty": "12.34",
                "status": "FILLED",
                "timeInForce": "GTC",
                "type": "MARKET",
                "side": side,
                "fills": [{"price": "10", "qty": "1.234", "commission": "0.0001", "commissionAsset": "BNB", "tradeId": 18}],
            }
        else:
            payload = {
                "code": error_code,
                "msg": "Order rejected" if status == 400 else "Timeout; execution status unknown",
            }
        payloads.append(payload)
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps(payload).encode()
        response.headers["Content-Type"] = "application/json"
        response.url = request.url
        response.request = request
        return response

    monkeypatch.setattr(requests.Session, "send", respond)
    client = Client(api_key="test-key", api_secret="test-secret", ping=False)
    try:
        executor = BinanceOrderExecutor(client)
        if error_code is None:
            result = executor.execute_market_order(order_request)
            assert (result.sold, result.received) == (
                (1.234, 12.34) if side == "SELL" else (12.34, 1.234)
            )
            assert result.sold_asset == order_request.sold_asset
            assert result.received_asset == order_request.received_asset
            assert result.raw == payloads[0]
            assert result.completed is True
            assert result.fees == (ExchangeFee(asset="BNB", amount=0.0001),)
        else:
            # A transport error must reach the caller with its code/status;
            # this owner must neither manufacture a fill nor resubmit the order.
            with pytest.raises(BinanceAPIException) as failure:
                executor.execute_market_order(order_request)
            assert failure.value.code == error_code
            assert failure.value.status_code == status
    finally:
        client.close_connection()

    assert len(calls) == 1
    request = calls[0]
    assert request.method == "POST"
    assert request.url == "https://api.binance.com/api/v3/order"
    assert request.headers["X-MBX-APIKEY"] == "test-key"
    fields = parse_qs(request.body)
    unsigned_body, signature = request.body.rsplit("&signature=", 1)
    assert signature == hmac.new(b"test-secret", unsigned_body.encode(), hashlib.sha256).hexdigest()
    assert int(fields.pop("timestamp")[0]) > 0
    assert fields.pop("newClientOrderId")[0]
    fields.pop("signature")
    assert fields == {
        "symbol": ["THEUSDC"],
        "side": [side],
        "type": ["MARKET"],
        "newOrderRespType": ["FULL"],
        "recvWindow": ["10000"],  # Default request window in the pinned SDK.
        ("quantity" if side == "SELL" else "quoteOrderQty"): ["1.234" if side == "SELL" else "12.34"],
    }


@pytest.mark.parametrize("side", ["SELL", "BUY"])
@pytest.mark.parametrize("status", ["EXPIRED", "PARTIALLY_FILLED"])
def test_partial_order_uses_actual_fill_and_is_not_complete(side, status):
    payload = {
        "origQty": "10", "executedQty": "3", "cummulativeQuoteQty": "6",
        "status": status, "orderId": 17,
        "fills": [{"commission": "0.002", "commissionAsset": "USDC"}],
    }
    def respond(**kwargs):
        payload.update(clientOrderId=kwargs["newClientOrderId"], symbol=kwargs["symbol"], side=kwargs["side"])
        return payload

    executor = BinanceOrderExecutor(SimpleNamespace(create_order=respond))
    request = OrderRequest("THEUSDC", side, "10", None, "THE", "USDC")

    fill = executor.execute_market_order(request)

    assert (fill.sold, fill.received) == ((3, 6) if side == "SELL" else (6, 3))
    assert fill.completed is False
    assert fill.raw == payload
    assert fill.fees == (ExchangeFee(asset="USDC", amount=0.002),)


def test_executed_order_requires_full_commission_details():
    def respond(**kwargs):
        return {
            "executedQty": "1",
            "cummulativeQuoteQty": "2",
            "status": "FILLED",
            "clientOrderId": kwargs["newClientOrderId"],
            "symbol": kwargs["symbol"],
            "side": kwargs["side"],
        }

    executor = BinanceOrderExecutor(SimpleNamespace(create_order=respond))

    with pytest.raises(ValueError, match="missing FULL fill commissions"):
        executor.execute_market_order(
            OrderRequest("THEUSDC", "SELL", "1", None, "THE", "USDC")
        )
