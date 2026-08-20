"""Logging must never leak a credential.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import logging

import pytest

from core.logging_setup import MASK, RedactionFilter, get_logger, scrub, setup_logging

LEAKY_LINES = [
    "password=hunter2",
    "password: hunter2",
    "api_key=topsecretkey",
    "secret_key = 9316931",
    "GET /api/1.5/user/get_info.php?session_token=" + "a" * 144,
    "https://host/api?password=hunter2&x=1",
    "session_token: " + "b" * 144,
]

SECRETS = ["hunter2", "topsecretkey", "a" * 144, "b" * 144]


@pytest.mark.parametrize("line", LEAKY_LINES)
def test_scrub_removes_secrets(line):
    cleaned = scrub(line)
    assert MASK in cleaned
    for secret in SECRETS:
        assert secret not in cleaned


def test_scrub_keeps_harmless_text():
    assert scrub("uploaded report.pdf in 3.2s") == "uploaded report.pdf in 3.2s"


def test_log_file_is_scrubbed(tmp_path):
    log_file = tmp_path / "run.log"
    logger = setup_logging(level="INFO", log_file=log_file)
    logger.info("calling ?session_token=%s&signature=deadbeef", "c" * 144)
    logger.info("password=hunter2")
    for handler in logger.handlers:
        handler.flush()
    content = log_file.read_text(encoding="utf-8")
    assert "hunter2" not in content
    assert "c" * 144 not in content
    assert MASK in content


def test_setup_logging_is_idempotent(tmp_path):
    log_file = tmp_path / "run.log"
    first = setup_logging(level="INFO", log_file=log_file)
    count = len(first.handlers)
    second = setup_logging(level="INFO", log_file=log_file)
    assert first is second
    assert len(second.handlers) == count


def test_setup_logging_falls_back_when_file_unwritable(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    logger = setup_logging(level="INFO", log_file=blocker / "sub" / "run.log")
    assert logger.handlers


def test_redaction_filter_scrubs_dict_args():
    record = logging.LogRecord(
        name="t", level=logging.INFO, pathname=__file__, lineno=1,
        msg="%(key)s", args=({"key": "password=hunter2"},), exc_info=None,
    )
    RedactionFilter().filter(record)
    assert "hunter2" not in record.getMessage()


def test_get_logger_is_shared():
    assert get_logger() is get_logger()
