"""Typed error hierarchy and process exit codes.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    """Deterministic process exit codes (see docs/SPEC.md section 9)."""

    OK = 0
    USAGE = 2
    CONFIG = 3
    AUTH = 4
    API = 5
    NETWORK = 6
    NOT_FOUND = 7
    LOCAL_IO = 8
    INTERRUPTED = 130


class CypherError(Exception):
    """Base class for every error raised by Cypher_Mediafire."""

    exit_code: ExitCode = ExitCode.USAGE

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self) -> str:
        """Render the message for humans."""
        return self.message


class ConfigError(CypherError):
    """Missing, malformed, or insecure configuration."""

    exit_code = ExitCode.CONFIG


class AuthError(CypherError):
    """Credentials rejected by MediaFire, or no credentials available."""

    exit_code = ExitCode.AUTH


class ApiError(CypherError):
    """MediaFire returned ``result=Error`` for a well-formed call."""

    exit_code = ExitCode.API

    def __init__(
        self,
        message: str,
        *,
        code: int | None = None,
        action: str | None = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(message, hint=hint)
        self.code = code
        self.action = action

    def __str__(self) -> str:
        """Render the message for humans."""
        parts = [self.message]
        if self.code is not None:
            parts.append(f"(error {self.code})")
        if self.action:
            parts.append(f"[{self.action}]")
        return " ".join(parts)


class NetworkError(CypherError):
    """Transport failure that survived the retry policy."""

    exit_code = ExitCode.NETWORK


class NotFoundError(CypherError):
    """A requested remote or local object does not exist."""

    exit_code = ExitCode.NOT_FOUND


class LocalIOError(CypherError):
    """Local filesystem problem: unreadable source, unsafe destination."""

    exit_code = ExitCode.LOCAL_IO


class UploadError(ApiError):
    """The upload pipeline could not produce a quickkey."""


# MediaFire error codes that mean "your session token is no longer usable".
SESSION_ERROR_CODES: frozenset[int] = frozenset({105, 106, 107})

# MediaFire error codes that mean "the object does not exist".
NOT_FOUND_ERROR_CODES: frozenset[int] = frozenset({110, 111, 112})
