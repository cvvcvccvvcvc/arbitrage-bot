"""Bounded, chain-validated HTTP JSON-RPC transport with sticky failover."""

from __future__ import annotations

import math
import os
import threading
import time
from collections.abc import Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from urllib.parse import urlsplit

from loguru import logger
from web3 import HTTPProvider
from web3.exceptions import ProviderConnectionError
from web3.providers import BaseProvider
from web3.types import RPCEndpoint, RPCResponse


DEFAULT_CONNECT_TIMEOUT_SEC = 2.0
DEFAULT_READ_TIMEOUT_SEC = 3.0
DEFAULT_HEDGE_DELAY_SEC = 0.1
DEFAULT_SLOW_REQUEST_SEC = 2.0
IMMUTABLE_CACHE_METHODS = {
    RPCEndpoint("eth_chainId"),
    RPCEndpoint("web3_clientVersion"),
}


def _positive_float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be a positive finite number, got {raw!r}") from error
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number, got {raw!r}")
    return value


def _endpoint_label(provider) -> str:
    hostname = urlsplit(str(getattr(provider, "endpoint_uri", ""))).hostname
    return hostname or "unknown"


class FailoverHTTPProvider(BaseProvider):
    """Use a bounded active provider and hedge its tail latency on backups.

    Every endpoint is checked against the configured chain before its first use.
    A slow or failed request may rebroadcast the same signed raw transaction
    through the next endpoint, but cannot change its hash, nonce, or durable identity.
    JSON-RPC error responses are returned unchanged and are not failed over.
    """

    def __init__(
        self,
        providers: Sequence[HTTPProvider],
        *,
        expected_chain_id: int,
        hedge_delay_sec: float = DEFAULT_HEDGE_DELAY_SEC,
        slow_request_sec: float = DEFAULT_SLOW_REQUEST_SEC,
    ) -> None:
        if not providers:
            raise ValueError("At least one RPC HTTP provider is required")
        if expected_chain_id <= 0:
            raise ValueError(f"expected_chain_id must be positive, got {expected_chain_id}")
        super().__init__()
        self.providers = tuple(providers)
        self.expected_chain_id = int(expected_chain_id)
        self.hedge_delay_sec = float(hedge_delay_sec)
        self.slow_request_sec = float(slow_request_sec)
        self._active_index = 0
        self._validated = [False] * len(self.providers)
        self._state_lock = threading.Lock()
        self._executor = ThreadPoolExecutor(
            max_workers=max(4, len(self.providers) * 2),
            thread_name_prefix="rpc-hedge",
        )

    @property
    def endpoint_uri(self) -> str:
        """Expose the active URI for compatibility without leaking it to logs."""
        with self._state_lock:
            provider = self.providers[self._active_index]
        return str(provider.endpoint_uri)

    def _order(self) -> list[int]:
        with self._state_lock:
            start = self._active_index
        return [(start + offset) % len(self.providers) for offset in range(len(self.providers))]

    def _validate_chain(self, index: int) -> None:
        with self._state_lock:
            if self._validated[index]:
                return
        response = self.providers[index].make_request(RPCEndpoint("eth_chainId"), [])
        if "error" in response or response.get("result") is None:
            raise ProviderConnectionError("RPC endpoint did not return a chain ID")
        actual_chain_id = int(response["result"], 16)
        if actual_chain_id != self.expected_chain_id:
            raise ProviderConnectionError(
                f"RPC chain ID mismatch: expected {self.expected_chain_id}, got {actual_chain_id}"
            )
        with self._state_lock:
            self._validated[index] = True

    def _attempt(self, index: int, method: RPCEndpoint, params):
        started = time.monotonic()
        try:
            self._validate_chain(index)
            response = self.providers[index].make_request(method, params)
        except Exception as error:
            return index, None, error, time.monotonic() - started
        return index, response, None, time.monotonic() - started

    def _accept(self, index: int, method: RPCEndpoint, elapsed: float) -> None:
        label = _endpoint_label(self.providers[index])
        if elapsed >= self.slow_request_sec:
            logger.warning(
                f"[RPC] slow request method={method} provider={label} elapsed={elapsed:.3f}s"
            )
        with self._state_lock:
            previous = self._active_index
            self._active_index = index
        if index != previous:
            logger.warning(
                f"[RPC] switched provider from={_endpoint_label(self.providers[previous])} "
                f"to={label}"
            )

    def _log_failure(
        self,
        index: int,
        method: RPCEndpoint,
        error: Exception,
        elapsed: float,
    ) -> None:
        logger.warning(
            f"[RPC] request failed method={method} "
            f"provider={_endpoint_label(self.providers[index])} "
            f"elapsed={elapsed:.3f}s error={type(error).__name__}"
        )

    def make_request(self, method: RPCEndpoint, params) -> RPCResponse:
        order = self._order()
        if len(order) == 1:
            index, response, error, elapsed = self._attempt(order[0], method, params)
            if error is not None:
                self._log_failure(index, method, error, elapsed)
                raise error
            self._accept(index, method, elapsed)
            return response

        next_position = 1
        pending: set[Future] = {
            self._executor.submit(self._attempt, order[0], method, params)
        }
        last_error: Exception | None = None

        while pending:
            done, _ = wait(
                pending,
                timeout=self.hedge_delay_sec if next_position < len(order) else None,
                return_when=FIRST_COMPLETED,
            )
            if not done:
                pending.add(
                    self._executor.submit(
                        self._attempt,
                        order[next_position],
                        method,
                        params,
                    )
                )
                next_position += 1
                continue

            for future in done:
                pending.remove(future)
                index, response, error, elapsed = future.result()
                if error is not None:
                    last_error = error
                    self._log_failure(index, method, error, elapsed)
                    if next_position < len(order):
                        pending.add(
                            self._executor.submit(
                                self._attempt,
                                order[next_position],
                                method,
                                params,
                            )
                        )
                        next_position += 1
                    continue

                for leftover in pending:
                    leftover.cancel()
                self._accept(index, method, elapsed)
                return response

        assert last_error is not None
        raise last_error

    def is_connected(self, show_traceback: bool = False) -> bool:
        try:
            response = self.make_request(RPCEndpoint("web3_clientVersion"), [])
        except Exception as error:
            if show_traceback:
                raise ProviderConnectionError(
                    f"No configured RPC endpoint is reachable: {type(error).__name__}"
                ) from error
            return False
        connected = response.get("jsonrpc") == "2.0" and "error" not in response
        if not connected and show_traceback:
            raise ProviderConnectionError("RPC endpoint returned an invalid connectivity response")
        return connected


def build_rpc_http_provider(*, network: str, expected_chain_id: int) -> FailoverHTTPProvider:
    primary_name = f"{network}_RPC"
    primary = os.getenv(primary_name)
    if not primary:
        raise ValueError(f"{primary_name} is required")
    fallbacks = [
        endpoint.strip()
        for endpoint in os.getenv(f"{network}_RPC_FALLBACKS", "").split(",")
        if endpoint.strip()
    ]
    endpoints = list(dict.fromkeys([primary, *fallbacks]))
    connect_timeout = _positive_float_env(
        "RPC_HTTP_CONNECT_TIMEOUT_SEC", DEFAULT_CONNECT_TIMEOUT_SEC
    )
    read_timeout = _positive_float_env("RPC_HTTP_READ_TIMEOUT_SEC", DEFAULT_READ_TIMEOUT_SEC)
    hedge_delay = _positive_float_env("RPC_HEDGE_DELAY_SEC", DEFAULT_HEDGE_DELAY_SEC)
    slow_request = _positive_float_env("RPC_SLOW_REQUEST_SEC", DEFAULT_SLOW_REQUEST_SEC)
    providers = [
        HTTPProvider(
            endpoint,
            request_kwargs={"timeout": (connect_timeout, read_timeout)},
            exception_retry_configuration=None,
            cache_allowed_requests=True,
            cacheable_requests=IMMUTABLE_CACHE_METHODS,
        )
        for endpoint in endpoints
    ]
    return FailoverHTTPProvider(
        providers,
        expected_chain_id=expected_chain_id,
        hedge_delay_sec=hedge_delay,
        slow_request_sec=slow_request,
    )
