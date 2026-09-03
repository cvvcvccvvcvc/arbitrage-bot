from scripts.arbitrage_balance_report import (
    AssetRow,
    PriceResolver,
    build_wallet_specs,
    summarize_rows,
)


class _DummyBinanceClient:
    def __init__(self, tickers=None):
        self.tickers = tickers or {}
        self.queried_symbols = []

    def get_symbol_ticker(self, symbol):
        self.queried_symbols.append(symbol)
        if symbol not in self.tickers:
            raise RuntimeError("missing ticker")
        return {"price": self.tickers[symbol]}


def test_build_wallet_specs_deduplicates_primary_and_secondary_wallets():
    configs = [
        {
            "symbol": "THEUSDT",
            "network": "BSC",
            "MY_ADDRESS": "0xabc",
            "SECOND_ADDRESS": "0xdef",
            "deposit_token_name": "USDT",
            "paired_token_name": "THE",
            "deposit_token_adress": "0xusdt",
            "paired_token_adress": "0xthe",
            "gas_token_adress": "0xbnb",
            "vault_address": "0xvault1",
        },
        {
            "symbol": "THEUSDC",
            "network": "BSC",
            "MY_ADDRESS": "0xabc",
            "SECOND_ADDRESS": "0xdef",
            "deposit_token_name": "USDC",
            "paired_token_name": "THE",
            "deposit_token_adress": "0xusdc",
            "paired_token_adress": "0xthe",
            "gas_token_adress": "0xbnb",
            "vault_address": "0xvault2",
        },
    ]

    wallets = build_wallet_specs(configs)

    assert len(wallets) == 2

    primary = next(wallet for wallet in wallets if wallet.address == "0xabc")
    secondary = next(wallet for wallet in wallets if wallet.address == "0xdef")

    assert set(primary.tokens) == {"0xusdt", "0xusdc", "0xthe", "0xvault1", "0xvault2"}
    assert primary.tokens["0xthe"].roles == {"paired"}
    assert primary.tokens["0xvault1"].kind == "lp"
    assert set(secondary.tokens) == {"0xthe"}
    assert secondary.tokens["0xthe"].roles == {"secondary_paired:THEUSDT", "secondary_paired:THEUSDC"}


def test_price_resolver_uses_stable_and_live_binance_prices():
    client = _DummyBinanceClient({"ETHUSDT": "2500", "BNBUSDT": "650"})
    resolver = PriceResolver(client)

    stable = resolver.resolve("USDT", location_type="wallet")
    eth = resolver.resolve("ETH", location_type="wallet")
    bnb = resolver.resolve("WBNB", location_type="wallet")

    assert stable.usd_price == 1.0
    assert eth.usd_price == 2500.0
    assert eth.note == "binance_ticker"
    assert bnb.usd_price == 650.0
    assert bnb.note == "binance_ticker"
    assert "ETHUSDT" in client.queried_symbols
    assert "BNBUSDT" in client.queried_symbols


def test_price_resolver_marks_unavailable_price_as_unsummed():
    resolver = PriceResolver(_DummyBinanceClient())

    quote = resolver.resolve("UNKNOWN", location_type="wallet")

    assert quote.usd_price is None
    assert quote.included_in_total is False
    assert quote.note == "price_unavailable"


def test_price_resolver_excludes_btc_on_binance():
    client = _DummyBinanceClient({"BTCUSDT": "100000"})
    resolver = PriceResolver(client)

    quote = resolver.resolve("BTC", location_type="binance_spot")

    assert quote.included_in_total is False
    assert quote.note == "excluded_on_binance"
    assert client.queried_symbols == []


def test_summarize_rows_separates_totals_unsummed_and_excluded():
    wallet_rows = [
        AssetRow(
            location_type="wallet",
            location_label="BSC:0xabc",
            network="BSC",
            address="0xabc",
            symbol="USDT",
            amount=10.0,
            usd_price=1.0,
            usd_value=10.0,
            included_in_total=True,
            asset_kind="erc20",
        ),
        AssetRow(
            location_type="wallet",
            location_label="BSC:0xabc",
            network="BSC",
            address="0xabc",
            symbol="LP:THEUSDT",
            amount=5.0,
            usd_price=None,
            usd_value=None,
            included_in_total=False,
            asset_kind="lp",
            note="lp_token_not_summed",
        ),
    ]
    spot_rows = [
        AssetRow(
            location_type="binance_spot",
            location_label="binance_spot",
            network=None,
            address=None,
            symbol="THE",
            amount=100.0,
            usd_price=0.2,
            usd_value=20.0,
            included_in_total=True,
            asset_kind="spot_asset",
        ),
        AssetRow(
            location_type="binance_spot",
            location_label="binance_spot",
            network=None,
            address=None,
            symbol="BTC",
            amount=1.0,
            usd_price=None,
            usd_value=None,
            included_in_total=False,
            asset_kind="spot_asset",
            note="excluded_on_binance",
        ),
    ]

    report = summarize_rows(
        wallet_rows=wallet_rows,
        spot_rows=spot_rows,
        futures_rows=[],
        futures_positions=[],
        errors=[],
    )

    assert report.summary["wallets_total_usd"] == 10.0
    assert report.summary["binance_spot_total_usd"] == 20.0
    assert report.summary["grand_total_usd"] == 30.0
    assert [row.symbol for row in report.unsummed_rows] == ["LP:THEUSDT"]
    assert [row.symbol for row in report.excluded_rows] == ["BTC"]
    assert report.errors == []
