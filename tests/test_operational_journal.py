import datetime
import json
import multiprocessing
import sqlite3
from decimal import Decimal

import pytest

from adapters.persistence.operational_journal import SqliteOperationalJournal
from app.ports.operational_journal import (
    OperationalJournalConflictError,
    OperationalJournalError,
)


FIXED_NOW = datetime.datetime(2026, 9, 10, 8, 30, tzinfo=datetime.UTC)


def _journal(path, *, run_id="run-1", symbol="SUSDC"):
    return SqliteOperationalJournal(
        path,
        run_id=run_id,
        symbol=symbol,
        now_fn=lambda: FIXED_NOW,
    )


def _append_in_process(path, process_index, event_count):
    journal = SqliteOperationalJournal(
        path,
        run_id=f"run-{process_index}",
        symbol="SUSDC",
    )
    for event_index in range(event_count):
        journal.append(
            "runtime_iteration_started",
            {"process": process_index, "iteration": event_index},
            event_key=f"process-{process_index}-iteration-{event_index}",
            iteration_id=f"{process_index}-{event_index}",
        )


def test_sqlite_journal_preserves_context_exact_values_and_query_views(tmp_path):
    path = tmp_path / "operational.sqlite3"
    journal = _journal(path)

    with journal.bind(attempt_id="attempt-1", workflow="pre_trade"):
        event_id = journal.append(
            "vault_observation_recorded",
            {
                "deposit_ratio": Decimal("0.812345678901234567"),
                "threshold": None,
                "vault_deposit_amount": 1000.0,
                "vault_paired_amount": 250.0,
                "paired_price_in_deposit": 0.1,
                "capital_target": 1200.0,
                "block_number": 123,
                "source": "pre_trade",
            },
            event_key="ratio-1",
        )

    connection = sqlite3.connect(path)
    try:
        row = connection.execute(
            """
            SELECT event_id, occurred_at, run_id, symbol, iteration_id,
                   attempt_id, workflow, event_type, payload_json
            FROM journal_events
            """
        ).fetchone()
        observation = connection.execute(
            "SELECT deposit_ratio, block_number, source FROM deposit_ratio_observations"
        ).fetchone()
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        connection.close()

    assert row[:8] == (
        event_id,
        "2026-09-10T08:30:00.000Z",
        "run-1",
        "SUSDC",
        None,
        "attempt-1",
        "pre_trade",
        "vault_observation_recorded",
    )
    assert json.loads(row[8])["deposit_ratio"] == "0.812345678901234567"
    assert observation[0] == pytest.approx(0.8123456789012346)
    assert observation[1:] == (123, "pre_trade")
    assert journal_mode == "delete"


def test_event_key_is_idempotent_but_rejects_conflicting_data(tmp_path):
    journal = _journal(tmp_path / "operational.sqlite3")

    first = journal.append("runtime_run_started", {"version": 1}, event_key="same")
    second = journal.append(
        "runtime_run_started",
        {"version": 1},
        event_key="same",
        occurred_at="2026-09-11T08:30:00.000Z",
    )

    assert second == first
    with pytest.raises(OperationalJournalConflictError, match="same"):
        journal.append("runtime_run_started", {"version": 2}, event_key="same")


def test_timestamp_is_normalized_to_utc(tmp_path):
    journal = _journal(tmp_path / "operational.sqlite3")
    journal.append(
        "runtime_run_started",
        {},
        event_key="timestamp",
        occurred_at="2026-09-10T13:30:00+05:00",
    )

    connection = sqlite3.connect(journal.path)
    try:
        timestamp = connection.execute(
            "SELECT occurred_at FROM journal_events"
        ).fetchone()[0]
    finally:
        connection.close()
    assert timestamp == "2026-09-10T08:30:00.000Z"


def test_versioned_schema_rejects_missing_required_view(tmp_path):
    path = tmp_path / "operational.sqlite3"
    journal = _journal(path)
    connection = sqlite3.connect(path)
    try:
        connection.execute("DROP VIEW trade_report")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(OperationalJournalError, match="objects do not match"):
        _journal(path)


def test_environment_path_is_required_and_must_have_existing_parent(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("OPERATIONAL_JOURNAL_PATH", raising=False)
    with pytest.raises(ValueError, match="required"):
        SqliteOperationalJournal.from_env(run_id="run-1", symbol="SUSDC")

    monkeypatch.setenv(
        "OPERATIONAL_JOURNAL_PATH",
        str(tmp_path / "missing" / "operational.sqlite3"),
    )
    with pytest.raises(ValueError, match="existing persistent parent"):
        SqliteOperationalJournal.from_env(run_id="run-1", symbol="SUSDC")


def test_multiple_process_writers_serialize_short_transactions(tmp_path):
    path = tmp_path / "operational.sqlite3"
    _journal(path)
    context = multiprocessing.get_context("spawn")
    processes = [
        context.Process(target=_append_in_process, args=(path, index, 6))
        for index in range(4)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=15)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)
        assert process.exitcode == 0

    connection = sqlite3.connect(path)
    try:
        count = connection.execute("SELECT count(*) FROM journal_events").fetchone()[0]
        integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
    finally:
        connection.close()

    assert count == 24
    assert integrity == "ok"
