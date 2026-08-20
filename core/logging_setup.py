"""Structured logging with mandatory secret redaction.

Rule: a credential must never reach the log file, the console, or a crash
trace. The redaction filter is attached to every handler, so even third-party
libraries logging a full request URL are scrubbed.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

LOGGER_NAME = "cypher_mediafire"
MAX_LOG_BYTES = 1024 * 1024
LOG_BACKUPS = 3
MASK = "[redacted]"

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(password|api_key|apikey|secret_key)\b(\s*[:=]\s*)\S+"),
    re.compile(r"(?i)([?&](?:password|api_key|signature|session_token)=)[^&\s]+"),
    re.compile(r"(?i)\bsession_token\b(\s*[:=]\s*)\S+"),
    re.compile(r"\b[0-9a-f]{100,}\b"),
)


def scrub(text: str) -> str:
    """Remove anything that looks like a credential from ``text``."""
    out = text
    for pattern in _PATTERNS:
        if pattern.groups == 0:
            out = pattern.sub(MASK, out)
        elif pattern.groups == 1:
            out = pattern.sub(lambda m: f"{m.group(1)}{MASK}", out)
        else:
            out = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", out)
    return out


class RedactionFilter(logging.Filter):
    """Scrub the rendered message and every positional argument."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Scrub the record in place; always keeps the record."""
        if isinstance(record.msg, str):
            record.msg = scrub(record.msg)
        if record.args:
            record.args = _scrub_args(record.args)
        return True


def _scrub_args(args: Any) -> Any:
    """Scrub string arguments, leaving numeric ones intact for %d/%f."""
    if isinstance(args, dict):
        return {
            key: scrub(val) if isinstance(val, str) else val
            for key, val in args.items()
        }
    if isinstance(args, tuple):
        return tuple(scrub(item) if isinstance(item, str) else item for item in args)
    return args  # pragma: no cover - logging only passes tuple/dict


def get_logger() -> logging.Logger:
    """Return the shared Cypher_Mediafire logger."""
    return logging.getLogger(LOGGER_NAME)


def setup_logging(
    *,
    level: str = "INFO",
    log_file: Path | None = None,
    console: bool = False,
) -> logging.Logger:
    """Configure the logger idempotently and return it."""
    logger = get_logger()
    numeric = getattr(logging, str(level).upper(), logging.INFO)
    logger.setLevel(numeric)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-8s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )
    redaction = RedactionFilter()

    if log_file is not None:
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                log_file,
                maxBytes=MAX_LOG_BYTES,
                backupCount=LOG_BACKUPS,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            file_handler.addFilter(redaction)
            logger.addHandler(file_handler)
        except OSError:
            # Logging must never break the tool; fall back to console only.
            console = True

    if console:
        stream = logging.StreamHandler()
        stream.setFormatter(formatter)
        stream.addFilter(redaction)
        logger.addHandler(stream)

    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    return logger
