#!/usr/bin/env python3
"""Read concise health, trade, and attempt history from the runtime journal."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from pathlib import Path


def _path(value: str | None) -> Path:
    raw = value or os.getenv("OPERATIONAL_JOURNAL_PATH")
    if not raw:
        raise ValueError("--path or OPERATIONAL_JOURNAL_PATH is required")
    path = Path(raw).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"Operational journal does not exist: {path}")
    return path


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def _rows(connection, sql, parameters=()):
    return [dict(row) for row in connection.execute(sql, parameters).fetchall()]


def _print_json(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _pending_action(path: Path | None):
    if path is None or not path.exists():
        return None
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        return {"state": "unreadable", "path": str(path), "error": str(error)}
    return {"state": "pending", "path": str(path), "action": value}


def _health(
    connection,
    *,
    database_path: Path,
    action_state_path: Path | None,
    json_output: bool,
) -> None:
    integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
    schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
    latest = _rows(
        connection,
        """
        SELECT event_type, max(occurred_at) AS latest_at
        FROM journal_events
        WHERE event_type IN (
            'runtime_run_started', 'runtime_iteration_finished',
            'vault_observation_recorded', 'trade_execution_finished'
        )
        GROUP BY event_type ORDER BY event_type
        """,
    )
    unresolved_actions = _rows(
        connection,
        """
        SELECT
            intent.operation_id,
            intent.symbol,
            intent.workflow,
            intent.occurred_at AS intent_at,
            EXISTS(
                SELECT 1 FROM journal_events AS ready
                WHERE ready.operation_id = intent.operation_id
                  AND ready.event_type = 'capital_action_ready'
            ) AS was_ready,
            (
                SELECT json_extract(observed.payload_json, '$.status')
                FROM journal_events AS observed
                WHERE observed.operation_id = intent.operation_id
                  AND observed.event_type = 'capital_action_observed'
                ORDER BY observed.event_id DESC LIMIT 1
            ) AS last_observed_status
        FROM journal_events AS intent
        WHERE intent.event_type = 'capital_action_intent'
          AND EXISTS (
              SELECT 1 FROM journal_events AS ready
              WHERE ready.operation_id = intent.operation_id
                AND ready.event_type = 'capital_action_ready'
          )
          AND NOT EXISTS (
              SELECT 1 FROM journal_events AS terminal
              WHERE terminal.operation_id = intent.operation_id
                AND terminal.event_type IN (
                    'capital_action_completed', 'capital_action_resolved'
                )
          )
        ORDER BY intent.event_id DESC
        LIMIT 100
        """,
    )
    incomplete_action_intents = _rows(
        connection,
        """
        SELECT intent.operation_id, intent.symbol, intent.workflow,
               intent.occurred_at AS intent_at
        FROM journal_events AS intent
        WHERE intent.event_type = 'capital_action_intent'
          AND NOT EXISTS (
              SELECT 1 FROM journal_events AS ready
              WHERE ready.operation_id = intent.operation_id
                AND ready.event_type = 'capital_action_ready'
          )
          AND NOT EXISTS (
              SELECT 1 FROM journal_events AS terminal
              WHERE terminal.operation_id = intent.operation_id
                AND terminal.event_type IN (
                    'capital_action_completed', 'capital_action_resolved'
                )
          )
        ORDER BY intent.event_id DESC
        LIMIT 100
        """,
    )
    incomplete_iterations = _rows(
        connection,
        """
        SELECT started.run_id, started.symbol, started.occurred_at AS started_at,
               json_extract(started.payload_json, '$.iteration_id') AS iteration_id
        FROM journal_events AS started
        WHERE started.event_type = 'runtime_iteration_started'
          AND NOT EXISTS (
              SELECT 1 FROM journal_events AS finished
              WHERE finished.event_key = replace(
                  started.event_key, ':started', ':finished'
              )
          )
        ORDER BY started.event_id DESC
        LIMIT 100
        """,
    )
    result = {
        "integrity": integrity,
        "schema_version": schema_version,
        "database_size_bytes": database_path.stat().st_size,
        "event_count": connection.execute(
            "SELECT count(*) FROM journal_events"
        ).fetchone()[0],
        "latest": latest,
        "pending_action": _pending_action(action_state_path),
        "unresolved_actions": unresolved_actions,
        "incomplete_action_intents": incomplete_action_intents,
        "incomplete_iterations": incomplete_iterations,
    }
    if json_output:
        _print_json(result)
        return
    print(
        f"integrity={integrity} schema_version={schema_version} "
        f"events={result['event_count']} bytes={result['database_size_bytes']}"
    )
    for item in latest:
        print(f"{item['event_type']}: {item['latest_at']}")
    print(
        f"unresolved_actions={len(unresolved_actions)} "
        f"incomplete_action_intents={len(incomplete_action_intents)} "
        f"incomplete_iterations={len(incomplete_iterations)}"
    )
    if result["pending_action"] is not None:
        print(f"pending_action={json.dumps(result['pending_action'], ensure_ascii=False)}")
    for item in unresolved_actions[:20]:
        print(
            f"  {item['operation_id']} {item['symbol']} {item['workflow'] or '-'} "
            f"ready={bool(item['was_ready'])} observed={item['last_observed_status'] or '-'}"
        )


def _trades(
    connection,
    *,
    since: str | None,
    symbol: str | None,
    limit: int,
    json_output: bool,
) -> None:
    clauses = []
    parameters = []
    if since:
        clauses.append("planned_at >= ?")
        parameters.append(since)
    if symbol:
        clauses.append("symbol = ?")
        parameters.append(symbol.upper())
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    parameters.append(limit)
    rows = _rows(
        connection,
        f"SELECT * FROM trade_report{where} ORDER BY planned_at DESC LIMIT ?",
        parameters,
    )
    if json_output:
        _print_json(rows)
        return
    print(f"trade_attempts={len(rows)}")
    print("planned_at                 symbol   accepted  execution  amount       expected$  actual$")
    for row in rows:
        accepted = "yes" if row["accepted"] else "no"
        amount = "-" if row["planned_amount"] is None else f"{row['planned_amount']:.6f}"
        expected = (
            "-" if row["expected_pnl_after_costs_usd"] is None
            else f"{row['expected_pnl_after_costs_usd']:+.6f}"
        )
        actual = (
            "-" if row["pnl_after_costs_usd"] is None
            else f"{row['pnl_after_costs_usd']:+.6f}"
        )
        state = (
            row["execution_status"]
            or row["iteration_action"]
            or row["plan_reason"]
            or "planned"
        )
        print(
            f"{row['planned_at']:26} {row['symbol']:8} {accepted:8} "
            f"{state:10.10} {amount:12} {expected:10} {actual:10}"
        )


def _attempt(connection, *, attempt_id: str, json_output: bool) -> None:
    rows = _rows(
        connection,
        """
        SELECT event_id, occurred_at, iteration_id, event_type, operation_id,
               workflow, payload_json
        FROM journal_events
        WHERE attempt_id = ? ORDER BY event_id LIMIT 500
        """,
        (attempt_id,),
    )
    for row in rows:
        row["payload"] = json.loads(row.pop("payload_json"))
    if not rows:
        raise ValueError(f"Trade attempt not found: {attempt_id}")
    if json_output:
        _print_json(rows)
        return
    for row in rows:
        operation = f" operation={row['operation_id']}" if row["operation_id"] else ""
        print(f"{row['occurred_at']} {row['event_type']}{operation}")


def _ratios(
    connection,
    *,
    since: str | None,
    symbol: str | None,
    limit: int,
    json_output: bool,
) -> None:
    clauses = []
    parameters = []
    if since:
        clauses.append("observed_at >= ?")
        parameters.append(since)
    if symbol:
        clauses.append("symbol = ?")
        parameters.append(symbol.upper())
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    parameters.append(limit)
    rows = _rows(
        connection,
        f"SELECT * FROM deposit_ratio_observations{where} "
        "ORDER BY observed_at DESC LIMIT ?",
        parameters,
    )
    if json_output:
        _print_json(rows)
        return
    print(f"ratio_observations={len(rows)}")
    print("observed_at                symbol   ratio       threshold   block")
    for row in rows:
        threshold = "-" if row["threshold"] is None else f"{row['threshold']:.6f}"
        block = "-" if row["block_number"] is None else str(row["block_number"])
        print(
            f"{row['observed_at']:26} {row['symbol']:8} "
            f"{row['deposit_ratio']:.6f} {threshold:11} {block}"
        )


def _iterations(
    connection,
    *,
    since: str | None,
    symbol: str | None,
    limit: int,
    json_output: bool,
) -> None:
    clauses = []
    parameters = []
    if since:
        clauses.append("started_at >= ?")
        parameters.append(since)
    if symbol:
        clauses.append("symbol = ?")
        parameters.append(symbol.upper())
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    parameters.append(limit)
    rows = _rows(
        connection,
        f"SELECT * FROM runtime_iterations{where} "
        "ORDER BY started_at DESC LIMIT ?",
        parameters,
    )
    if json_output:
        _print_json(rows)
        return
    print(f"iterations={len(rows)}")
    print("started_at                 symbol   status     action                 reason")
    for row in rows:
        print(
            f"{row['started_at']:26} {row['symbol']:8} "
            f"{(row['status'] or 'running'):10.10} "
            f"{(row['action'] or '-'):22.22} {row['reason'] or '-'}"
        )


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", help="SQLite path; defaults to OPERATIONAL_JOURNAL_PATH")
    parser.add_argument(
        "--action-state-path",
        help="Pending-action path; defaults to ACTION_STATE_PATH for health",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    health = commands.add_parser("health")
    health.add_argument("--json", action="store_true")
    trades = commands.add_parser("trades")
    trades.add_argument("--since", help="Inclusive ISO-8601 timestamp")
    trades.add_argument("--symbol")
    trades.add_argument("--limit", type=int, default=50)
    trades.add_argument("--json", action="store_true")
    ratios = commands.add_parser("ratios")
    ratios.add_argument("--since", help="Inclusive ISO-8601 timestamp")
    ratios.add_argument("--symbol")
    ratios.add_argument("--limit", type=int, default=50)
    ratios.add_argument("--json", action="store_true")
    iterations = commands.add_parser("iterations")
    iterations.add_argument("--since", help="Inclusive ISO-8601 timestamp")
    iterations.add_argument("--symbol")
    iterations.add_argument("--limit", type=int, default=50)
    iterations.add_argument("--json", action="store_true")
    attempt = commands.add_parser("attempt")
    attempt.add_argument("attempt_id")
    attempt.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if getattr(args, "limit", 1) < 1 or getattr(args, "limit", 1) > 1000:
        parser.error("--limit must be in [1, 1000]")

    path = _path(args.path)
    connection = _connect(path)
    try:
        if args.command == "health":
            action_state_raw = args.action_state_path or os.getenv("ACTION_STATE_PATH")
            action_state_path = (
                Path(action_state_raw).expanduser().resolve()
                if action_state_raw
                else None
            )
            _health(
                connection,
                database_path=path,
                action_state_path=action_state_path,
                json_output=args.json,
            )
        elif args.command == "trades":
            _trades(
                connection,
                since=args.since,
                symbol=args.symbol,
                limit=args.limit,
                json_output=args.json,
            )
        elif args.command == "ratios":
            _ratios(
                connection,
                since=args.since,
                symbol=args.symbol,
                limit=args.limit,
                json_output=args.json,
            )
        elif args.command == "iterations":
            _iterations(
                connection,
                since=args.since,
                symbol=args.symbol,
                limit=args.limit,
                json_output=args.json,
            )
        else:
            _attempt(
                connection,
                attempt_id=args.attempt_id,
                json_output=args.json,
            )
    finally:
        connection.close()


if __name__ == "__main__":
    main()
