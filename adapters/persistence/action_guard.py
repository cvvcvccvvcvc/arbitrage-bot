"""One pending action, persisted before submission; POSIX locks cover live IO.

All bots sharing capital must use the same file on a persistent local volume.
The lock distinguishes a live action from a crash/uncertain result. No outcome
is inferred from balances, age, process IDs, or disappearance of a remote order.
"""

import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from app.ports.action_guard import ActionBlockedError, ActionBusyError


class FileActionGuard:
    def __init__(self, path, *, journal=None):
        self.path = Path(path)
        if not self.path.is_absolute() or not self.path.parent.is_dir():
            raise ValueError("ACTION_STATE_PATH must be absolute with an existing persistent parent directory")
        self._lease = None
        self._lease_depth = 0
        self.journal = journal

    @classmethod
    def from_env(cls, *, journal=None):
        path = os.environ.get("ACTION_STATE_PATH")
        if not path:
            raise ValueError("ACTION_STATE_PATH is required; configure a shared persistent action-state file")
        return cls(path, journal=journal)

    def _record_action_event(self, event_type, operation_id, payload, event_key):
        if self.journal is not None:
            self.journal.append(
                event_type,
                payload,
                event_key=event_key,
                operation_id=operation_id,
            )

    def _acquire(self):
        if self._lease is not None:
            self._lease_depth += 1
            return
        try:
            lease = open(str(self.path) + ".lock", "a+")
            try:
                fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                lease.close()
                raise ActionBusyError("Another capital action is in flight") from error
            except BaseException:
                lease.close()
                raise
            self._lease = lease
            self._lease_depth = 1
        except OSError as error:
            raise ActionBlockedError(f"Cannot lock action state: {self.path}") from error

    def release(self):
        if self._lease is not None:
            self._lease_depth -= 1
            if self._lease_depth == 0:
                self._lease.close()  # Closing releases flock, including after errors.
                self._lease = None

    @contextmanager
    def hold(self):
        """Own the shared boundary across a complete runtime step."""
        self._acquire()
        try:
            yield
        finally:
            self.release()

    def pending(self):
        try:
            with self.path.open() as stream:
                record = json.load(stream)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            raise ActionBlockedError(f"Unreadable action state: {self.path}") from error
        if (
            not isinstance(record, dict)
            or record.get("version") != 1
            or not all(isinstance(record.get(key), str) and record[key] for key in ("kind", "operation_id", "created_at"))
            or not isinstance(record.get("details"), dict)
        ):
            raise ActionBlockedError(f"Invalid action state: {self.path}")
        return record

    def _require_clear(self):
        record = self.pending()
        if record is not None:
            raise ActionBlockedError(
                f"Unresolved {record['kind']} {record['operation_id']}; "
                f"reconcile before resuming capital actions. State: {self.path}"
            )

    def ensure_clear(self):
        self._acquire()
        try:
            self._require_clear()
        finally:
            self.release()

    def _sync_directory(self):
        fd = os.open(self.path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _write(self, path, record):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(record, stream, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            self._sync_directory()
        except (OSError, ValueError, TypeError) as error:
            raise ActionBlockedError(f"Cannot persist action state: {path}") from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def begin(self, kind, operation_id, details):
        if not all(isinstance(value, str) and value for value in (kind, operation_id)) or not isinstance(details, dict):
            raise ValueError("Action kind, identity and details are required")
        self._acquire()
        try:
            self._require_clear()
            self._record_action_event(
                "capital_action_intent",
                operation_id,
                {"kind": kind, "details": details},
                f"action:{operation_id}:intent",
            )
            self._write(self.path, {
                "version": 1, "kind": kind, "operation_id": operation_id,
                "created_at": datetime.now(timezone.utc).isoformat(), "details": details,
            })
            self._record_action_event(
                "capital_action_ready",
                operation_id,
                {"kind": kind, "details": details},
                f"action:{operation_id}:ready",
            )
        except BaseException:
            self.release()
            raise

    def _require_pending_identity(self, operation_id):
        record = self.pending()
        if record is None or record["operation_id"] != operation_id:
            raise ActionBlockedError("Action identity changed; refusing to update state")
        return record

    def observe(self, operation_id, status, details=None):
        if self._lease is None or self._lease_depth < 1:
            raise ActionBlockedError("Cannot observe an action without its live lock")
        if not isinstance(status, str) or not status:
            raise ValueError("Action observation status is required")
        record = self._require_pending_identity(operation_id)
        self._record_action_event(
            "capital_action_observed",
            operation_id,
            {
                "kind": record["kind"],
                "status": status,
                "details": details or {},
            },
            f"action:{operation_id}:observed:{status}",
        )

    def _remove(self, operation_id):
        record = self.pending()
        if record is None or record["operation_id"] != operation_id:
            raise ActionBlockedError("Action identity changed; refusing to clear state")
        try:
            self.path.unlink()
            self._sync_directory()
        except OSError as error:
            raise ActionBlockedError(f"Cannot clear confirmed action: {self.path}") from error

    def complete(self, operation_id, *, status="confirmed", details=None):
        if self._lease is None or self._lease_depth < 1:
            raise ActionBlockedError("Cannot complete an action without its live lock")
        record = self._require_pending_identity(operation_id)
        self._record_action_event(
            "capital_action_completed",
            operation_id,
            {
                "kind": record["kind"],
                "status": status,
                "details": details or {},
            },
            f"action:{operation_id}:completed",
        )
        self._remove(operation_id)

    def confirm(self, operation_id, *, status="confirmed", details=None):
        """Clear an externally confirmed action after its original call returned."""
        self._acquire()
        try:
            self.complete(operation_id, status=status, details=details)
        finally:
            self.release()

    def resolve(self, operation_id, note):
        """Operator-only, after stopping all users of this file and reconciling."""
        if not note.strip():
            raise ValueError("A reconciliation note is required")
        self._acquire()
        try:
            record = self.pending()
            if record is None or record["operation_id"] != operation_id:
                raise ActionBlockedError("Action identity changed; refusing to resolve")
            self._write(Path(str(self.path) + ".resolved.json"), {
                "action": record, "note": note,
                "resolved_at": datetime.now(timezone.utc).isoformat(),
            })
            self._record_action_event(
                "capital_action_resolved",
                operation_id,
                {"kind": record["kind"], "status": "operator_resolved", "note": note},
                f"action:{operation_id}:resolved",
            )
            self._remove(operation_id)
        finally:
            self.release()
