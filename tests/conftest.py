"""Shared pytest fixtures for Cypher_Mediafire.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.http import HttpClient, RetryPolicy  # noqa: E402
from adapters.mediafire import MediaFireClient  # noqa: E402

APP_ID = "9999"
API_KEY = "abcdefghijklmnopqrst"
EMAIL = "operator@example.test"
PASSWORD = "correct horse battery staple"
TOKEN = "t" * 144


def envelope(action: str, **fields: Any) -> dict[str, Any]:
    """Build a MediaFire-shaped success envelope."""
    body: dict[str, Any] = {
        "action": action,
        "result": "Success",
        "new_key": "yes",
        "current_api_version": "1.5",
    }
    body.update(fields)
    return {"response": body}


def error_envelope(action: str, code: int, message: str) -> dict[str, Any]:
    """Build a MediaFire-shaped error envelope."""
    return {
        "response": {
            "action": action,
            "result": "Error",
            "error": code,
            "message": message,
            "new_key": "yes",
        },
    }


def token_response() -> dict[str, Any]:
    """Canonical ``user/get_session_token`` reply (token v2)."""
    return {
        "response": {
            "action": "user/get_session_token",
            "session_token": TOKEN,
            "secret_key": "9316931",
            "time": "1359061000.8125",
            "result": "Success",
            "current_api_version": "1.5",
        },
    }


class RecordingApi:
    """Scripted MediaFire endpoint: records calls, replays canned answers."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.routes: dict[str, Any] = {}
        self.default_status = 200

    def route(self, action: str, payload: Any) -> None:
        """Register a payload (or callable) for ``action``."""
        self.routes[action] = payload

    def action_of(self, request: httpx.Request) -> str:
        path = request.url.path
        trimmed = path.split("/api/1.5/", 1)[-1]
        return trimmed.removesuffix(".php")

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        action = self.action_of(request)
        payload = self.routes.get(action)
        if payload is None:
            return httpx.Response(
                404, json=error_envelope(action, 100, "unrouted action"),
            )
        if callable(payload):
            payload = payload(request)
        if isinstance(payload, httpx.Response):
            return payload
        return httpx.Response(self.default_status, json=payload)

    def calls_to(self, action: str) -> list[httpx.Request]:
        return [req for req in self.requests if self.action_of(req) == action]

    def last_body(self, action: str) -> bytes:
        return self.calls_to(action)[-1].content


@pytest.fixture
def api() -> RecordingApi:
    """A scripted MediaFire API with the session token pre-routed."""
    stub = RecordingApi()
    stub.route("user/get_session_token", token_response())
    return stub


@pytest.fixture
def http_factory() -> Callable[[RecordingApi], HttpClient]:
    """Build an :class:`HttpClient` bound to a scripted API."""

    def build(stub: RecordingApi, *, retries: int = 0) -> HttpClient:
        transport = httpx.MockTransport(stub.handler)
        return HttpClient.build(
            timeout=5.0,
            policy=RetryPolicy(max_retries=retries, backoff_factor=0.0),
            transport=transport,
        )

    return build


@pytest.fixture
def client(api: RecordingApi, http_factory: Callable[..., HttpClient]) -> MediaFireClient:
    """An authenticated-capable API client wired to the scripted endpoint."""
    return MediaFireClient(
        http_factory(api),
        email=EMAIL,
        password=PASSWORD,
        application_id=APP_ID,
        api_key=API_KEY,
    )


@pytest.fixture
def json_of() -> Callable[[httpx.Request], dict[str, Any]]:
    """Decode a recorded request body as JSON."""

    def decode(request: httpx.Request) -> dict[str, Any]:
        return json.loads(request.content.decode())

    return decode
