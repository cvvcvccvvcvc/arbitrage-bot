"""Append-only operational history used by runtime orchestration and adapters."""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any, Mapping, Protocol


class OperationalJournalError(RuntimeError):
    """The durable operational history could not be written or validated."""


class OperationalJournalConflictError(OperationalJournalError):
    """An idempotency key was reused for different event data."""


class OperationalJournalPort(Protocol):
    def bind(
        self,
        *,
        iteration_id: str | None = None,
        attempt_id: str | None = None,
        workflow: str | None = None,
    ) -> AbstractContextManager[None]: ...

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
    ) -> int: ...
