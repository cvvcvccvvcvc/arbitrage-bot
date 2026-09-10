from types import SimpleNamespace

from adapters.exchange.binance.binance_gateway import BinanceGateway


class _FakeClient:
    def __init__(self):
        self.calls = []
        self.session = SimpleNamespace(headers={"X-MBX-APIKEY": "key"})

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

    def _get_request_kwargs(self, method, signed, data):
        self.calls.append(("_get_request_kwargs", {"method": method, "signed": signed, "data": data}))
        return {"params": data, "timeout": 3}

    def _create_api_uri(self, path, signed, version):
        self.calls.append(("_create_api_uri", {"path": path, "signed": signed, "version": version}))
        return f"https://example.test/{path}"

    @staticmethod
    def _handle_response(response):
        return response.payload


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


def test_gateway_parallel_commission_reads_use_dedicated_signed_sessions(monkeypatch):
    calls = []

    class Session:
        def __init__(self):
            self.headers = {}

        def get(self, uri, **kwargs):
            calls.append((uri, kwargs, dict(self.headers)))
            symbol = kwargs["params"]["symbol"]
            return SimpleNamespace(payload={"symbol": symbol})

    monkeypatch.setattr(
        "adapters.exchange.binance.binance_gateway.requests.Session",
        Session,
    )
    client = _FakeClient()
    gateway = BinanceGateway(client)

    result = gateway.get_account_commissions(("SUSDC", "SUSDT"))

    assert result == {
        "SUSDC": {"symbol": "SUSDC"},
        "SUSDT": {"symbol": "SUSDT"},
    }
    assert len(calls) == 2
    assert all(headers == {"X-MBX-APIKEY": "key"} for _, _, headers in calls)
    signed_calls = [
        details
        for name, details in client.calls
        if name == "_get_request_kwargs"
    ]
    assert len(signed_calls) == 2
    assert all(details["signed"] is True for details in signed_calls)


def test_gateway_reads_books_and_filter_references_as_parallel_public_requests(monkeypatch):
    calls = []

    class Session:
        def __init__(self):
            self.headers = {}

        def get(self, uri, **kwargs):
            calls.append((uri, kwargs))
            if uri.endswith("/depth"):
                payload = {"bids": [["1", "2"]], "asks": [["1.1", "2"]]}
            elif uri.endswith("/avgPrice"):
                payload = {"mins": 5, "price": "1"}
            else:
                payload = {"price": "600"}
            return SimpleNamespace(payload=payload)

    monkeypatch.setattr(
        "adapters.exchange.binance.binance_gateway.requests.Session",
        Session,
    )
    gateway = BinanceGateway(_FakeClient())

    result = gateway.get_parallel_market_data(
        {"SUSDC": 5, "BNBUSDT": 0},
        limit=100,
    )

    assert result["SUSDC"]["reference"] == {"mins": 5, "price": "1"}
    assert result["BNBUSDT"]["reference"] == {"price": "600"}
    assert all(call[1]["timeout"] == 3 for call in calls)
    assert len(calls) == 4
