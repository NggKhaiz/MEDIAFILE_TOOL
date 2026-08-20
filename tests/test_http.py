"""HTTP transport: timeouts, retries, backoff, and failure modes.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import httpx
import pytest

from adapters.http import USER_AGENT, HttpClient, RetryPolicy, _retry_after_seconds
from core.errors import NetworkError


def make_client(handler, *, retries=2, sleeps=None):
    transport = httpx.MockTransport(handler)
    inner = httpx.Client(transport=transport, headers={"User-Agent": USER_AGENT})
    policy = RetryPolicy(max_retries=retries, backoff_factor=0.0)
    recorder = sleeps if sleeps is not None else []
    return HttpClient(inner, policy=policy, sleep=recorder.append), recorder


def test_successful_request_is_not_retried():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"ok": True})

    client, sleeps = make_client(handler)
    response = client.get("https://example.test/x")
    assert response.status_code == 200
    assert len(calls) == 1
    assert sleeps == []


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504, 408])
def test_retryable_statuses_are_retried_then_returned(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={})

    client, sleeps = make_client(handler, retries=2)
    response = client.get("https://example.test/x")
    assert response.status_code == status
    assert len(calls) == 3  # initial + 2 retries
    assert len(sleeps) == 2


def test_retry_recovers_and_returns_success():
    attempts = {"n": 0}

    def handler(request):
        attempts["n"] += 1
        if attempts["n"] < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"ok": True})

    client, _ = make_client(handler, retries=3)
    assert client.get("https://example.test/x").status_code == 200
    assert attempts["n"] == 3


@pytest.mark.parametrize("status", [400, 401, 403, 404, 200, 206])
def test_non_retryable_statuses_return_immediately(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status)

    client, _ = make_client(handler)
    assert client.get("https://example.test/x").status_code == status
    assert len(calls) == 1


def test_transport_error_exhausts_retries_then_raises():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ConnectError("refused", request=request)

    client, sleeps = make_client(handler, retries=2)
    with pytest.raises(NetworkError, match="3 attempt"):
        client.get("https://example.test/x")
    assert len(calls) == 3
    assert len(sleeps) == 2


def test_timeout_is_retried_then_raises():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    client, _ = make_client(handler, retries=1)
    with pytest.raises(NetworkError, match="timeout"):
        client.get("https://example.test/x")


def test_retry_after_header_is_honoured():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200)

    client, sleeps = make_client(handler, retries=2)
    assert client.get("https://example.test/x").status_code == 200
    assert sleeps == [7.0]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("5", 5.0), ("  3 ", 3.0), ("-1", None), ("soon", None), ("", None),
     ("9999", 30.0)],
)
def test_retry_after_parsing(raw, expected):
    response = httpx.Response(429, headers={"Retry-After": raw} if raw else {})
    assert _retry_after_seconds(response) == expected


def test_backoff_is_bounded_and_jittered():
    policy = RetryPolicy(max_retries=10, backoff_factor=1.0)
    assert policy.delay(1, jitter=1.0) == 1.0
    assert policy.delay(1, jitter=0.0) == 0.5
    assert policy.delay(50, jitter=1.0) <= policy.max_backoff
    assert policy.delay(3, jitter=1.0) == 4.0


def test_stream_yields_body_and_retries_connection():
    attempts = {"n": 0}

    def handler(request):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(503)
        return httpx.Response(200, content=b"payload")

    client, _ = make_client(handler, retries=2)
    with client.stream("GET", "https://example.test/f") as response:
        assert response.read() == b"payload"
    assert attempts["n"] == 2


def test_stream_raises_after_exhaustion():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    client, _ = make_client(handler, retries=1)
    with pytest.raises(NetworkError, match="streaming GET failed"):
        with client.stream("GET", "https://example.test/f"):
            pass  # pragma: no cover


def test_client_is_a_context_manager():
    def handler(request):
        return httpx.Response(200)

    client, _ = make_client(handler)
    with client as bound:
        assert bound.get("https://example.test/x").status_code == 200


def test_build_sets_branded_user_agent():
    client = HttpClient.build(
        timeout=1.0,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
    )
    with client:
        response = client.get("https://example.test/x")
    assert USER_AGENT.startswith("Cypher_Mediafire/")
    assert response.request.headers["user-agent"] == USER_AGENT
