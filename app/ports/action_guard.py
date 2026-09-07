"""Durable barrier shared by capital-moving adapters and the runtime."""

from contextlib import AbstractContextManager
from typing import Any, Protocol


class ActionBlockedError(RuntimeError):
    """An unresolved action or unreadable state requires operator reconciliation."""


class ActionBusyError(RuntimeError):
    """Another process currently owns the shared action boundary."""


class ActionGuardPort(Protocol):
    def hold(self) -> AbstractContextManager[None]: ...
    def ensure_clear(self) -> None: ...
    def begin(self, kind: str, operation_id: str, details: dict[str, Any]) -> None: ...
    def complete(self, operation_id: str) -> None: ...
    def confirm(self, operation_id: str) -> None: ...
    def release(self) -> None: ...
