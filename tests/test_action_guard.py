"""Persistence, process ownership, and the actual monetary adapter boundaries."""

import json
import os
import select
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs

import pytest
import requests
from binance.client import Client
from binance.exceptions import BinanceAPIException
from eth_account import Account

from adapters.chain.evm.tx_sender import EvmTxSender
from adapters.exchange.binance.binance_executor import BinanceOrderExecutor
from adapters.exchange.binance.binance_gateway import BinanceGateway
from adapters.persistence.action_guard import FileActionGuard
from app.bot import ArbBot
from app.ports.action_guard import ActionBlockedError, ActionBusyError
from app.runners import runner
from domain.models.exchange import OrderRequest
from scripts.action_state import main as action_state_main


ORDER = OrderRequest("THEUSDC", "SELL", "10", None, "THE", "USDC")


def _response(request, payload, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(payload).encode()
    response.request = request
    response.url = request.url
    return response


def _fill(fields, status="FILLED"):
    return {
        "symbol": fields["symbol"][0], "side": fields["side"][0],
        "clientOrderId": fields["newClientOrderId"][0], "orderId": 17,
        "status": status, "origQty": "10", "executedQty": "3" if status == "PARTIALLY_FILLED" else "10",
        "cummulativeQuoteQty": "6" if status == "PARTIALLY_FILLED" else "20",
        "fills": [{"commission": "0.001", "commissionAsset": "BNB"}],
    }


@pytest.mark.parametrize("outcome", ["lost_response", "pending_fill", "wrong_identity"])
def test_unknown_order_blocks_new_runtime_and_other_capital_actions(monkeypatch, outcome):
    requests_seen, sold = [], []

    def transport(_session, request, **kwargs):
        requests_seen.append(request)
        fields = parse_qs(request.body)
        # The persisted identity must exist before the external effect.
        pending = FileActionGuard.from_env().pending()
        assert pending["operation_id"] == fields["newClientOrderId"][0]
        sold.append(3 if outcome == "pending_fill" else 10)
        if outcome == "lost_response":
            raise requests.Timeout("Response lost after matching")
        payload = _fill(fields, "PARTIALLY_FILLED" if outcome == "pending_fill" else "FILLED")
        if outcome == "wrong_identity":
            payload["clientOrderId"] = "unrelated-order"
        return _response(request, payload)

    monkeypatch.setattr(requests.Session, "send", transport)
    client = Client("test-key", "test-secret", ping=False)
    try:
        executor = BinanceOrderExecutor(client)
        if outcome == "pending_fill":
            assert executor.execute_market_order(ORDER).completed is False
        else:
            with pytest.raises((requests.Timeout, ValueError)):
                executor.execute_market_order(ORDER)

        # Fresh owners retain no in-memory knowledge of the original operation.
        fresh = BinanceOrderExecutor(client)
        with pytest.raises(ActionBlockedError):
            fresh.execute_market_order(ORDER)
        with pytest.raises(ActionBlockedError):
            BinanceGateway(client).withdraw(coin="USDC", amount=20, address="0xabc", network="BSC")

        chain = SimpleNamespace(eth=SimpleNamespace(account=Account, send_raw_transaction=MagicMock()))
        key = "0x" + "01" * 32
        sender = EvmTxSender(w3=chain, private_key=key, sender_address=Account.from_key(key).address, chain_id=56)
        with pytest.raises(ActionBlockedError):
            sender.send_with_nonce_retry({"nonce": 0, "gas": 21000, "gasPrice": 1, "to": "0x" + "33" * 20, "value": 1, "chainId": 56})
        chain.eth.send_raw_transaction.assert_not_called()

        bot = ArbBot.__new__(ArbBot)
        bot.action_guard = FileActionGuard.from_env()
        bot._get_trading_step_orchestrator = MagicMock()
        with pytest.raises(ActionBlockedError):
            bot.step()
        bot._get_trading_step_orchestrator.assert_not_called()

        exchange_constructor, rpc_constructor = MagicMock(), MagicMock()
        monkeypatch.setattr(runner, "ExchangeTradingService", exchange_constructor)
        monkeypatch.setattr(runner, "rpcClient", rpc_constructor)
        with pytest.raises(ActionBlockedError):
            runner.run_bot()
        exchange_constructor.assert_not_called()
        rpc_constructor.assert_not_called()
    finally:
        client.close_connection()
    assert sold == [3 if outcome == "pending_fill" else 10]
    assert len(requests_seen) == 1


@pytest.mark.parametrize("code,message,blocked", [
    (-2010, "Order rejected", False),
    (-1013, "Filter failure: MIN_NOTIONAL", False),
    (-2010, "Duplicate order sent.", True),
    (-1007, "Execution status unknown", True),
])
def test_confirmed_rejection_is_distinct_from_unknown_or_duplicate_identity(monkeypatch, code, message, blocked):
    calls = []

    def transport(_session, request, **kwargs):
        calls.append(request)
        if len(calls) == 1:
            return _response(request, {"code": code, "msg": message}, 400)
        return _response(request, _fill(parse_qs(request.body)))

    monkeypatch.setattr(requests.Session, "send", transport)
    client = Client("test-key", "test-secret", ping=False)
    try:
        with pytest.raises(BinanceAPIException):
            BinanceOrderExecutor(client).execute_market_order(ORDER)
        if blocked:
            with pytest.raises(ActionBlockedError):
                BinanceOrderExecutor(client).execute_market_order(ORDER)
            assert len(calls) == 1
        else:
            assert BinanceOrderExecutor(client).execute_market_order(ORDER).completed is True
            assert FileActionGuard.from_env().pending() is None
            assert len(calls) == 2
    finally:
        client.close_connection()


def test_lost_withdrawal_response_preserves_request_identity_and_blocks_orders(monkeypatch):
    calls = []

    def transport(_session, request, **kwargs):
        calls.append(request)
        fields = parse_qs(request.body)
        assert request.url.endswith("/sapi/v1/capital/withdraw/apply")
        assert FileActionGuard.from_env().pending()["operation_id"] == fields["withdrawOrderId"][0]
        raise requests.Timeout("Withdrawal accepted; response lost")

    monkeypatch.setattr(requests.Session, "send", transport)
    client = Client("test-key", "test-secret", ping=False)
    try:
        with pytest.raises(requests.Timeout):
            BinanceGateway(client).withdraw(coin="USDC", address="0xabc", amount=20, network="BSC")
        with pytest.raises(ActionBlockedError):
            BinanceOrderExecutor(client).execute_market_order(ORDER)
        assert len(calls) == 1
    finally:
        client.close_connection()


def test_accepted_withdrawal_stays_blocked_until_destination_confirmation():
    client = SimpleNamespace(withdraw=MagicMock(return_value={"id": "withdraw-1"}))
    gateway = BinanceGateway(client)

    accepted = gateway.withdraw(
        coin="BNB",
        address="0xabc",
        amount=3.4,
        network="BSC",
        retain_until_destination=True,
    )

    operation_id = accepted["action_operation_id"]
    pending = FileActionGuard.from_env().pending()
    assert pending["kind"] == "binance_withdrawal"
    assert pending["operation_id"] == operation_id
    with pytest.raises(ActionBlockedError, match=operation_id):
        FileActionGuard.from_env().ensure_clear()
    with pytest.raises(ActionBlockedError):
        BinanceOrderExecutor(SimpleNamespace(create_order=MagicMock())).execute_market_order(ORDER)

    gateway.confirm_withdrawal(operation_id)

    FileActionGuard.from_env().ensure_clear()


def test_persistence_failure_prevents_order_submission(monkeypatch):
    def fail_sync(_fd):
        raise OSError("Disk unavailable")

    monkeypatch.setattr(os, "fsync", fail_sync)
    client = SimpleNamespace(create_order=MagicMock())
    with pytest.raises(ActionBlockedError, match="persist"):
        BinanceOrderExecutor(client).execute_market_order(ORDER)
    client.create_order.assert_not_called()


@pytest.mark.parametrize("content", ["", "{", "{}", '{"version": 2}'])
def test_corrupt_state_blocks_instead_of_becoming_empty(content):
    guard = FileActionGuard.from_env()
    guard.path.write_text(content)
    with pytest.raises(ActionBlockedError):
        guard.ensure_clear()
    with pytest.raises(ActionBlockedError):
        guard.begin("binance_order", "new-order", {})
    assert guard.path.read_text() == content


def test_crashed_process_leaves_durable_barrier_and_resolution_requires_exact_identity(capsys):
    guard = FileActionGuard.from_env()
    code = "from adapters.persistence.action_guard import FileActionGuard; import os; FileActionGuard.from_env().begin('binance_order', 'crashed-order', {'symbol': 'THEUSDC'}); os._exit(7)"
    result = subprocess.run([sys.executable, "-c", code], timeout=10, capture_output=True)
    assert result.returncode == 7, result.stderr.decode()
    with pytest.raises(ActionBlockedError, match="crashed-order"):
        guard.ensure_clear()
    action_state_main(["--path", str(guard.path), "status"])
    assert json.loads(capsys.readouterr().out)["operation_id"] == "crashed-order"
    with pytest.raises(ActionBlockedError, match="identity"):
        guard.resolve("another-order", "checked")
    with pytest.raises(ValueError, match="note"):
        guard.resolve("crashed-order", " ")
    action_state_main(["--path", str(guard.path), "resolve", "--operation-id", "crashed-order", "--note", "Confirmed fill 17; balances reconciled", "--confirm-stopped"])
    guard.ensure_clear()
    record = json.loads(Path(str(guard.path) + ".resolved.json").read_text())
    assert record["action"]["operation_id"] == "crashed-order"
    assert "fill 17" in record["note"]


def test_live_process_lock_prevents_competing_submission_and_manual_resolution():
    guard = FileActionGuard.from_env()
    code = "from adapters.persistence.action_guard import FileActionGuard; g=FileActionGuard.from_env(); g.begin('binance_order', 'live-order', {}); print('ready', flush=True); input(); g.complete('live-order'); g.release()"
    child = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert select.select([child.stdout], [], [], 5)[0], "Child did not acquire action lock"
        assert child.stdout.readline().strip() == "ready"
        with pytest.raises(ActionBusyError):
            guard.ensure_clear()
        with pytest.raises(ActionBusyError):
            guard.begin("evm_transaction", "other", {})
        with pytest.raises(ActionBusyError):
            guard.resolve("live-order", "must not clear live action")
        _out, error = child.communicate("done\n", timeout=5)
        assert child.returncode == 0, error
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate(timeout=5)
    guard.ensure_clear()


def test_outer_workflow_lock_prevents_interleaving_between_confirmed_actions():
    guard = FileActionGuard.from_env()
    probe = (
        "from adapters.persistence.action_guard import FileActionGuard; "
        "from app.ports.action_guard import ActionBusyError; "
        "\ntry: FileActionGuard.from_env().ensure_clear()"
        "\nexcept ActionBusyError: raise SystemExit(0)"
        "\nraise SystemExit(9)"
    )
    with guard.hold():
        guard.begin("evm_transaction", "deposit", {})
        guard.complete("deposit")
        guard.release()  # Ends the nested action lease, not the workflow lease.
        between = subprocess.run([sys.executable, "-c", probe], timeout=10, capture_output=True)
        assert between.returncode == 0, between.stderr.decode()
        guard.begin("evm_transaction", "withdraw", {})
        guard.complete("withdraw")
        guard.release()
    guard.ensure_clear()


def test_state_path_is_required_and_cannot_be_relative(monkeypatch):
    monkeypatch.delenv("ACTION_STATE_PATH")
    with pytest.raises(ValueError, match="required"):
        FileActionGuard.from_env()
    monkeypatch.setenv("ACTION_STATE_PATH", "pending.json")
    with pytest.raises(ValueError, match="absolute"):
        FileActionGuard.from_env()
