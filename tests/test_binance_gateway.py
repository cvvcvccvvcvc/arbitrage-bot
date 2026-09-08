from adapters.exchange.binance.binance_gateway import BinanceGateway


class _FakeClient:
    def __init__(self):
        self.calls = []

    def get_symbol_ticker(self, **kwargs):
        self.calls.append(("get_symbol_ticker", kwargs))
        return {"price": "1.23"}

    def get_order_book(self, **kwargs):
        self.calls.append(("get_order_book", kwargs))
        return {"bids": [["1.22", "4"]]}

    def _get(self, path, **kwargs):
        self.calls.append(("_get", {"path": path, **kwargs}))
        return {"symbol": kwargs["data"]["symbol"]}

    def get_klines(self, **kwargs):
        self.calls.append(("get_klines", kwargs))
        return [[1000, "1", "1", "1", "1.23"]]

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


def test_gateway_passes_order_book_and_account_commission_arguments():
    client = _FakeClient()
    gateway = BinanceGateway(client)

    book = gateway.get_order_book("THEUSDC", 100)
    commission = gateway.get_account_commission("THEUSDC")

    assert book == {"bids": [["1.22", "4"]]}
    assert commission == {"symbol": "THEUSDC"}
    assert client.calls == [
        ("get_order_book", {"symbol": "THEUSDC", "limit": 100}),
        (
            "_get",
            {
                "path": "account/commission",
                "signed": True,
                "version": "v3",
                "data": {"symbol": "THEUSDC"},
            },
        ),
    ]


def test_gateway_passes_one_second_kline_arguments():
    client = _FakeClient()
    gateway = BinanceGateway(client)

    result = gateway.get_klines("THEUSDC", "1s", 900)

    assert result == [[1000, "1", "1", "1", "1.23"]]
    assert client.calls == [
        ("get_klines", {"symbol": "THEUSDC", "interval": "1s", "limit": 900})
    ]


def test_gateway_passes_create_order_and_withdraw_arguments():
    client = _FakeClient()
    gateway = BinanceGateway(client)

    order = gateway.create_order(symbol="THEUSDC", side="SELL", type="MARKET", quantity="1")
    wd = gateway.withdraw(coin="USDC", address="0xabc", amount=10, network="BSC")

    assert order == {"ok": True}
    assert wd.pop("action_operation_id").startswith("arb-")
    assert wd == {"id": "wd-1"}
    assert client.calls[1][1].pop("withdrawOrderId").startswith("arb-")
    assert client.calls == [
        ("create_order", {"symbol": "THEUSDC", "side": "SELL", "type": "MARKET", "quantity": "1"}),
        ("withdraw", {"coin": "USDC", "address": "0xabc", "amount": 10, "network": "BSC"}),
    ]
