#!/usr/bin/env python3
"""
Collect a best-effort USD view of capital currently tied to arbitrage.

Included in USD total:
- On-chain native balances
- On-chain configured ERC20 balances with a resolved USD price
- Binance spot balances with a resolved USD price
- Binance futures asset balances using marginBalance when available

Excluded from USD total:
- Vault LP/share tokens
- Assets with no resolved USD price
- BTC balances on Binance

Futures positions are shown separately for visibility and are not added to the
total again because futures asset marginBalance is used as the account-side
equity figure.
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_GLOB = "configs/params_*.json"
ZERO_THRESHOLD = 1e-12

STABLE_SYMBOLS = {
    "USDT",
    "USDC",
    "USDC.E",
    "BUSD",
    "FDUSD",
    "DAI",
    "USDE",
}
NETWORK_NATIVE_SYMBOLS = {
    "BASE": "ETH",
    "BSC": "BNB",
    "SONIC": "S",
}
BINANCE_EXCLUDED_SYMBOLS = {
    "BTC",
}

ERC20_BALANCE_ABI = [
    {
        "constant": True,
        "inputs": [{"name": "_owner", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"name": "balance", "type": "uint256"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "constant": True,
        "inputs": [],
        "name": "decimals",
        "outputs": [{"name": "", "type": "uint8"}],
        "stateMutability": "view",
        "type": "function",
    },
]


@dataclass
class TokenSpec:
    address: str
    symbol: str
    kind: str
    roles: set[str] = field(default_factory=set)


@dataclass
class WalletSpec:
    network: str
    address: str
    tokens: dict[str, TokenSpec] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.network}:{self.address}"


@dataclass
class PriceQuote:
    usd_price: float | None
    included_in_total: bool
    note: str = ""


@dataclass
class AssetRow:
    location_type: str
    location_label: str
    network: str | None
    address: str | None
    symbol: str
    amount: float
    usd_price: float | None
    usd_value: float | None
    included_in_total: bool
    asset_kind: str
    note: str = ""
    roles: tuple[str, ...] = ()


@dataclass
class PortfolioReport:
    summary: dict[str, float]
    wallet_rows: list[AssetRow]
    binance_spot_rows: list[AssetRow]
    binance_futures_rows: list[AssetRow]
    futures_positions: list[dict[str, Any]]
    unsummed_rows: list[AssetRow]
    excluded_rows: list[AssetRow]
    errors: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "wallet_rows": [asdict(row) for row in self.wallet_rows],
            "binance_spot_rows": [asdict(row) for row in self.binance_spot_rows],
            "binance_futures_rows": [asdict(row) for row in self.binance_futures_rows],
            "futures_positions": self.futures_positions,
            "unsummed_rows": [asdict(row) for row in self.unsummed_rows],
            "excluded_rows": [asdict(row) for row in self.excluded_rows],
            "errors": self.errors,
        }


def _normalize_symbol(symbol: str) -> str:
    return str(symbol or "").strip().upper()


def _load_dotenv() -> None:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")


def _web3_cls():
    from web3 import Web3

    return Web3


def _symbol_candidates(symbol: str) -> tuple[str, ...]:
    normalized = _normalize_symbol(symbol)
    alias_map = {
        "WETH": ("ETH",),
        "WBNB": ("BNB",),
        "WBTC": ("BTC",),
    }
    aliases = alias_map.get(normalized, ())
    return (normalized, *aliases)


def native_symbol_for_network(network: str) -> str:
    normalized = str(network or "").upper()
    if normalized not in NETWORK_NATIVE_SYMBOLS:
        raise ValueError(f"Unsupported network for native symbol mapping: {network}")
    return NETWORK_NATIVE_SYMBOLS[normalized]


def _add_wallet_token(
    wallets: dict[tuple[str, str], WalletSpec],
    *,
    network: str,
    wallet_address: str,
    token_address: str,
    symbol: str,
    kind: str,
    role: str,
) -> None:
    wallet_key = (str(network).upper(), str(wallet_address).lower())
    wallet = wallets.setdefault(
        wallet_key,
        WalletSpec(network=str(network).upper(), address=str(wallet_address)),
    )

    token_key = str(token_address).lower()
    token = wallet.tokens.get(token_key)
    if token is None:
        wallet.tokens[token_key] = TokenSpec(
            address=str(token_address),
            symbol=str(symbol),
            kind=str(kind),
            roles={str(role)},
        )
        return

    token.roles.add(str(role))
    if token.kind != "lp" and kind != "lp":
        token.symbol = str(symbol)


def _ensure_wallet_spec(
    wallets: dict[tuple[str, str], WalletSpec],
    *,
    network: str,
    wallet_address: str,
) -> WalletSpec:
    wallet_key = (str(network).upper(), str(wallet_address).lower())
    return wallets.setdefault(
        wallet_key,
        WalletSpec(network=str(network).upper(), address=str(wallet_address)),
    )


def load_config_dicts(config_glob: str = DEFAULT_CONFIG_GLOB) -> list[dict[str, Any]]:
    configs: list[dict[str, Any]] = []
    for path in sorted(ROOT.glob(config_glob)):
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        data["_config_path"] = str(path)
        configs.append(data)
    if not configs:
        raise FileNotFoundError(f"No config files matched {config_glob}")
    return configs


def build_wallet_specs(configs: list[dict[str, Any]]) -> list[WalletSpec]:
    wallets: dict[tuple[str, str], WalletSpec] = {}

    for config in configs:
        network = str(config["network"]).upper()
        primary_wallet = str(config["MY_ADDRESS"])
        _ensure_wallet_spec(
            wallets,
            network=network,
            wallet_address=primary_wallet,
        )

        _add_wallet_token(
            wallets,
            network=network,
            wallet_address=primary_wallet,
            token_address=config["deposit_token_adress"],
            symbol=config["deposit_token_name"],
            kind="erc20",
            role="deposit",
        )
        _add_wallet_token(
            wallets,
            network=network,
            wallet_address=primary_wallet,
            token_address=config["paired_token_adress"],
            symbol=config["paired_token_name"],
            kind="erc20",
            role="paired",
        )
        _add_wallet_token(
            wallets,
            network=network,
            wallet_address=primary_wallet,
            token_address=config["vault_address"],
            symbol=f"LP:{config['symbol']}",
            kind="lp",
            role="lp",
        )

        second_address = str(config.get("SECOND_ADDRESS", "")).strip()
        if second_address:
            _ensure_wallet_spec(
                wallets,
                network=network,
                wallet_address=second_address,
            )
            _add_wallet_token(
                wallets,
                network=network,
                wallet_address=second_address,
                token_address=config["paired_token_adress"],
                symbol=config["paired_token_name"],
                kind="erc20",
                role=f"secondary_paired:{config['symbol']}",
            )

    return [
        WalletSpec(
            network=wallet.network,
            address=wallet.address,
            tokens=dict(sorted(wallet.tokens.items())),
        )
        for wallet in sorted(wallets.values(), key=lambda item: (item.network, item.address.lower()))
    ]


class PriceResolver:
    def __init__(self, binance_client: Any):
        self.binance_client = binance_client
        self._price_cache: dict[str, float | None] = {}

    def resolve(self, symbol: str, *, location_type: str) -> PriceQuote:
        normalized = _normalize_symbol(symbol)

        if location_type.startswith("binance") and normalized in BINANCE_EXCLUDED_SYMBOLS:
            return PriceQuote(usd_price=None, included_in_total=False, note="excluded_on_binance")

        if normalized in STABLE_SYMBOLS:
            return PriceQuote(usd_price=1.0, included_in_total=True, note="stablecoin")

        for candidate in _symbol_candidates(normalized):
            if candidate in self._price_cache:
                cached = self._price_cache[candidate]
                if cached is None:
                    continue
                return PriceQuote(
                    usd_price=cached,
                    included_in_total=True,
                    note="binance_ticker",
                )

            for quote in ("USDT", "USDC"):
                try:
                    ticker = self.binance_client.get_symbol_ticker(symbol=f"{candidate}{quote}")
                except Exception:
                    continue

                try:
                    price = float(ticker["price"])
                except Exception:
                    continue

                if price > 0:
                    self._price_cache[candidate] = price
                    return PriceQuote(
                        usd_price=price,
                        included_in_total=True,
                        note="binance_ticker",
                    )

            self._price_cache[candidate] = None

        return PriceQuote(usd_price=None, included_in_total=False, note="price_unavailable")


def _make_row(
    *,
    location_type: str,
    location_label: str,
    network: str | None,
    address: str | None,
    symbol: str,
    amount: float,
    asset_kind: str,
    quote: PriceQuote,
    roles: tuple[str, ...] = (),
) -> AssetRow:
    usd_value = None
    if quote.included_in_total and quote.usd_price is not None:
        usd_value = amount * quote.usd_price

    return AssetRow(
        location_type=location_type,
        location_label=location_label,
        network=network,
        address=address,
        symbol=symbol,
        amount=amount,
        usd_price=quote.usd_price,
        usd_value=usd_value,
        included_in_total=quote.included_in_total,
        asset_kind=asset_kind,
        note=quote.note,
        roles=roles,
    )


def _web3_for_network(network: str) -> Any:
    Web3 = _web3_cls()
    _load_dotenv()
    rpc_url = os.getenv(f"{str(network).upper()}_RPC")
    if not rpc_url:
        raise RuntimeError(f"Missing RPC URL env var for network {network}: {network}_RPC")
    web3 = Web3(Web3.HTTPProvider(rpc_url))
    if not web3.is_connected():
        raise RuntimeError(f"Unable to connect to {network} RPC")
    return web3


def collect_wallet_rows(
    wallet_specs: list[WalletSpec],
    *,
    price_resolver: PriceResolver,
    errors: list[str] | None = None,
) -> list[AssetRow]:
    rows: list[AssetRow] = []
    web3_by_network: dict[str, Any] = {}
    decimals_cache: dict[tuple[str, str], int] = {}

    for wallet in wallet_specs:
        Web3 = _web3_cls()
        web3 = web3_by_network.get(wallet.network)
        if web3 is None:
            try:
                web3 = _web3_for_network(wallet.network)
            except Exception as exc:
                if errors is not None:
                    errors.append(
                        f"wallet_connect_failed network={wallet.network} address={wallet.address} error={exc}"
                    )
                continue
            web3_by_network[wallet.network] = web3
        wallet_address = Web3.to_checksum_address(wallet.address)

        try:
            native_amount = web3.eth.get_balance(wallet_address) / 10**18
        except Exception as exc:
            if errors is not None:
                errors.append(
                    f"native_balance_failed network={wallet.network} address={wallet.address} error={exc}"
                )
            native_amount = 0.0
        if native_amount > ZERO_THRESHOLD:
            quote = price_resolver.resolve(
                native_symbol_for_network(wallet.network),
                location_type="wallet",
            )
            rows.append(
                _make_row(
                    location_type="wallet",
                    location_label=wallet.label,
                    network=wallet.network,
                    address=wallet.address,
                    symbol=native_symbol_for_network(wallet.network),
                    amount=native_amount,
                    asset_kind="native",
                    quote=quote,
                    roles=("native_gas",),
                )
            )

        for token in wallet.tokens.values():
            contract_address = Web3.to_checksum_address(token.address)
            contract = web3.eth.contract(address=contract_address, abi=ERC20_BALANCE_ABI)
            cache_key = (wallet.network, token.address.lower())
            decimals = decimals_cache.get(cache_key)
            try:
                if decimals is None:
                    decimals = int(contract.functions.decimals().call())
                    decimals_cache[cache_key] = decimals
                amount = contract.functions.balanceOf(wallet_address).call() / 10**decimals
            except Exception as exc:
                if errors is not None:
                    errors.append(
                        f"token_balance_failed network={wallet.network} address={wallet.address} token={token.symbol} contract={token.address} error={exc}"
                    )
                continue
            if amount <= ZERO_THRESHOLD:
                continue

            if token.kind == "lp":
                quote = PriceQuote(
                    usd_price=None,
                    included_in_total=False,
                    note="lp_token_not_summed",
                )
            else:
                quote = price_resolver.resolve(token.symbol, location_type="wallet")

            rows.append(
                _make_row(
                    location_type="wallet",
                    location_label=wallet.label,
                    network=wallet.network,
                    address=wallet.address,
                    symbol=token.symbol,
                    amount=amount,
                    asset_kind=token.kind,
                    quote=quote,
                    roles=tuple(sorted(token.roles)),
                )
            )

    return rows


def _build_binance_client() -> Any:
    _load_dotenv()
    api_key = os.getenv("BINANCE_API_KEY")
    api_secret = os.getenv("BINANCE_API_SECRET")
    from binance.client import Client

    return Client(api_key, api_secret, requests_params={"timeout": 30})


def collect_binance_rows(
    *,
    price_resolver: PriceResolver,
    binance_client: Any,
    errors: list[str] | None = None,
) -> tuple[list[AssetRow], list[AssetRow], list[dict[str, Any]]]:
    spot_rows: list[AssetRow] = []
    futures_rows: list[AssetRow] = []
    futures_positions: list[dict[str, Any]] = []

    try:
        spot_account = binance_client.get_account()
    except Exception as exc:
        if errors is not None:
            errors.append(f"binance_spot_failed error={exc}")
        spot_account = {"balances": []}
    for balance in spot_account.get("balances", []):
        free = float(balance.get("free", 0.0))
        locked = float(balance.get("locked", 0.0))
        amount = free + locked
        if amount <= ZERO_THRESHOLD:
            continue

        asset = _normalize_symbol(balance.get("asset", ""))
        quote = price_resolver.resolve(asset, location_type="binance_spot")
        note = quote.note
        if locked > ZERO_THRESHOLD:
            note = f"{note}; locked={locked:.8f}" if note else f"locked={locked:.8f}"
        quote = PriceQuote(
            usd_price=quote.usd_price,
            included_in_total=quote.included_in_total,
            note=note,
        )
        spot_rows.append(
            _make_row(
                location_type="binance_spot",
                location_label="binance_spot",
                network=None,
                address=None,
                symbol=asset,
                amount=amount,
                asset_kind="spot_asset",
                quote=quote,
            )
        )

    try:
        futures_account = binance_client.futures_account()
    except Exception as exc:
        if errors is not None:
            errors.append(f"binance_futures_account_failed error={exc}")
        futures_account = {"assets": []}
    for asset in futures_account.get("assets", []):
        symbol = _normalize_symbol(asset.get("asset", ""))
        amount_str = asset.get("marginBalance") or asset.get("walletBalance") or asset.get("balance")
        amount = float(amount_str or 0.0)
        if abs(amount) <= ZERO_THRESHOLD:
            continue

        quote = price_resolver.resolve(symbol, location_type="binance_futures")
        futures_rows.append(
            _make_row(
                location_type="binance_futures",
                location_label="binance_futures",
                network=None,
                address=None,
                symbol=symbol,
                amount=amount,
                asset_kind="futures_asset",
                quote=quote,
            )
        )

    try:
        futures_positions_raw = binance_client.futures_position_information()
    except Exception as exc:
        if errors is not None:
            errors.append(f"binance_futures_positions_failed error={exc}")
        futures_positions_raw = []
    for position in futures_positions_raw:
        position_amt = float(position.get("positionAmt", 0.0))
        unrealized_pnl = float(position.get("unRealizedProfit", 0.0))
        if abs(position_amt) <= ZERO_THRESHOLD and abs(unrealized_pnl) <= ZERO_THRESHOLD:
            continue

        futures_positions.append(
            {
                "symbol": position.get("symbol"),
                "position_amt": position_amt,
                "entry_price": float(position.get("entryPrice", 0.0)),
                "mark_price": float(position.get("markPrice", 0.0)),
                "unrealized_pnl": unrealized_pnl,
            }
        )

    return spot_rows, futures_rows, futures_positions


def summarize_rows(
    *,
    wallet_rows: list[AssetRow],
    spot_rows: list[AssetRow],
    futures_rows: list[AssetRow],
    futures_positions: list[dict[str, Any]],
    errors: list[str],
) -> PortfolioReport:
    all_rows = [*wallet_rows, *spot_rows, *futures_rows]
    unsummed_rows = [row for row in all_rows if not row.included_in_total and row.note != "excluded_on_binance"]
    excluded_rows = [row for row in all_rows if row.note == "excluded_on_binance"]

    wallet_total = sum((row.usd_value or 0.0) for row in wallet_rows if row.included_in_total)
    binance_spot_total = sum((row.usd_value or 0.0) for row in spot_rows if row.included_in_total)
    binance_futures_total = sum((row.usd_value or 0.0) for row in futures_rows if row.included_in_total)

    summary = {
        "wallets_total_usd": wallet_total,
        "binance_spot_total_usd": binance_spot_total,
        "binance_futures_total_usd": binance_futures_total,
        "grand_total_usd": wallet_total + binance_spot_total + binance_futures_total,
    }

    return PortfolioReport(
        summary=summary,
        wallet_rows=wallet_rows,
        binance_spot_rows=spot_rows,
        binance_futures_rows=futures_rows,
        futures_positions=futures_positions,
        unsummed_rows=unsummed_rows,
        excluded_rows=excluded_rows,
        errors=errors,
    )


def build_portfolio_report(config_glob: str = DEFAULT_CONFIG_GLOB) -> PortfolioReport:
    configs = load_config_dicts(config_glob)
    wallet_specs = build_wallet_specs(configs)
    binance_client = _build_binance_client()
    price_resolver = PriceResolver(binance_client)
    errors: list[str] = []

    wallet_rows = collect_wallet_rows(
        wallet_specs,
        price_resolver=price_resolver,
        errors=errors,
    )
    spot_rows, futures_rows, futures_positions = collect_binance_rows(
        price_resolver=price_resolver,
        binance_client=binance_client,
        errors=errors,
    )
    return summarize_rows(
        wallet_rows=wallet_rows,
        spot_rows=spot_rows,
        futures_rows=futures_rows,
        futures_positions=futures_positions,
        errors=errors,
    )


def _rows_to_table(rows: list[AssetRow]) -> str:
    from tabulate import tabulate

    if not rows:
        return "(empty)"

    table_rows = []
    for row in rows:
        table_rows.append(
            [
                row.location_label,
                row.symbol,
                f"{row.amount:.8f}",
                "" if row.usd_price is None else f"{row.usd_price:.4f}",
                "" if row.usd_value is None else f"{row.usd_value:.2f}",
                ",".join(row.roles),
                row.note,
            ]
        )
    return tabulate(
        table_rows,
        headers=["Location", "Symbol", "Amount", "USD Px", "USD Value", "Roles", "Note"],
        tablefmt="github",
    )


def render_text_report(report: PortfolioReport) -> str:
    from tabulate import tabulate

    parts = [
        "Summary",
        tabulate(
            [[
                f"{report.summary['wallets_total_usd']:.2f}",
                f"{report.summary['binance_spot_total_usd']:.2f}",
                f"{report.summary['binance_futures_total_usd']:.2f}",
                f"{report.summary['grand_total_usd']:.2f}",
            ]],
            headers=["Wallets USD", "Binance Spot USD", "Binance Futures USD", "Grand Total USD"],
            tablefmt="github",
        ),
        "",
        "Wallet Assets",
        _rows_to_table(report.wallet_rows),
        "",
        "Binance Spot Assets",
        _rows_to_table(report.binance_spot_rows),
        "",
        "Binance Futures Assets",
        _rows_to_table(report.binance_futures_rows),
        "",
        "Unsummed Assets",
        _rows_to_table(report.unsummed_rows),
        "",
        "Excluded Assets",
        _rows_to_table(report.excluded_rows),
    ]

    if report.futures_positions:
        position_rows = [
            [
                pos["symbol"],
                f"{pos['position_amt']:.8f}",
                f"{pos['entry_price']:.8f}",
                f"{pos['mark_price']:.8f}",
                f"{pos['unrealized_pnl']:.8f}",
            ]
            for pos in report.futures_positions
        ]
        parts.extend(
            [
                "",
                "Futures Positions (info only, not added to total)",
                tabulate(
                    position_rows,
                    headers=["Symbol", "Position Amt", "Entry Price", "Mark Price", "Unrealized PnL"],
                    tablefmt="github",
                ),
            ]
        )

    if report.errors:
        parts.extend(
            [
                "",
                "Errors",
                "\n".join(f"- {error}" for error in report.errors),
            ]
        )

    return "\n".join(parts)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config-glob",
        default=DEFAULT_CONFIG_GLOB,
        help="Glob relative to repo root for bot configs",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print JSON instead of a text report",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    report = build_portfolio_report(config_glob=args.config_glob)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(render_text_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
