import os
import sys

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.exchange.binance.binance_gateway import BinanceGateway


class _FakeClient:
    def __init__(self):
        self.calls = []

    def get_symbol_ticker(self, **kwargs):
        self.calls.append(("get_symbol_ticker", kwargs))
        return {"price": "1.23"}

    def create_order(self, **kwargs):
        self.calls.append(("create_order", kwargs))
        return {"ok": True}

    def withdraw(self, **kwargs):
        self.calls.append(("withdraw", kwargs))
        return {"id": "wd-1"}


def test_gateway_passes_symbol_ticker_arguments():
    client = _FakeClient()
    gateway = BinanceGateway(client)

    result = gateway.get_symbol_ticker("THEUSDC")

    assert result == {"price": "1.23"}
    assert client.calls == [("get_symbol_ticker", {"symbol": "THEUSDC"})]


def test_gateway_passes_create_order_and_withdraw_arguments():
    client = _FakeClient()
    gateway = BinanceGateway(client)

    order = gateway.create_order(symbol="THEUSDC", side="SELL", type="MARKET", quantity="1")
    wd = gateway.withdraw(coin="USDC", address="0xabc", amount=10, network="BSC")

    assert order == {"ok": True}
    assert wd == {"id": "wd-1"}
    assert client.calls == [
        ("create_order", {"symbol": "THEUSDC", "side": "SELL", "type": "MARKET", "quantity": "1"}),
        ("withdraw", {"coin": "USDC", "address": "0xabc", "amount": 10, "network": "BSC"}),
    ]
