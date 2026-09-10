"""Run the actual runner against unfunded, controlled RPC/HTTP responses.

This covers tracked configuration, installed libraries, constructors, initial
reset, one guarded iteration and signal-driven shutdown. Zero deposit balance
deliberately defers storage discovery; no vault execution or live API behavior
is claimed. All tracked configurations currently disable the price stream.
"""

import json
import signal
import sqlite3
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import dotenv.main
import pytest
import requests
from binance.client import Client
from eth_abi import encode
from loguru import logger
from web3 import HTTPProvider, Web3

from app.runners import runner
from settings.bot_config import BotConfig


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PAIR_CONFIGS = sorted((PROJECT_ROOT / "configs").glob("params_*.json"))
assert PAIR_CONFIGS, "No tracked pair configurations found for startup validation"


class _UnfundedTransports:
    """Only the reads needed to start an unfunded bot; every write is forbidden."""

    def __init__(self, config):
        self.config = config
        self.rpc_calls = []
        self.http_calls = []
        self.violations = []
        self.decimals = {
            config["vault_address"].lower(): 18,
            config["deposit_token_adress"].lower(): config["deposit_token_decimals"],
            config["paired_token_adress"].lower(): config["paired_token_decimals"],
        }

    def reject(self, message):
        # Some production recovery handlers catch exceptions: retain the failure.
        self.violations.append(message)
        raise AssertionError(message)

    def rpc_request(self, method, params):
        self.rpc_calls.append((method, params))
        if len(self.rpc_calls) > 150:
            self.reject("Unbounded RPC activity during startup")
        if method == "web3_clientVersion":
            result = "offline-startup-fixture"
        elif method == "eth_chainId":
            result = hex(self.config["CHAIN_ID"])
        elif method == "eth_getBalance":
            if self.config.get("wrapped_native_deposit"):
                amount = int(Decimal(str(self.config["native_gas_reserve"])) * 10**18)
            elif self.config["network"] == "SONIC":
                amount = 0
            else:
                amount = 3 * 10**18  # Enough gas; never a reason to buy or withdraw.
            result = hex(amount)
        elif method == "eth_call":
            result = self.contract_read(params[0])
        else:
            self.reject(f"Unexpected RPC method: {method}")
        return {"jsonrpc": "2.0", "id": len(self.rpc_calls), "result": result}

    def contract_read(self, transaction):
        destination = transaction["to"].lower()
        data = transaction["data"]
        selector = data[:10]
        if selector == "0x313ce567" and destination in self.decimals:
            types, values = ["uint8"], [self.decimals[destination]]
        elif selector == "0x70a08231" and destination in self.decimals:
            types, values = ["uint256"], [0]
        elif destination == self.config["vault_address"].lower():
            if selector == "0x" + Web3.keccak(text="allowToken0()")[:4].hex():
                types, values = ["bool"], [True]
            elif selector == "0x" + Web3.keccak(text="getTotalAmounts()")[:4].hex():
                types, values = ["uint256", "uint256"], [0, 0]
            else:
                self.reject(f"Unexpected vault call: {selector}")
        elif destination == self.config["pool_id"].lower():
            if selector != "0x" + Web3.keccak(text="globalState()")[:4].hex():
                self.reject(f"Unexpected pool call: {selector}")
            if self.config["network"] == "BSC":
                types = ["uint160", "int24", "uint16", "uint16", "uint16", "uint16", "bool"]
                values = [2**96, 0, 100, 0, 0, 0, True]
            else:
                types = ["uint160", "int24", "uint16", "uint8", "uint16", "bool"]
                values = [2**96, 0, 100, 0, 0, True]
        else:
            self.reject(f"Unexpected contract destination: {destination}")
        return "0x" + encode(types, values).hex()

    def http_send(self, request):
        parsed = urlsplit(request.url)
        query = parse_qs(parsed.query)
        self.http_calls.append(request)
        if len(self.http_calls) > 100:
            self.reject("Unbounded Binance activity during startup")
        if request.method != "GET" or parsed.hostname not in {"api.binance.com", "fapi.binance.com"}:
            self.reject(f"Unexpected HTTP action: {request.method} {parsed.hostname}{parsed.path}")
        if parsed.path == "/api/v3/ping":
            payload = {}
        elif parsed.path == "/api/v3/exchangeInfo":
            payload = {"symbols": [
                {
                    "symbol": base + quote, "baseAsset": base, "quoteAsset": quote,
                    "status": "TRADING", "isSpotTradingAllowed": True,
                    "quoteOrderQtyMarketAllowed": True, "quoteAssetPrecision": 8,
                    "filters": [{"filterType": "LOT_SIZE", "minQty": step,
                                 "maxQty": "9000000", "stepSize": step}],
                }
                for base, quote, step in [("S", "USDC", "0.1"), ("S", "USDT", "0.1"), ("USDC", "USDT", "1")]
            ]}
        elif parsed.path == "/api/v3/account":
            assets = {"USDT", "USDC", "BNB", "ETH", self.config["deposit_token_name"], self.config["paired_token_name"]}
            payload = {"balances": [{"asset": asset, "free": "0", "locked": "0"} for asset in sorted(assets)]}
        elif parsed.path == "/sapi/v1/asset/tradeFee":
            payload = [{"symbol": query["symbol"][0], "makerCommission": "0.001", "takerCommission": "0.001"}]
        elif parsed.path == "/fapi/v3/positionRisk":
            payload = []
        elif parsed.path == "/api/v3/ticker/price":
            payload = {"symbol": query["symbol"][0], "price": "1"}
        else:
            self.reject(f"Unexpected Binance endpoint: {parsed.path}")
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(payload).encode()
        response.headers["Content-Type"] = "application/json"
        response.url = request.url
        response.request = request
        return response


@pytest.mark.parametrize("config_path", PAIR_CONFIGS, ids=lambda path: path.stem)
def test_tracked_pair_starts_resets_enters_loop_and_stops(config_path, tmp_path, monkeypatch):
    tracked = json.loads(config_path.read_text())
    # Exact tracked paths/content are used, while relative output stays temporary.
    (tmp_path / "configs").symlink_to(PROJECT_ROOT / "configs", target_is_directory=True)
    (tmp_path / "abis").symlink_to(PROJECT_ROOT / "abis", target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"pair={config_path.stem.removeprefix('params_')}\n"
        "BINANCE_API_KEY=offline-startup-key\n"
        "BINANCE_API_SECRET=offline-startup-secret\n"
        f"PRIVATE_KEY={'ab' * 32}\n"
        f"{tracked['network']}_RPC=http://startup.invalid\n"
    )
    # Exercise the installed dotenv parser, but never search for a real .env.
    monkeypatch.delenv("PYTHON_DOTENV_DISABLED", raising=False)
    for variable in ["pair", "BINANCE_API_KEY", "BINANCE_API_SECRET", "PRIVATE_KEY", f"{tracked['network']}_RPC"]:
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(dotenv.main, "find_dotenv", lambda: str(env_file))
    monkeypatch.setenv("CAPITAL_TARGETS_PATH", str(tmp_path / "capital_targets.json"))
    monkeypatch.setenv("DEPOSIT_RATIO_CHECKS_PATH", str(tmp_path / "deposit_ratio_checks.jsonl"))

    transport = _UnfundedTransports(tracked)
    monkeypatch.setattr(HTTPProvider, "make_request", lambda self, method, params: transport.rpc_request(method, params))
    monkeypatch.setattr(requests.Session, "send", lambda self, request, **kwargs: transport.http_send(request))
    handlers = {}
    monkeypatch.setattr(signal, "signal", lambda signum, handler: handlers.setdefault(signum, handler))
    captured = {}
    waits = []
    original_install = runner.install_signal_handlers

    def install_and_observe(bot):
        captured["bot"] = bot
        captured["reset_state"] = bot.balance_state
        captured["startup_rpc_calls"] = list(transport.rpc_calls)
        original_install(bot)

        def stop_on_first_wait(timeout=None):
            waits.append(timeout)
            handlers[signal.SIGTERM](signal.SIGTERM, None)
            return bot.stop_event.is_set()

        monkeypatch.setattr(bot.stop_event, "wait", stop_on_first_wait)

    monkeypatch.setattr(runner, "install_signal_handlers", install_and_observe)
    errors = []
    sink = logger.add(lambda message: errors.append(message.record["message"]), level="WARNING")
    try:
        runner.run_bot()
    finally:
        logger.remove(sink)
        if "bot" in captured:
            captured["bot"].stop()
            captured["bot"].price_stream.stop()
            captured["bot"].exchange.client.close_connection()

    bot = captured["bot"]
    assert isinstance(bot.config, BotConfig)
    assert {key: asdict(bot.config)[key] for key in tracked} == tracked
    assert isinstance(bot.exchange.client, Client)
    assert isinstance(bot.rpcClient.w3, Web3)
    assert bot.exchange.gateway.action_guard is bot.action_guard
    assert bot.exchange.order_executor.action_guard is bot.action_guard
    assert bot.rpcClient.tx_sender.action_guard is bot.action_guard
    assert bot.exchange.client.API_KEY == "offline-startup-key"
    assert bot.rpcClient.w3.provider.endpoint_uri == "http://startup.invalid"
    assert bot.rpcClient.deposit_token_decimals == tracked["deposit_token_decimals"]
    assert bot.rpcClient.paired_token_decimals == tracked["paired_token_decimals"]
    assert captured["reset_state"] is not None
    assert any(
        method == "eth_call"
        and params[0]["to"].lower() == tracked["vault_address"].lower()
        and params[0]["data"].startswith("0x70a08231")
        for method, params in captured["startup_rpc_calls"]
    )  # The initial reset checked LP inventory before runner installed signals.
    assert bot.rpc_simulation_service.slot_discovery_blocked_by_low_balance is True
    assert bot.first_step is False  # The real pre-trade/volatility path was reached.
    assert bot._last_capital_sync_time > 0
    assert waits and len(waits) <= 2
    assert bot.stop_event.is_set()
    assert bot.price_stream._running is False
    assert set(handlers) == {signal.SIGINT, signal.SIGTERM}
    assert transport.violations == []
    assert errors == []
    assert any(urlsplit(call.url).path == "/api/v3/account" for call in transport.http_calls)
    assert any(method == "eth_call" for method, _ in transport.rpc_calls)
    signed = [call for call in transport.http_calls if "signature=" in call.url]
    assert signed
    assert all(call.headers["X-MBX-APIKEY"] == "offline-startup-key" for call in signed)

    connection = sqlite3.connect(tmp_path / "operational_journal.sqlite3")
    try:
        event_types = {
            row[0]
            for row in connection.execute("SELECT event_type FROM journal_events")
        }
        integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
        iterations = connection.execute(
            """
            SELECT event_type, iteration_id,
                   json_extract(payload_json, '$.iteration_id')
            FROM journal_events
            WHERE event_type IN (
                'runtime_iteration_started', 'runtime_iteration_finished'
            )
            ORDER BY event_id
            """
        ).fetchall()
    finally:
        connection.close()
    assert {
        "runtime_run_started",
        "runtime_iteration_started",
        "runtime_iteration_finished",
        "runtime_run_finished",
    } <= event_types
    assert len(iterations) == 2
    assert iterations[0][1] == iterations[1][1] == iterations[0][2] == iterations[1][2]
    assert integrity == "ok"
