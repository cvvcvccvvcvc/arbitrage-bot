import os
import sys

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from domain.models.exchange import OrderRequest
from adapters.exchange.binance.binance_executor import BinanceOrderExecutor


class _FakeClient:
    def __init__(self, response):
        self.response = response
        self.last_params = None

    def create_order(self, **kwargs):
        self.last_params = kwargs
        return self.response


def test_execute_market_order_sell_uses_quantity():
    response = {
        "origQty": "1.234",
        "cummulativeQuoteQty": "12.34",
    }
    client = _FakeClient(response=response)
    executor = BinanceOrderExecutor(client)
    request = OrderRequest(
        symbol="THEUSDC",
        side="SELL",
        quantity="1.234",
        quote_order_qty=None,
        sold_asset="THE",
        received_asset="USDC",
    )

    result = executor.execute_market_order(request)

    assert client.last_params == {
        "symbol": "THEUSDC",
        "side": "SELL",
        "type": "MARKET",
        "quantity": "1.234",
    }
    assert result.sold == 1.234
    assert result.received == 12.34
    assert result.sold_asset == "THE"
    assert result.received_asset == "USDC"
    assert result.raw == response


def test_execute_market_order_buy_uses_quote_order_qty():
    response = {
        "origQty": "1.234",
        "cummulativeQuoteQty": "12.34",
    }
    client = _FakeClient(response=response)
    executor = BinanceOrderExecutor(client)
    request = OrderRequest(
        symbol="THEUSDC",
        side="BUY",
        quantity=None,
        quote_order_qty="12.34",
        sold_asset="USDC",
        received_asset="THE",
    )

    result = executor.execute_market_order(request)

    assert client.last_params == {
        "symbol": "THEUSDC",
        "side": "BUY",
        "type": "MARKET",
        "quoteOrderQty": "12.34",
    }
    assert result.sold == 12.34
    assert result.received == 1.234
    assert result.sold_asset == "USDC"
    assert result.received_asset == "THE"
    assert result.raw == response
