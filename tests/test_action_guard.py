"""Persistence, process ownership, and the actual monetary adapter boundaries."""

import json
import os
import select
import sqlite3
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
from adapters.persistence.operational_journal import SqliteOperationalJournal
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
        assert (
            FileActionGuard.from_env().pending()["operation_id"]
            == fields["withdrawOrderId"][0]
        )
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


def test_confirmed_withdrawal_rejection_clears_guard(monkeypatch):
    calls = []

    def transport(_session, request, **kwargs):
        calls.append(request)
        fields = parse_qs(request.body)
        assert request.url.endswith("/sapi/v1/capital/withdraw/apply")
        assert FileActionGuard.from_env().pending()["operation_id"] == fields["withdrawOrderId"][0]
        return _response(
            request,
            {"code": -4026, "msg": "User has insufficient balance"},
            400,
        )

    monkeypatch.setattr(requests.Session, "send", transport)
    client = Client("test-key", "test-secret", ping=False)
    try:
        with pytest.raises(BinanceAPIException) as raised:
            BinanceGateway(client).withdraw(
                coin="USDC",
                address="0xabc",
                amount=20,
                network="BSC",
            )
        assert raised.value.code == -4026
        assert FileActionGuard.from_env().pending() is None
        assert len(calls) == 1
    finally:
        client.close_connection()


def test_pending_deposit_rejection_cools_down_without_blocking_other_actions(monkeypatch):
    calls = []
    now = [1000.0]

    def transport(_session, request, **kwargs):
        calls.append(request)
        if len(calls) == 1:
            return _response(
                request,
                {"code": -9000, "msg": "[RW00441] Deposited funds are still being confirmed on the blockchain."},
                400,
            )
        return _response(request, {"id": "withdraw-after-cooldown"})

    monkeypatch.setattr(requests.Session, "send", transport)
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    client = Client("test-key", "test-secret", ping=False)
    try:
        gateway = BinanceGateway(client)
        with pytest.raises(BinanceAPIException) as raised:
            gateway.withdraw(coin="USDC", address="0xabc", amount=20, network="BSC")
        assert raised.value.code == -9000
        assert FileActionGuard.from_env().pending() is None
        other_action = FileActionGuard.from_env()
        other_action.begin("binance_order", "unrelated-order", {})
        other_action.complete("unrelated-order")
        other_action.release()
        with pytest.raises(RuntimeError, match="cooldown"):
            gateway.withdraw(coin="USDC", address="0xabc", amount=20, network="BSC")
        assert len(calls) == 1
        assert FileActionGuard.from_env().pending() is None
        now[0] += 120
        assert gateway.withdraw(coin="USDC", address="0xabc", amount=20, network="BSC")["id"] == "withdraw-after-cooldown"
        assert len(calls) == 2
        assert FileActionGuard.from_env().pending() is None
    finally:
        client.close_connection()


def test_other_minus_9000_withdrawal_remains_unknown(monkeypatch):
    calls = []

    def transport(_session, request, **kwargs):
        calls.append(request)
        return _response(request, {"code": -9000, "msg": "Internal withdrawal error"}, 400)

    monkeypatch.setattr(requests.Session, "send", transport)
    client = Client("test-key", "test-secret", ping=False)
    try:
        with pytest.raises(BinanceAPIException):
            BinanceGateway(client).withdraw(coin="USDC", address="0xabc", amount=20, network="BSC")
        assert FileActionGuard.from_env().pending() is not None
        with pytest.raises(ActionBlockedError):
            BinanceGateway(client).withdraw(coin="USDC", address="0xabc", amount=20, network="BSC")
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


def test_journal_intent_failure_prevents_order_submission(tmp_path):
    class FailingIntentJournal:
        def append(self, event_type, *args, **kwargs):
            assert event_type == "capital_action_intent"
            raise RuntimeError("journal unavailable")

    client = SimpleNamespace(create_order=MagicMock())
    guard = FileActionGuard(
        tmp_path / "pending.json",
        journal=FailingIntentJournal(),
    )

    with pytest.raises(RuntimeError, match="journal unavailable"):
        BinanceOrderExecutor(client, action_guard=guard).execute_market_order(ORDER)

    client.create_order.assert_not_called()
    assert guard.pending() is None


def test_journal_completion_failure_keeps_external_order_blocked(tmp_path):
    class FailingCompletionJournal:
        def append(self, event_type, *args, **kwargs):
            if event_type == "capital_action_completed":
                raise RuntimeError("journal unavailable")
            return 1

    calls = []

    def create_order(**parameters):
        calls.append(parameters)
        return {
            "symbol": parameters["symbol"],
            "side": parameters["side"],
            "clientOrderId": parameters["newClientOrderId"],
            "orderId": 17,
            "status": "FILLED",
            "origQty": "10",
            "executedQty": "10",
            "cummulativeQuoteQty": "20",
            "fills": [{"commission": "0.01", "commissionAsset": "THE"}],
        }

    guard = FileActionGuard(
        tmp_path / "pending.json",
        journal=FailingCompletionJournal(),
    )
    executor = BinanceOrderExecutor(
        SimpleNamespace(create_order=create_order),
        action_guard=guard,
    )

    with pytest.raises(RuntimeError, match="journal unavailable"):
        executor.execute_market_order(ORDER)

    assert len(calls) == 1
    assert guard.pending()["operation_id"] == calls[0]["newClientOrderId"]
    with pytest.raises(ActionBlockedError):
        executor.execute_market_order(ORDER)
    assert len(calls) == 1


def test_missing_journal_configuration_prevents_runtime_adapter_construction(
    monkeypatch
):
    monkeypatch.delenv("OPERATIONAL_JOURNAL_PATH", raising=False)
    monkeypatch.setattr(
        runner,
        "load_bot_config",
        MagicMock(return_value=SimpleNamespace(symbol="SUSDC")),
    )
    exchange_constructor = MagicMock()
    rpc_constructor = MagicMock()
    monkeypatch.setattr(runner, "ExchangeTradingService", exchange_constructor)
    monkeypatch.setattr(runner, "rpcClient", rpc_constructor)

    with pytest.raises(ValueError, match="OPERATIONAL_JOURNAL_PATH is required"):
        runner.run_bot()

    exchange_constructor.assert_not_called()
    rpc_constructor.assert_not_called()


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
    journal_path = Path(os.environ["OPERATIONAL_JOURNAL_PATH"])
    SqliteOperationalJournal(
        journal_path,
        run_id="run-before-crash",
        symbol="THEUSDC",
    )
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
    action_state_main([
        "--path", str(guard.path), "resolve",
        "--journal-path", str(journal_path), "--symbol", "THEUSDC",
        "--operation-id", "crashed-order",
        "--note", "Confirmed fill 17; balances reconciled", "--confirm-stopped",
    ])
    guard.ensure_clear()
    record = json.loads(Path(str(guard.path) + ".resolved.json").read_text())
    assert record["action"]["operation_id"] == "crashed-order"
    assert "fill 17" in record["note"]
    connection = sqlite3.connect(journal_path)
    try:
        resolution = connection.execute(
            """
            SELECT operation_id, event_type,
                   json_extract(payload_json, '$.status')
            FROM journal_events
            """
        ).fetchone()
    finally:
        connection.close()
    assert resolution == (
        "crashed-order",
        "capital_action_resolved",
        "operator_resolved",
    )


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


def test_action_guard_journals_intent_ready_observation_and_completion(tmp_path):
    journal_path = tmp_path / "operational.sqlite3"
    journal = SqliteOperationalJournal(
        journal_path,
        run_id="run-1",
        symbol="SUSDC",
    )
    guard = FileActionGuard(tmp_path / "pending.json", journal=journal)

    with journal.bind(
        iteration_id="iteration-1",
        attempt_id="attempt-1",
        workflow="trade",
    ):
        guard.begin("binance_order", "order-1", {"symbol": "SUSDC"})
        guard.observe("order-1", "submitted", {"exchange_order_id": 10})
        guard.complete("order-1", status="filled", details={"sold": "12.5"})
        guard.release()

    connection = sqlite3.connect(journal_path)
    try:
        rows = connection.execute(
            """
            SELECT event_type, iteration_id, attempt_id, operation_id, workflow
            FROM journal_events ORDER BY event_id
            """
        ).fetchall()
    finally:
        connection.close()

    assert rows == [
        ("capital_action_intent", "iteration-1", "attempt-1", "order-1", "trade"),
        ("capital_action_ready", "iteration-1", "attempt-1", "order-1", "trade"),
        ("capital_action_observed", "iteration-1", "attempt-1", "order-1", "trade"),
        ("capital_action_completed", "iteration-1", "attempt-1", "order-1", "trade"),
    ]
    assert guard.pending() is None


def test_action_guard_keeps_pending_when_ready_journal_write_fails(tmp_path):
    class FailingReadyJournal:
        def append(self, event_type, *args, **kwargs):
            if event_type == "capital_action_ready":
                raise RuntimeError("database unavailable")
            return 1

    guard = FileActionGuard(
        tmp_path / "pending.json",
        journal=FailingReadyJournal(),
    )

    with pytest.raises(RuntimeError, match="database unavailable"):
        guard.begin("evm_transaction", "tx-1", {"nonce": 1})

    assert guard.pending()["operation_id"] == "tx-1"
