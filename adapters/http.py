"""HTTP transport with a timeout, bounded retries, and jittered backoff.

Every outbound call in this project goes through :class:`HttpClient`; there is
no bare ``httpx``/``requests`` call anywhere else in the codebase.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import httpx

from core.branding import PROJECT, PUBLISHER
from core.errors import NetworkError
from core.logging_setup import get_logger

USER_AGENT = f"{PROJECT}/1.0 (+{PUBLISHER}; Cypher Office)"
RETRY_STATUS: frozenset[int] = frozenset({408, 425, 429, 500, 502, 503, 504})
MAX_BACKOFF = 30.0


@dataclass(slots=True, frozen=True)
class RetryPolicy:
    """Bounded exponential backoff with full jitter."""

    max_retries: int = 4
    backoff_factor: float = 0.75
    max_backoff: float = MAX_BACKOFF
    retry_statuses: frozenset[int] = RETRY_STATUS

    def delay(self, attempt: int, *, jitter: float | None = None) -> float:
        """Seconds to wait before retry number ``attempt`` (1-based)."""
        raw = min(self.backoff_factor * (2 ** (attempt - 1)), self.max_backoff)
        factor = random.random() if jitter is None else jitter  # noqa: S311
        return round(raw * (0.5 + 0.5 * factor), 4)

    def should_retry_status(self, status_code: int) -> bool:
        """True when this HTTP status is worth another attempt."""
        return status_code in self.retry_statuses


def _retry_after_seconds(response: httpx.Response) -> float | None:
    """Honour an integer ``Retry-After`` header when the server sends one."""
    raw = response.headers.get("retry-after")
    if not raw:
        return None
    try:
        value = float(raw.strip())
    except ValueError:
        return None
    if value < 0:
        return None
    return min(value, MAX_BACKOFF)


class HttpClient:
    """Thin, injectable wrapper around ``httpx.Client``."""

    def __init__(
        self,
        client: httpx.Client,
        *,
        policy: RetryPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._policy = policy or RetryPolicy()
        self._sleep = sleep
        self._log = get_logger()

    # ------------------------------------------------------------- factories
    @classmethod
    def build(
        cls,
        *,
        timeout: float = 30.0,
        policy: RetryPolicy | None = None,
        verify: bool = True,
        transport: httpx.BaseTransport | None = None,
    ) -> HttpClient:
        """Create a client with sane connection limits and headers."""
        client = httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(timeout, 15.0)),
            follow_redirects=True,
            verify=verify,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            transport=transport,
        )
        return cls(client, policy=policy)

    # --------------------------------------------------------------- helpers
    @property
    def policy(self) -> RetryPolicy:
        """The retry policy in force for this client."""
        return self._policy

    def close(self) -> None:
        """Release the underlying connection pool."""
        self._client.close()

    def __enter__(self) -> HttpClient:
        """Enter a context that closes the pool on exit."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the pool when leaving the context."""
        self.close()

    def _wait(self, seconds: float, reason: str, attempt: int) -> None:
        self._log.warning(
            "retry %d in %.2fs: %s", attempt, seconds, reason,
        )
        self._sleep(seconds)

    # --------------------------------------------------------------- requests
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        content: bytes | None = None,
        data: Mapping[str, str] | None = None,
        files: Any = None,
    ) -> httpx.Response:
        """Perform a request, retrying transient failures.

        Raises:
            NetworkError: when every attempt failed.
        """
        last_error: str = "unknown transport failure"
        for attempt in range(1, self._policy.max_retries + 2):
            try:
                response = self._client.request(
                    method,
                    url,
                    headers=dict(headers or {}),
                    content=content,
                    data=dict(data) if data else None,
                    files=files,
                )

            except httpx.TimeoutException as exc:
                last_error = f"timeout: {exc}"
            except httpx.TransportError as exc:
                last_error = f"transport error: {exc}"
            except httpx.HTTPError as exc:  # pragma: no cover - defensive
                last_error = f"http error: {exc}"
            else:
                if not self._policy.should_retry_status(response.status_code):
                    return response
                last_error = f"HTTP {response.status_code}"
                if attempt <= self._policy.max_retries:
                    hinted = _retry_after_seconds(response)
                    delay = hinted if hinted is not None else self._policy.delay(attempt)
                    response.close()
                    self._wait(delay, last_error, attempt)
                    continue
                return response

            if attempt > self._policy.max_retries:
                break
            self._wait(self._policy.delay(attempt), last_error, attempt)

        raise NetworkError(
            f"{method} request failed after "
            f"{self._policy.max_retries + 1} attempt(s): {last_error}",
            hint="check connectivity, then retry",
        )

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        """Perform a retrying GET."""
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        """Perform a retrying POST."""
        return self.request("POST", url, **kwargs)

    @contextmanager
    def stream(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> Iterator[httpx.Response]:
        """Stream a response body, retrying only the connection phase."""
        last_error = "unknown transport failure"
        for attempt in range(1, self._policy.max_retries + 2):
            manager = self._client.stream(method, url, headers=dict(headers or {}))
            try:
                response = manager.__enter__()
            except httpx.TimeoutException as exc:
                last_error = f"timeout: {exc}"
            except httpx.TransportError as exc:
                last_error = f"transport error: {exc}"
            else:
                if self._policy.should_retry_status(response.status_code) and (
                    attempt <= self._policy.max_retries
                ):
                    last_error = f"HTTP {response.status_code}"
                    manager.__exit__(None, None, None)
                    self._wait(self._policy.delay(attempt), last_error, attempt)
                    continue
                try:
                    yield response
                finally:
                    manager.__exit__(None, None, None)
                return

            if attempt > self._policy.max_retries:
                break
            self._wait(self._policy.delay(attempt), last_error, attempt)

        raise NetworkError(
            f"streaming {method} failed after "
            f"{self._policy.max_retries + 1} attempt(s): {last_error}",
            hint="check connectivity, then retry",
        )
