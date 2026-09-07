import time

import pytest
from requests.exceptions import ReadTimeout
from web3.types import RPCEndpoint

from adapters.chain.evm.http_provider import (
    FailoverHTTPProvider,
    build_rpc_http_provider,
)


class _Provider:
    def __init__(self, endpoint, *, chain_id=146, failures=0, delay=0):
        self.endpoint_uri = endpoint
        self.chain_id = chain_id
        self.failures = failures
        self.delay = delay
        self.calls = []

    def make_request(self, method, params):
        self.calls.append((method, params))
        if method == "eth_chainId":
            return {"jsonrpc": "2.0", "id": 1, "result": hex(self.chain_id)}
        if self.delay:
            time.sleep(self.delay)
        if self.failures:
            self.failures -= 1
            raise ReadTimeout("bounded timeout")
        return {"jsonrpc": "2.0", "id": 1, "result": "ok"}


def test_transport_failure_switches_once_and_sticks_to_healthy_provider():
    primary = _Provider("https://primary.invalid/key", failures=1)
    fallback = _Provider("https://fallback.invalid")
    provider = FailoverHTTPProvider([primary, fallback], expected_chain_id=146)

    assert provider.make_request(RPCEndpoint("eth_call"), ["first"])["result"] == "ok"
    assert provider.make_request(RPCEndpoint("eth_call"), ["second"])["result"] == "ok"

    assert primary.calls == [("eth_chainId", []), ("eth_call", ["first"])]
    assert fallback.calls == [
        ("eth_chainId", []),
        ("eth_call", ["first"]),
        ("eth_call", ["second"]),
    ]


def test_raw_transaction_failover_preserves_exact_signed_payload():
    primary = _Provider("https://primary.invalid", failures=1)
    fallback = _Provider("https://fallback.invalid")
    provider = FailoverHTTPProvider([primary, fallback], expected_chain_id=146)
    params = ["0xdeadbeef"]

    provider.make_request(RPCEndpoint("eth_sendRawTransaction"), params)

    assert primary.calls[-1] == ("eth_sendRawTransaction", params)
    assert fallback.calls[-1] == ("eth_sendRawTransaction", params)


def test_slow_primary_is_hedged_before_its_timeout():
    primary = _Provider("https://primary.invalid", delay=0.15)
    fallback = _Provider("https://fallback.invalid")
    provider = FailoverHTTPProvider(
        [primary, fallback],
        expected_chain_id=146,
        hedge_delay_sec=0.01,
    )

    started = time.monotonic()
    response = provider.make_request(RPCEndpoint("eth_blockNumber"), [])
    elapsed = time.monotonic() - started

    assert response["result"] == "ok"
    assert elapsed < 0.1
    assert primary.calls[-1] == ("eth_blockNumber", [])
    assert fallback.calls[-1] == ("eth_blockNumber", [])
    assert provider.endpoint_uri == "https://fallback.invalid"


def test_wrong_chain_endpoint_is_never_used_for_request():
    wrong = _Provider("https://wrong.invalid", chain_id=1)
    right = _Provider("https://right.invalid", chain_id=146)
    provider = FailoverHTTPProvider([wrong, right], expected_chain_id=146)

    assert provider.make_request(RPCEndpoint("eth_call"), ["payload"])["result"] == "ok"

    assert wrong.calls == [("eth_chainId", [])]
    assert right.calls[-1] == ("eth_call", ["payload"])


def test_builder_bounds_requests_disables_internal_retries_and_deduplicates(monkeypatch):
    monkeypatch.setenv("SONIC_RPC", "https://primary.invalid/key")
    monkeypatch.setenv(
        "SONIC_RPC_FALLBACKS",
        "https://backup.invalid, https://primary.invalid/key",
    )
    monkeypatch.setenv("RPC_HTTP_CONNECT_TIMEOUT_SEC", "1.5")
    monkeypatch.setenv("RPC_HTTP_READ_TIMEOUT_SEC", "2.5")
    monkeypatch.setenv("RPC_HEDGE_DELAY_SEC", "0.25")

    provider = build_rpc_http_provider(network="SONIC", expected_chain_id=146)

    assert len(provider.providers) == 2
    assert provider.hedge_delay_sec == 0.25
    for child in provider.providers:
        assert child._request_kwargs["timeout"] == (1.5, 2.5)
        assert child.exception_retry_configuration is None
        assert child.cache_allowed_requests is True
        assert child.cacheable_requests == {
            RPCEndpoint("eth_chainId"),
            RPCEndpoint("web3_clientVersion"),
        }


@pytest.mark.parametrize("value", ["0", "-1", "nan", "bad"])
def test_builder_rejects_invalid_timeout(monkeypatch, value):
    monkeypatch.setenv("SONIC_RPC", "https://primary.invalid")
    monkeypatch.setenv("RPC_HTTP_READ_TIMEOUT_SEC", value)

    with pytest.raises(ValueError, match="RPC_HTTP_READ_TIMEOUT_SEC"):
        build_rpc_http_provider(network="SONIC", expected_chain_id=146)


def test_builder_rejects_invalid_hedge_delay(monkeypatch):
    monkeypatch.setenv("SONIC_RPC", "https://primary.invalid")
    monkeypatch.setenv("RPC_HEDGE_DELAY_SEC", "0")

    with pytest.raises(ValueError, match="RPC_HEDGE_DELAY_SEC"):
        build_rpc_http_provider(network="SONIC", expected_chain_id=146)
