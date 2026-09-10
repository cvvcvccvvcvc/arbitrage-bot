import json

from adapters.persistence.operational_journal import SqliteOperationalJournal
from scripts.operational_journal import main


def _database(tmp_path):
    path = tmp_path / "operational.sqlite3"
    journal = SqliteOperationalJournal(path, run_id="run-1", symbol="SUSDC")
    journal.append(
        "runtime_iteration_started",
        {"iteration_id": "iteration-1"},
        event_key="iteration:iteration-1:started",
        iteration_id="iteration-1",
    )
    journal.append(
        "trade_plan_recorded",
        {
            "accepted": True,
            "skip_reason": None,
            "planning_elapsed_ms": 12.0,
            "market": {"signed_discrepancy_vs_spot": 0.5},
            "simulation": {
                "trade_amount": 100.0,
                "expected_pnl_after_costs_usd": 1.2,
                "sell_route": {"name": "direct"},
            },
        },
        event_key="trade:attempt-1:plan",
        iteration_id="iteration-1",
        attempt_id="attempt-1",
    )
    with journal.bind(attempt_id="attempt-1", workflow="trade"):
        journal.append(
            "trade_execution_finished",
            {"status": "success", "reason": "ok"},
            event_key="trade:attempt-1:execution_finished",
        )
        journal.append(
            "trade_accounting_recorded",
            {
                "sold_amount": 10.0,
                "received_amount": 101.0,
                "sold_asset": "S",
                "received_asset": "USDC",
                "gas_total_cost": 0.1,
                "exchange_fee_usd": 0.2,
                "pnl_after_costs": 0.7,
                "exchange_fees": "[]",
            },
            event_key="trade:attempt-1:accounting",
        )
    journal.append(
        "runtime_iteration_finished",
        {
            "iteration_id": "iteration-1",
            "status": "completed",
            "action": "trade_executed",
            "reason": None,
        },
        event_key="iteration:iteration-1:finished",
        iteration_id="iteration-1",
    )
    return path


def test_trade_report_is_machine_readable_without_parsing_logs(tmp_path, capsys):
    path = _database(tmp_path)

    main(["--path", str(path), "trades", "--json"])

    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 1
    assert rows[0]["attempt_id"] == "attempt-1"
    assert rows[0]["iteration_id"] == "iteration-1"
    assert rows[0]["iteration_action"] == "trade_executed"
    assert rows[0]["execution_status"] == "success"
    assert rows[0]["pnl_after_costs_usd"] == 0.7


def test_health_reports_ready_action_without_terminal_result(tmp_path, capsys):
    path = _database(tmp_path)
    journal = SqliteOperationalJournal(path, run_id="run-2", symbol="SUSDC")
    journal.append(
        "capital_action_intent",
        {"kind": "binance_order", "details": {}},
        event_key="action:order-1:intent",
        operation_id="order-1",
    )
    journal.append(
        "capital_action_ready",
        {"kind": "binance_order", "details": {}},
        event_key="action:order-1:ready",
        operation_id="order-1",
    )

    main(["--path", str(path), "health", "--json"])

    result = json.loads(capsys.readouterr().out)
    assert result["integrity"] == "ok"
    assert result["event_count"] == 7
    assert result["database_size_bytes"] > 0
    assert result["unresolved_actions"] == [
        {
            "operation_id": "order-1",
            "symbol": "SUSDC",
            "workflow": None,
            "intent_at": result["unresolved_actions"][0]["intent_at"],
            "was_ready": 1,
            "last_observed_status": None,
        }
    ]


def test_health_distinguishes_incomplete_intent_and_pending_file(tmp_path, capsys):
    path = _database(tmp_path)
    journal = SqliteOperationalJournal(path, run_id="run-2", symbol="SUSDC")
    journal.append(
        "capital_action_intent",
        {"kind": "evm_transaction", "details": {}},
        event_key="action:tx-1:intent",
        operation_id="tx-1",
    )
    action_path = tmp_path / "pending_action.json"
    action_path.write_text(json.dumps({"operation_id": "tx-1"}))

    main([
        "--path", str(path),
        "--action-state-path", str(action_path),
        "health", "--json",
    ])

    result = json.loads(capsys.readouterr().out)
    assert result["unresolved_actions"] == []
    assert result["incomplete_action_intents"][0]["operation_id"] == "tx-1"
    assert result["pending_action"]["action"] == {"operation_id": "tx-1"}


def test_ratio_history_is_machine_readable(tmp_path, capsys):
    path = _database(tmp_path)
    journal = SqliteOperationalJournal(path, run_id="run-2", symbol="SUSDC")
    journal.append(
        "vault_observation_recorded",
        {
            "deposit_ratio": 0.75,
            "threshold": 0.8,
            "vault_deposit_amount": 100,
            "vault_paired_amount": 10,
            "paired_price_in_deposit": 2,
            "capital_target": 50,
            "source": "pre_trade",
        },
        event_key="ratio-1",
    )

    main(["--path", str(path), "ratios", "--symbol", "susdc", "--json"])

    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 1
    assert rows[0]["deposit_ratio"] == 0.75
    assert rows[0]["source"] == "pre_trade"


def test_iteration_history_exposes_structured_outcome(tmp_path, capsys):
    path = _database(tmp_path)

    main(["--path", str(path), "iterations", "--symbol", "susdc", "--json"])

    rows = json.loads(capsys.readouterr().out)
    assert rows == [
        {
            "run_id": "run-1",
            "symbol": "SUSDC",
            "iteration_id": "iteration-1",
            "started_at": rows[0]["started_at"],
            "finished_at": rows[0]["finished_at"],
            "status": "completed",
            "action": "trade_executed",
            "reason": None,
            "duration_ms": rows[0]["duration_ms"],
        }
    ]
