#!/usr/bin/env python3
"""
Discover ICHI vaults across selected chains/DEXes and export a table-friendly CSV/JSON.

Primary discovery source:
- ICHI subgraphs (official URLs extracted from @ichidao/ichi-vaults-sdk)

Enrichment source:
- on-chain RPC for vault/pool/token metadata

Output goal:
- produce rows close to the user's manual spreadsheet:
  Network, DEX name, Deposit token, Paired token, TVL, thousand $, fee, link, mark, comments

Notes:
- TVL is computed on-chain from vault balances and current pool price
- USD TVL is best-effort; if neither token can be anchored to USD, the field is left blank
- CELO support requires CELO_RPC in .env or shell env
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, getcontext
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from web3 import Web3
from web3.middleware.proof_of_authority import ExtraDataToPOAMiddleware


getcontext().prec = 42

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "docs" / "ichi_vaults_discovery.csv"
PAGE_SIZE = 1000
REQUEST_TIMEOUT = 30


CHAIN_CONFIGS: dict[str, dict[str, Any]] = {
    "BASE": {
        "chain_id": 8453,
        "rpc_env": "BASE_RPC",
        "llama_slug": "base",
        "explorer_base": "https://basescan.org/address/",
        "dexes": {
            "Aerodrome": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v-3-aerodrome/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/nZnftbmERiB2tY6t2ika7kP9srTcKnYFEnqG3RKa38r",
                "graph_version": 2,
            },
            "AerodromeV2": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v-4-aerodrome/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/6FbCkQmWjtemPMkuxCtAE4btLBLLyxhh5zWnjUFi5Acf",
                "graph_version": 2,
            },
            "Aux": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v-2-aux-uniswap/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/6VPXnjNNHVD4pF42txnerqA8zjarFcLFcT6hjmLKurX4",
                "graph_version": 2,
            },
            "Equalizer": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v1-equalizer/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/FeWJod9KKVkeRrC7MB54cJNu9qYhoyNzDYPa8D62U2AS",
                "graph_version": 1,
            },
            "Equalizer2Thick": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v1-thick-equalizer/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/45JgzDREhiqSh1RXnJNzgPA7byxQWD8TpUHu4GuHYsdx",
                "graph_version": 1,
            },
            "Henjin": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v1-henjin/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/BBF1RTBGjEhMzoHg7WV4HYKj3rXxE6BZJGYe4n6BgkMv",
                "graph_version": 1,
            },
            "Hydrex": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v-2-hydrex/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/AusreZtgQFkkCDsvGZ6uLZxxCD3KwcpCjrE2sK3ZkW1J",
                "graph_version": 2,
            },
            "Kim": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v1-kim/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/BWxqY53LHYaYVCHiAjv8mHNPWL3HKaNbZoXt48CnthCw",
                "graph_version": 1,
            },
            "Pancakeswap": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v1-pancakeswap/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/AWny6b9W1v63MPFqeCSFQJt5dMP7xX1nzSCJd2zh8Dgd",
                "graph_version": 1,
            },
            "Quickswap": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v-2-quickswap/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/EJLBiJxWkpS4eNGErvpShfCzLnzhAv8GHFMe4kVTebY3",
                "graph_version": 2,
            },
            "Thirdfy": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v-2-thirdfy/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/5hB9frAcP8qbdMof5qmhE7tXu8hdaT1BeA8HBtvKb3KG",
                "graph_version": 2,
            },
            "Trebleswap": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v1-trebleswap/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/AdkJodYmr7P6xa221cwdhPBT3xZF3g7FftcrbRV4y75u",
                "graph_version": 1,
            },
            "TrebleswapV2": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v-2-trebleswap/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/E5F7onPEQgaXnASENVZEoaaAhMxaktzBj9rih4msXNAT",
                "graph_version": 2,
            },
            "UniswapV3": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/base-v-2-uniswap/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/EzLMDy8YSDAVw4HJEt7i6Zmo8TsU2bzVYZ1emPKWqTbM",
                "graph_version": 2,
            },
        },
    },
    "BSC": {
        "chain_id": 56,
        "rpc_env": "BSC_RPC",
        "llama_slug": "bsc",
        "explorer_base": "https://bscscan.com/address/",
        "dexes": {
            "UniswapV3": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/bnb-v1/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/A5d7JgbjDdfD2iSgArqdBUQubFEWHG264vCZuqWBiJDU",
                "graph_version": 1,
            },
            "Pancakeswap": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/bsc-v-2-pancakeswap/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/zGTwSohEE3tmbnoUSdm5PRTFVscBUPDGgpz2VHvN1vG",
                "graph_version": 2,
            },
            "Thena": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/bnb-v1-thena/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/6x5DWy8Tnber9jND8qbxjtCtus11tkkjd6r2qJphoLvf",
                "graph_version": 1,
            },
            "ThenaV3Fees": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/bsc-v3-thena-fees/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/CUDHBLjeeqpprHGZeesTi9kxtjsZTQnJrvuT4Sm8nyx5",
                "graph_version": 1,
            },
            "ThenaV3Rewards": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/bsc-v-2-thena-rw/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/hsjGcogPgNcYYmdXnZNedrbotTsFxSSn8Sso9FUWc25",
                "graph_version": 2,
            },
            "ThenaV4Rewards": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/bsc-v-4-thena-rw/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/oQ2dLgNeZYJcn8gqViDRrEm9r4vkXwbWgZaeUKqYw8h",
                "graph_version": 2,
            },
        },
    },
    "CELO": {
        "chain_id": 42220,
        "rpc_env": "CELO_RPC",
        "llama_slug": "celo",
        "explorer_base": "https://celoscan.io/address/",
        "dexes": {
            "Ubeswap": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/celo-v1-ubeswap/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/8N5VoyCYnFxFVLiMgNWXR9dMtcRrTRC1DjHwNeq5DzNY",
                "graph_version": 1,
            },
            "UniswapV3": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/celo-v1/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/7dD1q2C5qCXmQpGCgnUsHmFaufD9c9qfppNoeEjEfkLm",
                "graph_version": 1,
            },
            "Velodrome": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/celo-v-3-velodrome/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/B5bAxkSXt1oXaDJgTdP3UqigxcwgXjeBY51eo9WMmija",
                "graph_version": 2,
            },
        },
    },
    "SONIC": {
        "chain_id": 146,
        "rpc_env": "SONIC_RPC",
        "llama_slug": "sonic",
        "explorer_base": "https://sonicscan.org/address/",
        "dexes": {
            "Equalizer": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/sonic-v1-equalizer/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/nPdJMpi6vnGWYWwLXwkmtGe7qW6oUC28pmYPmWz2eY1",
                "graph_version": 1,
            },
            "SwapX": {
                "graph_url": "https://api.studio.thegraph.com/query/88584/sonic-v1-swapx/version/latest",
                "published_url": "https://gateway-arbitrum.network.thegraph.com/api/[api-key]/subgraphs/id/Gw1DrPbd1pBNorCWEfyb9i8txJ962qYqqPtuyX6iEH8u",
                "graph_version": 1,
            },
        },
    },
}

ERC20_ABI = [
    {
        "constant": True,
        "inputs": [],
        "name": "symbol",
        "outputs": [{"name": "", "type": "string"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "constant": True,
        "inputs": [],
        "name": "name",
        "outputs": [{"name": "", "type": "string"}],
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

VAULT_ABI = [
    {
        "inputs": [],
        "name": "token0",
        "outputs": [{"internalType": "address", "name": "", "type": "address"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "token1",
        "outputs": [{"internalType": "address", "name": "", "type": "address"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "allowToken0",
        "outputs": [{"internalType": "bool", "name": "", "type": "bool"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "allowToken1",
        "outputs": [{"internalType": "bool", "name": "", "type": "bool"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "pool",
        "outputs": [{"internalType": "address", "name": "", "type": "address"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "fee",
        "outputs": [{"internalType": "uint24", "name": "", "type": "uint24"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "getTotalAmounts",
        "outputs": [
            {"internalType": "uint256", "name": "total0", "type": "uint256"},
            {"internalType": "uint256", "name": "total1", "type": "uint256"},
        ],
        "stateMutability": "view",
        "type": "function",
    },
]

POOL_ABI = [
    {
        "inputs": [],
        "name": "globalState",
        "outputs": [
            {"internalType": "uint160", "name": "price", "type": "uint160"},
            {"internalType": "int24", "name": "tick", "type": "int24"},
            {"internalType": "uint16", "name": "fee", "type": "uint16"},
            {"internalType": "uint16", "name": "timepointIndex", "type": "uint16"},
            {"internalType": "uint16", "name": "communityFeeToken0", "type": "uint16"},
            {"internalType": "uint16", "name": "communityFeeToken1", "type": "uint16"},
            {"internalType": "bool", "name": "unlocked", "type": "bool"},
        ],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "slot0",
        "outputs": [
            {"internalType": "uint160", "name": "sqrtPriceX96", "type": "uint160"},
            {"internalType": "int24", "name": "tick", "type": "int24"},
            {"internalType": "uint16", "name": "observationIndex", "type": "uint16"},
            {"internalType": "uint16", "name": "observationCardinality", "type": "uint16"},
            {"internalType": "uint16", "name": "observationCardinalityNext", "type": "uint16"},
            {"internalType": "uint8", "name": "feeProtocol", "type": "uint8"},
            {"internalType": "bool", "name": "unlocked", "type": "bool"},
        ],
        "stateMutability": "view",
        "type": "function",
    },
]

USD_STABLES = {
    "USDC",
    "USDT",
    "USDBC",
    "USDC.E",
    "DAI",
    "LUSD",
    "FRAX",
    "FRXUSD",
    "USDE",
    "USDL",
    "USD1",
    "AZUSD",
    "PUSO",
}

BINANCE_SYMBOL_ALIASES = {
    "ETH": "ETH",
    "WETH": "ETH",
    "WEETH": "ETH",
    "WSTETH": "ETH",
    "STETH": "ETH",
    "CBETH": "ETH",
    "BTC": "BTC",
    "WBTC": "BTC",
    "CBBTC": "BTC",
    "TBTC": "BTC",
    "EBTC": "BTC",
    "WBNB": "BNB",
    "BNB": "BNB",
    "XRP": "XRP",
    "CBXRP": "XRP",
    "ADA": "ADA",
    "CBADA": "ADA",
    "DOGE": "DOGE",
    "CBDOGE": "DOGE",
    "LTC": "LTC",
    "CBLTC": "LTC",
    "EURC": "EUR",
    "TGBP": "GBP",
}


@dataclass(frozen=True)
class GraphVault:
    vault_address: str
    token0: str
    token1: str
    allow_token0: bool
    allow_token1: bool


@dataclass
class VaultRow:
    network: str
    dex_name: str
    deposit_token: str
    paired_token: str
    tvl_thousand_usd: str
    fee: str
    link: str
    mark: str
    comments: str
    vault_address: str
    pool_address: str
    token0_symbol: str
    token1_symbol: str
    token0_address: str
    token1_address: str
    deposit_token_address: str
    paired_token_address: str
    deposit_allowed_side: str
    holders_count: str
    raw_total_deposit: str
    raw_total_paired: str
    deposit_token_usd: str
    paired_token_usd: str


class PriceResolver:
    def __init__(self, *, session: requests.Session, enabled: bool):
        self._session = session
        self._enabled = enabled
        self._cache: dict[str, float | None] = {}

    def resolve_symbol_usd(self, symbol: str) -> float | None:
        symbol_up = (symbol or "").upper().strip()
        if not symbol_up:
            return None
        if symbol_up in USD_STABLES:
            return 1.0
        if not self._enabled:
            return None

        base_asset = BINANCE_SYMBOL_ALIASES.get(symbol_up)
        if not base_asset:
            return None
        if base_asset in self._cache:
            return self._cache[base_asset]

        ticker = f"{base_asset}USDT"
        url = "https://api.binance.com/api/v3/ticker/price"
        try:
            response = self._session.get(
                url,
                params={"symbol": ticker},
                timeout=REQUEST_TIMEOUT,
            )
            response.raise_for_status()
            payload = response.json()
            price = float(payload["price"])
        except Exception:
            price = None

        self._cache[base_asset] = price
        return price


def eprint(message: str) -> None:
    print(message, file=sys.stderr)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Discover ICHI vaults from subgraphs and enrich on-chain")
    parser.add_argument(
        "--chains",
        nargs="*",
        default=["BASE", "BSC", "CELO", "SONIC"],
        help="Chains to scan, e.g. BASE BSC",
    )
    parser.add_argument(
        "--dexes",
        nargs="*",
        default=[],
        help="Optional DEX filter, e.g. Hydrex UniswapV3",
    )
    parser.add_argument(
        "--limit-per-dex",
        type=int,
        default=0,
        help="Optional cap per chain/DEX after enrichment (0 = no limit)",
    )
    parser.add_argument(
        "--format",
        choices=("csv", "json"),
        default="csv",
        help="Output format",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="Path to write output",
    )
    parser.add_argument(
        "--estimate-usd",
        action="store_true",
        help="Best-effort USD estimation using stable tokens and public Binance spot prices",
    )
    return parser.parse_args()


def require_chain_config(name: str) -> dict[str, Any]:
    key = name.upper()
    if key not in CHAIN_CONFIGS:
        raise ValueError(f"Unsupported chain {name}. Available: {', '.join(sorted(CHAIN_CONFIGS))}")
    return CHAIN_CONFIGS[key]


def build_query(version: int) -> str:
    if version == 2:
        return """
        query Vaults($first: Int!, $skip: Int!) {
          ichiVaults(first: $first, skip: $skip, orderBy: id, orderDirection: asc) {
            id
            token0
            token1
            allowToken0
            allowToken1
          }
        }
        """
    return """
    query Vaults($first: Int!, $skip: Int!) {
      ichiVaults(first: $first, skip: $skip, orderBy: id, orderDirection: asc) {
        id
        tokenA
        tokenB
        allowTokenA
        allowTokenB
      }
    }
    """


def fetch_graph_vaults(
    *,
    session: requests.Session,
    graph_url: str,
    published_url: str | None,
    graph_version: int,
    limit: int,
) -> list[GraphVault]:
    query = build_query(graph_version)
    api_key = os.getenv("SUBGRAPH_API_KEY", "").strip()
    candidate_urls: list[str] = []
    if api_key and published_url:
        candidate_urls.append(published_url.replace("[api-key]", api_key))
    candidate_urls.append(graph_url)

    last_error: Exception | None = None
    for active_url in candidate_urls:
        rows: list[GraphVault] = []
        skip = 0
        try:
            while True:
                payload = {
                    "query": query,
                    "variables": {
                        "first": PAGE_SIZE if limit == 0 else min(PAGE_SIZE, max(limit - len(rows), 0)),
                        "skip": skip,
                    },
                }
                if payload["variables"]["first"] <= 0:
                    break

                response = session.post(active_url, json=payload, timeout=REQUEST_TIMEOUT)
                response.raise_for_status()
                body = response.json()
                if body.get("errors"):
                    raise RuntimeError(f"GraphQL errors from {active_url}: {body['errors']}")

                fetched = body["data"]["ichiVaults"]
                if not fetched:
                    break

                for item in fetched:
                    if graph_version == 2:
                        rows.append(
                            GraphVault(
                                vault_address=item["id"],
                                token0=item["token0"],
                                token1=item["token1"],
                                allow_token0=item["allowToken0"],
                                allow_token1=item["allowToken1"],
                            )
                        )
                    else:
                        rows.append(
                            GraphVault(
                                vault_address=item["id"],
                                token0=item["tokenA"],
                                token1=item["tokenB"],
                                allow_token0=item["allowTokenA"],
                                allow_token1=item["allowTokenB"],
                            )
                        )

                if len(fetched) < payload["variables"]["first"]:
                    break
                skip += len(fetched)

            return rows
        except Exception as exc:
            last_error = exc

    raise RuntimeError(f"All graph endpoints failed for {graph_url}: {last_error}")


def decimal_from_raw(raw_value: int, decimals: int) -> Decimal:
    return Decimal(raw_value) / (Decimal(10) ** Decimal(decimals))


def fmt_decimal(value: Decimal | None, places: int = 6) -> str:
    if value is None:
        return ""
    q = Decimal(10) ** -places
    return str(value.quantize(q).normalize())


def safe_checksum(address: str) -> str:
    return Web3.to_checksum_address(address)


def get_web3(chain_name: str, chain_cfg: dict[str, Any]) -> Web3:
    rpc_env = chain_cfg["rpc_env"]
    rpc_url = os.getenv(rpc_env)
    if not rpc_url:
        raise RuntimeError(f"Missing RPC URL in env: {rpc_env}")

    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": REQUEST_TIMEOUT}))
    try:
        w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    except ValueError:
        pass
    if not w3.is_connected():
        raise RuntimeError(f"Failed to connect to {chain_name} RPC via {rpc_env}")
    return w3


def load_token_meta(
    *,
    w3: Web3,
    cache: dict[str, dict[str, Any]],
    token_address: str,
) -> dict[str, Any]:
    key = token_address.lower()
    if key in cache:
        return cache[key]

    contract = w3.eth.contract(address=safe_checksum(token_address), abi=ERC20_ABI)
    symbol = contract.functions.symbol().call()
    decimals = contract.functions.decimals().call()
    name = contract.functions.name().call()
    meta = {
        "symbol": symbol,
        "decimals": decimals,
        "name": name,
    }
    cache[key] = meta
    return meta


def get_sqrt_price_x96(pool_contract) -> int:
    try:
        data = pool_contract.functions.globalState().call()
        return int(data[0])
    except Exception:
        try:
            # Some Algebra variants encode globalState() with a slightly different tuple shape.
            # For price purposes we only need the first 32-byte word: sqrtPriceX96 / price.
            raw = pool_contract.w3.eth.call(
                {
                    "to": pool_contract.address,
                    "data": Web3.keccak(text="globalState()")[:4],
                }
            )
            if len(raw) >= 32:
                return int.from_bytes(raw[:32], byteorder="big")
        except Exception:
            pass

        data = pool_contract.functions.slot0().call()
        return int(data[0])


def compute_deposit_price_per_paired(
    *,
    sqrt_price_x96: int,
    deposit_is_token0: bool,
    deposit_decimals: int,
    paired_decimals: int,
) -> Decimal:
    ratio = Decimal(sqrt_price_x96) / Decimal(2**96)
    if deposit_is_token0:
        return (Decimal(1) / (ratio**2)) * (Decimal(10) ** Decimal(paired_decimals - deposit_decimals))
    return (ratio**2) * (Decimal(10) ** Decimal(paired_decimals - deposit_decimals))


def infer_usd_prices(
    *,
    price_resolver: PriceResolver,
    deposit_symbol: str,
    paired_symbol: str,
    deposit_price_per_paired: Decimal | None,
) -> tuple[Decimal | None, Decimal | None]:
    deposit_usd = price_resolver.resolve_symbol_usd(deposit_symbol)
    paired_usd = price_resolver.resolve_symbol_usd(paired_symbol)

    dep = Decimal(str(deposit_usd)) if deposit_usd is not None else None
    pair = Decimal(str(paired_usd)) if paired_usd is not None else None

    if deposit_price_per_paired is None:
        return dep, pair

    if dep is None and pair is not None:
        try:
            dep = pair / deposit_price_per_paired
        except (InvalidOperation, ZeroDivisionError):
            dep = None

    if pair is None and dep is not None:
        try:
            pair = dep * deposit_price_per_paired
        except InvalidOperation:
            pair = None

    return dep, pair


def enrich_vault(
    *,
    network: str,
    dex_name: str,
    chain_cfg: dict[str, Any],
    graph_vault: GraphVault,
    w3: Web3,
    token_cache: dict[str, dict[str, Any]],
    price_resolver: PriceResolver,
) -> VaultRow:
    vault_address = safe_checksum(graph_vault.vault_address)
    vault = w3.eth.contract(address=vault_address, abi=VAULT_ABI)

    token0_addr = safe_checksum(vault.functions.token0().call())
    token1_addr = safe_checksum(vault.functions.token1().call())
    allow0 = bool(vault.functions.allowToken0().call())
    allow1 = bool(vault.functions.allowToken1().call())
    pool_address = safe_checksum(vault.functions.pool().call())

    try:
        fee_raw = vault.functions.fee().call()
        fee = str(fee_raw)
    except Exception:
        fee = ""

    total0_raw, total1_raw = vault.functions.getTotalAmounts().call()
    token0_meta = load_token_meta(w3=w3, cache=token_cache, token_address=token0_addr)
    token1_meta = load_token_meta(w3=w3, cache=token_cache, token_address=token1_addr)

    if allow0 and not allow1:
        deposit_token = token0_meta
        paired_token = token1_meta
        deposit_address = token0_addr
        paired_address = token1_addr
        deposit_side = "token0"
        deposit_total = decimal_from_raw(total0_raw, token0_meta["decimals"])
        paired_total = decimal_from_raw(total1_raw, token1_meta["decimals"])
        deposit_is_token0 = True
    elif allow1 and not allow0:
        deposit_token = token1_meta
        paired_token = token0_meta
        deposit_address = token1_addr
        paired_address = token0_addr
        deposit_side = "token1"
        deposit_total = decimal_from_raw(total1_raw, token1_meta["decimals"])
        paired_total = decimal_from_raw(total0_raw, token0_meta["decimals"])
        deposit_is_token0 = False
    else:
        deposit_token = {"symbol": ""}
        paired_token = {"symbol": ""}
        deposit_address = ""
        paired_address = ""
        deposit_side = "ambiguous"
        deposit_total = Decimal(0)
        paired_total = Decimal(0)
        deposit_is_token0 = False

    deposit_price_per_paired: Decimal | None = None
    tvl_usd: Decimal | None = None
    deposit_usd: Decimal | None = None
    paired_usd: Decimal | None = None

    if deposit_side != "ambiguous":
        pool = w3.eth.contract(address=pool_address, abi=POOL_ABI)
        sqrt_price_x96 = get_sqrt_price_x96(pool)
        deposit_price_per_paired = compute_deposit_price_per_paired(
            sqrt_price_x96=sqrt_price_x96,
            deposit_is_token0=deposit_is_token0,
            deposit_decimals=deposit_token["decimals"],
            paired_decimals=paired_token["decimals"],
        )

        deposit_usd, paired_usd = infer_usd_prices(
            price_resolver=price_resolver,
            deposit_symbol=deposit_token["symbol"],
            paired_symbol=paired_token["symbol"],
            deposit_price_per_paired=deposit_price_per_paired,
        )

        if deposit_usd is not None and paired_usd is not None:
            tvl_usd = (deposit_total * deposit_usd) + (paired_total * paired_usd)

    tvl_thousand_usd = ""
    if tvl_usd is not None:
        tvl_thousand_usd = fmt_decimal(tvl_usd / Decimal(1000), places=2)

    return VaultRow(
        network=network,
        dex_name=dex_name,
        deposit_token=deposit_token.get("symbol", ""),
        paired_token=paired_token.get("symbol", ""),
        tvl_thousand_usd=tvl_thousand_usd,
        fee=fee,
        link=f"{chain_cfg['explorer_base']}{vault_address}",
        mark="",
        comments="",
        vault_address=vault_address,
        pool_address=pool_address,
        token0_symbol=token0_meta["symbol"],
        token1_symbol=token1_meta["symbol"],
        token0_address=token0_addr,
        token1_address=token1_addr,
        deposit_token_address=deposit_address,
        paired_token_address=paired_address,
        deposit_allowed_side=deposit_side,
        holders_count="",
        raw_total_deposit=fmt_decimal(deposit_total, places=10),
        raw_total_paired=fmt_decimal(paired_total, places=10),
        deposit_token_usd=fmt_decimal(deposit_usd, places=6),
        paired_token_usd=fmt_decimal(paired_usd, places=6),
    )


def row_to_export_dict(row: VaultRow) -> dict[str, Any]:
    return {
        "Network": row.network,
        "DEX name": row.dex_name,
        "Deposit token": row.deposit_token,
        "Paired token": row.paired_token,
        "TVL, thousand $": row.tvl_thousand_usd,
        "fee": row.fee,
        "link": row.link,
        "mark": row.mark,
        "comments": row.comments,
        "vault_address": row.vault_address,
        "pool_address": row.pool_address,
        "token0_symbol": row.token0_symbol,
        "token1_symbol": row.token1_symbol,
        "token0_address": row.token0_address,
        "token1_address": row.token1_address,
        "deposit_token_address": row.deposit_token_address,
        "paired_token_address": row.paired_token_address,
        "deposit_allowed_side": row.deposit_allowed_side,
        "holders_count": row.holders_count,
        "raw_total_deposit": row.raw_total_deposit,
        "raw_total_paired": row.raw_total_paired,
        "deposit_token_usd": row.deposit_token_usd,
        "paired_token_usd": row.paired_token_usd,
    }


def write_output(rows: list[VaultRow], output_path: Path, fmt: str) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    export_rows = [row_to_export_dict(row) for row in rows]

    if fmt == "json":
        output_path.write_text(json.dumps(export_rows, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    fieldnames = list(export_rows[0].keys()) if export_rows else [
        "Network",
        "DEX name",
        "Deposit token",
        "Paired token",
        "TVL, thousand $",
        "fee",
        "link",
        "mark",
        "comments",
    ]

    with output_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(export_rows)


def main() -> int:
    load_dotenv(ROOT / ".env")
    args = parse_args()

    selected_chains = [chain.upper() for chain in args.chains]
    selected_dexes = {dex.lower() for dex in args.dexes}

    output_path = Path(args.output).resolve()
    session = requests.Session()
    price_resolver = PriceResolver(session=session, enabled=args.estimate_usd)

    all_rows: list[VaultRow] = []

    for chain_name in selected_chains:
        chain_cfg = require_chain_config(chain_name)
        try:
            w3 = get_web3(chain_name, chain_cfg)
        except Exception as exc:
            eprint(f"[warn] skipping {chain_name}: {exc}")
            continue

        token_cache: dict[str, dict[str, Any]] = {}
        dex_items = chain_cfg["dexes"].items()
        if selected_dexes:
            dex_items = [
                (dex_name, dex_cfg)
                for dex_name, dex_cfg in dex_items
                if dex_name.lower() in selected_dexes
            ]

        for dex_name, dex_cfg in dex_items:
            eprint(f"[info] scanning {chain_name}/{dex_name}")
            started = time.time()
            try:
                graph_rows = fetch_graph_vaults(
                    session=session,
                    graph_url=dex_cfg["graph_url"],
                    published_url=dex_cfg.get("published_url"),
                    graph_version=dex_cfg["graph_version"],
                    limit=args.limit_per_dex,
                )
            except Exception as exc:
                eprint(f"[warn] failed graph scan for {chain_name}/{dex_name}: {exc}")
                continue

            if args.limit_per_dex:
                graph_rows = graph_rows[: args.limit_per_dex]

            eprint(f"[info] {chain_name}/{dex_name}: discovered {len(graph_rows)} vaults from graph")

            for idx, graph_row in enumerate(graph_rows, start=1):
                try:
                    row = enrich_vault(
                        network=chain_name,
                        dex_name=dex_name,
                        chain_cfg=chain_cfg,
                        graph_vault=graph_row,
                        w3=w3,
                        token_cache=token_cache,
                        price_resolver=price_resolver,
                    )
                    all_rows.append(row)
                except Exception as exc:
                    eprint(
                        f"[warn] enrich failed {chain_name}/{dex_name} "
                        f"{graph_row.vault_address} ({idx}/{len(graph_rows)}): {exc}"
                    )

            elapsed = time.time() - started
            eprint(f"[info] finished {chain_name}/{dex_name} in {elapsed:.1f}s")

    all_rows.sort(key=lambda row: (row.network, row.dex_name, row.deposit_token, row.paired_token, row.vault_address))
    write_output(all_rows, output_path, args.format)
    eprint(f"[done] wrote {len(all_rows)} rows to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
