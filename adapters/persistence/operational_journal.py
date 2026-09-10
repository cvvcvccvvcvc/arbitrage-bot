"""SQLite-backed append-only operational journal.

The database lives on the same persistent local filesystem as the bot. Writes
use short, fully synchronous transactions. WAL is deliberately not enabled:
the production Python runtime currently bundles a SQLite release affected by
the multi-connection WAL-reset issue, and this workload does not need WAL's
extra writer/read concurrency.
"""

from __future__ import annotations

import contextvars
import dataclasses
import datetime
import json
import os
import sqlite3
from collections.abc import Mapping
from contextlib import contextmanager
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.ports.operational_journal import (
    OperationalJournalConflictError,
    OperationalJournalError,
)


SCHEMA_VERSION = 1


def _json_default(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return "0x" + bytes(value).hex()
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    hex_fn = getattr(value, "hex", None)
    if callable(hex_fn):
        encoded = hex_fn()
        return encoded if str(encoded).startswith("0x") else "0x" + str(encoded)
    raise TypeError(f"Unsupported journal value: {type(value).__name__}")


def canonical_json(value: Mapping[str, Any]) -> str:
    if not isinstance(value, Mapping):
        raise TypeError("Journal payload must be a mapping")
    return json.dumps(
        value,
        default=_json_default,
        allow_nan=False,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


class SqliteOperationalJournal:
    DEFAULT_BUSY_TIMEOUT_MS = 5_000

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        run_id: str,
        symbol: str,
        busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
        now_fn=None,
    ):
        self.path = Path(path)
        if not self.path.is_absolute() or not self.path.parent.is_dir():
            raise ValueError(
                "OPERATIONAL_JOURNAL_PATH must be absolute with an existing persistent parent directory"
            )
        if not isinstance(run_id, str) or not run_id:
            raise ValueError("Operational journal run_id is required")
        if not isinstance(symbol, str) or not symbol:
            raise ValueError("Operational journal symbol is required")
        if not isinstance(busy_timeout_ms, int) or busy_timeout_ms < 0:
            raise ValueError("Operational journal busy_timeout_ms must be a non-negative integer")

        self.run_id = run_id
        self.symbol = symbol
        self.busy_timeout_ms = busy_timeout_ms
        self.now_fn = now_fn or (lambda: datetime.datetime.now(datetime.UTC))
        self._context = contextvars.ContextVar(
            f"operational_journal_context_{id(self)}",
            default=(None, None, None),
        )
        self._initialize()

    @classmethod
    def from_env(cls, *, run_id: str, symbol: str):
        path = os.environ.get("OPERATIONAL_JOURNAL_PATH")
        if not path:
            raise ValueError(
                "OPERATIONAL_JOURNAL_PATH is required; configure a persistent SQLite file"
            )
        return cls(path, run_id=run_id, symbol=symbol)

    def _connect(self) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(
                self.path,
                timeout=self.busy_timeout_ms / 1000,
                isolation_level=None,
            )
            connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA synchronous=FULL")
            return connection
        except sqlite3.Error as error:
            raise OperationalJournalError(
                f"Cannot open operational journal: {self.path}"
            ) from error

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            journal_mode = connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            if str(journal_mode).lower() != "delete":
                raise OperationalJournalError(
                    f"Operational journal requires DELETE journal mode, got {journal_mode}"
                )
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version not in (0, SCHEMA_VERSION):
                raise OperationalJournalError(
                    f"Unsupported operational journal schema version {version}"
                )
            if version == 0:
                connection.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS journal_events (
                        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_key TEXT NOT NULL UNIQUE,
                        occurred_at TEXT NOT NULL,
                        run_id TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        iteration_id TEXT,
                        attempt_id TEXT,
                        operation_id TEXT,
                        workflow TEXT,
                        event_type TEXT NOT NULL,
                        payload_json TEXT NOT NULL CHECK (json_valid(payload_json))
                    );
                    CREATE INDEX IF NOT EXISTS journal_events_occurred_at_idx
                        ON journal_events(occurred_at);
                    CREATE INDEX IF NOT EXISTS journal_events_attempt_idx
                        ON journal_events(attempt_id, event_id);
                    CREATE INDEX IF NOT EXISTS journal_events_iteration_idx
                        ON journal_events(iteration_id, event_id);
                    CREATE INDEX IF NOT EXISTS journal_events_operation_idx
                        ON journal_events(operation_id, event_id);
                    CREATE INDEX IF NOT EXISTS journal_events_type_symbol_idx
                        ON journal_events(event_type, symbol, event_id);

                    CREATE VIEW IF NOT EXISTS deposit_ratio_observations AS
                    SELECT
                        event_id, occurred_at AS observed_at, run_id, symbol,
                        CAST(json_extract(payload_json, '$.deposit_ratio') AS REAL) AS deposit_ratio,
                        CAST(json_extract(payload_json, '$.threshold') AS REAL) AS threshold,
                        CAST(json_extract(payload_json, '$.vault_deposit_amount') AS REAL) AS vault_deposit_amount,
                        CAST(json_extract(payload_json, '$.vault_paired_amount') AS REAL) AS vault_paired_amount,
                        CAST(json_extract(payload_json, '$.paired_price_in_deposit') AS REAL) AS paired_price_in_deposit,
                        CAST(json_extract(payload_json, '$.capital_target') AS REAL) AS capital_target,
                        CAST(json_extract(payload_json, '$.vault_valuation_price') AS REAL) AS vault_valuation_price,
                        CAST(json_extract(payload_json, '$.block_number') AS INTEGER) AS block_number,
                        json_extract(payload_json, '$.source') AS source
                    FROM journal_events
                    WHERE event_type = 'vault_observation_recorded';

                    CREATE VIEW IF NOT EXISTS runtime_iterations AS
                    SELECT
                        started.run_id,
                        started.symbol,
                        started.iteration_id,
                        started.occurred_at AS started_at,
                        finished.occurred_at AS finished_at,
                        json_extract(finished.payload_json, '$.status') AS status,
                        json_extract(finished.payload_json, '$.action') AS action,
                        json_extract(finished.payload_json, '$.reason') AS reason,
                        CASE WHEN finished.occurred_at IS NULL THEN NULL ELSE
                            ROUND(
                                (julianday(finished.occurred_at)
                                - julianday(started.occurred_at)) * 86400000,
                                3
                            )
                        END AS duration_ms
                    FROM journal_events AS started
                    LEFT JOIN journal_events AS finished
                      ON finished.iteration_id = started.iteration_id
                     AND finished.event_type = 'runtime_iteration_finished'
                    WHERE started.event_type = 'runtime_iteration_started';

                    CREATE VIEW IF NOT EXISTS trade_report AS
                    SELECT
                        plan.run_id,
                        plan.symbol,
                        plan.iteration_id,
                        plan.attempt_id,
                        plan.occurred_at AS planned_at,
                        CAST(json_extract(plan.payload_json, '$.accepted') AS INTEGER) AS accepted,
                        json_extract(plan.payload_json, '$.skip_reason') AS plan_reason,
                        CAST(json_extract(plan.payload_json, '$.planning_elapsed_ms') AS REAL) AS planning_elapsed_ms,
                        CAST(json_extract(plan.payload_json, '$.market.signed_discrepancy_vs_spot') AS REAL) AS expected_discrepancy_pct,
                        CAST(json_extract(plan.payload_json, '$.simulation.trade_amount') AS REAL) AS planned_amount,
                        CAST(json_extract(plan.payload_json, '$.simulation.expected_pnl_after_costs_usd') AS REAL) AS expected_pnl_after_costs_usd,
                        json_extract(plan.payload_json, '$.simulation.sell_route.name') AS selected_route,
                        iteration.action AS iteration_action,
                        iteration.reason AS iteration_reason,
                        finish.occurred_at AS finished_at,
                        json_extract(finish.payload_json, '$.status') AS execution_status,
                        json_extract(finish.payload_json, '$.reason') AS execution_reason,
                        CAST(json_extract(accounting.payload_json, '$.sold_amount') AS REAL) AS sold_amount,
                        CAST(json_extract(accounting.payload_json, '$.received_amount') AS REAL) AS received_amount,
                        json_extract(accounting.payload_json, '$.sold_asset') AS sold_asset,
                        json_extract(accounting.payload_json, '$.received_asset') AS received_asset,
                        CAST(json_extract(accounting.payload_json, '$.gas_total_cost') AS REAL) AS gas_cost_usd,
                        CAST(json_extract(accounting.payload_json, '$.exchange_fee_usd') AS REAL) AS exchange_fee_usd,
                        CAST(json_extract(accounting.payload_json, '$.pnl_after_costs') AS REAL) AS pnl_after_costs_usd,
                        json_extract(accounting.payload_json, '$.exchange_fees') AS exchange_fees_json
                    FROM journal_events AS plan
                    LEFT JOIN runtime_iterations AS iteration
                      ON iteration.iteration_id = plan.iteration_id
                    LEFT JOIN journal_events AS finish
                      ON finish.attempt_id = plan.attempt_id
                     AND finish.event_type = 'trade_execution_finished'
                    LEFT JOIN journal_events AS accounting
                      ON accounting.attempt_id = plan.attempt_id
                     AND accounting.event_type = 'trade_accounting_recorded'
                    WHERE plan.event_type = 'trade_plan_recorded';

                    PRAGMA user_version=1;
                    COMMIT;
                    """
                )
            columns = tuple(
                row[1] for row in connection.execute("PRAGMA table_info(journal_events)")
            )
            expected_columns = (
                "event_id", "event_key", "occurred_at", "run_id", "symbol",
                "iteration_id", "attempt_id", "operation_id", "workflow",
                "event_type", "payload_json",
            )
            if columns != expected_columns:
                raise OperationalJournalError(
                    "Operational journal schema does not match version 1"
                )
            required_objects = {
                "journal_events": "table",
                "journal_events_occurred_at_idx": "index",
                "journal_events_attempt_idx": "index",
                "journal_events_iteration_idx": "index",
                "journal_events_operation_idx": "index",
                "journal_events_type_symbol_idx": "index",
                "deposit_ratio_observations": "view",
                "runtime_iterations": "view",
                "trade_report": "view",
            }
            actual_objects = dict(
                connection.execute(
                    "SELECT name, type FROM sqlite_schema WHERE name IN (%s)"
                    % ",".join("?" for _ in required_objects),
                    tuple(required_objects),
                )
            )
            if actual_objects != required_objects:
                raise OperationalJournalError(
                    "Operational journal objects do not match schema version 1"
                )
            integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
            if integrity != "ok":
                raise OperationalJournalError(
                    f"Operational journal integrity check failed: {integrity}"
                )
        except OperationalJournalError:
            raise
        except sqlite3.Error as error:
            raise OperationalJournalError(
                f"Cannot initialize operational journal: {self.path}"
            ) from error
        finally:
            connection.close()

    @staticmethod
    def _timestamp(value: datetime.datetime) -> str:
        if value.tzinfo is None:
            raise ValueError("Operational journal timestamps must include a timezone")
        return value.astimezone(datetime.UTC).isoformat(timespec="milliseconds").replace(
            "+00:00", "Z"
        )

    @contextmanager
    def bind(
        self,
        *,
        iteration_id: str | None = None,
        attempt_id: str | None = None,
        workflow: str | None = None,
    ):
        current_iteration, current_attempt, current_workflow = self._context.get()
        token = self._context.set(
            (
                iteration_id if iteration_id is not None else current_iteration,
                attempt_id if attempt_id is not None else current_attempt,
                workflow if workflow is not None else current_workflow,
            )
        )
        try:
            yield
        finally:
            self._context.reset(token)

    def append(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        event_key: str | None = None,
        occurred_at: str | None = None,
        iteration_id: str | None = None,
        attempt_id: str | None = None,
        operation_id: str | None = None,
        workflow: str | None = None,
    ) -> int:
        if not isinstance(event_type, str) or not event_type:
            raise ValueError("Operational journal event_type is required")
        event_key = event_key or uuid4().hex
        if not isinstance(event_key, str) or not event_key:
            raise ValueError("Operational journal event_key is required")

        current_iteration, current_attempt, current_workflow = self._context.get()
        timestamp = occurred_at or self._timestamp(self.now_fn())
        try:
            parsed_timestamp = datetime.datetime.fromisoformat(
                timestamp.replace("Z", "+00:00")
            )
        except (AttributeError, ValueError) as error:
            raise ValueError("Operational journal occurred_at must be ISO-8601") from error
        if parsed_timestamp.tzinfo is None:
            raise ValueError("Operational journal occurred_at must include a timezone")
        timestamp = self._timestamp(parsed_timestamp)

        fields = (
            event_key,
            timestamp,
            self.run_id,
            self.symbol,
            iteration_id if iteration_id is not None else current_iteration,
            attempt_id if attempt_id is not None else current_attempt,
            operation_id,
            workflow if workflow is not None else current_workflow,
            event_type,
            canonical_json(payload),
        )

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = connection.execute(
                    """
                    INSERT INTO journal_events (
                        event_key, occurred_at, run_id, symbol, iteration_id,
                        attempt_id, operation_id, workflow, event_type, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    fields,
                )
            except sqlite3.IntegrityError as error:
                existing = connection.execute(
                    """
                    SELECT event_id, symbol, operation_id, event_type, payload_json
                    FROM journal_events WHERE event_key = ?
                    """,
                    (event_key,),
                ).fetchone()
                semantic_fields = (fields[3], fields[6], fields[8], fields[9])
                if existing is None or existing[1:] != semantic_fields:
                    raise OperationalJournalConflictError(
                        f"Operational journal key conflict: {event_key}"
                    ) from error
                connection.commit()
                return int(existing[0])
            connection.commit()
            return int(cursor.lastrowid)
        except OperationalJournalConflictError:
            connection.rollback()
            raise
        except (sqlite3.Error, TypeError, ValueError) as error:
            connection.rollback()
            raise OperationalJournalError(
                f"Cannot append {event_type} to operational journal: {self.path}"
            ) from error
        finally:
            connection.close()
