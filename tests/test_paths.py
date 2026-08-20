"""Path-safety guards: traversal, injection, and naming abuse.

These are the S4 (attack-the-tool) regressions for filesystem input.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import pytest

from core.errors import LocalIOError
from core.paths import (
    ensure_readable_file,
    human_size,
    resolve_destination,
    safe_filename,
    unique_path,
)

HOSTILE_NAMES = [
    "../../../../etc/passwd",
    "..\\..\\windows\\system32\\config\\sam",
    "/etc/shadow",
    "C:\\Windows\\notes.txt",
    "....//....//escape.txt",
    "nul",
    "CON.txt",
    "trailing.  ",
    ".",
    "..",
    "",
    "with\x00null.txt",
    "bell\x07ring.txt",
    "semi;rm -rf /.txt",
    "$(whoami).txt",
    "`id`.txt",
    "a" * 500 + ".zip",
    "sub/dir/file.txt",
]


@pytest.mark.parametrize("hostile", HOSTILE_NAMES)
def test_safe_filename_never_escapes(hostile):
    cleaned = safe_filename(hostile)
    assert cleaned
    assert "/" not in cleaned
    assert "\\" not in cleaned
    assert "\x00" not in cleaned
    assert cleaned not in {".", ".."}
    assert len(cleaned.encode()) <= 200


@pytest.mark.parametrize("hostile", HOSTILE_NAMES)
def test_resolve_destination_stays_inside_base(tmp_path, hostile):
    target = resolve_destination(tmp_path, hostile)
    assert tmp_path.resolve() in target.parents


def test_safe_filename_keeps_reasonable_names():
    assert safe_filename("report 2026.pdf") == "report 2026.pdf"
    assert safe_filename("báo-cáo.tar.gz") == "báo-cáo.tar.gz"


def test_safe_filename_preserves_extension_when_truncating():
    cleaned = safe_filename("x" * 400 + ".tar.gz")
    assert cleaned.endswith(".gz")
    assert len(cleaned.encode()) <= 200


def test_safe_filename_prefixes_windows_devices():
    assert safe_filename("COM1").startswith("_")
    assert safe_filename("prn.txt").startswith("_")


def test_resolve_destination_rejects_directory(tmp_path):
    (tmp_path / "collide").mkdir()
    with pytest.raises(LocalIOError, match="is a directory"):
        resolve_destination(tmp_path, "collide")


def test_resolve_destination_creates_missing_directory(tmp_path):
    target = resolve_destination(tmp_path / "deep" / "nest", "a.txt")
    assert target.parent.is_dir()


def test_resolve_destination_reports_unusable_directory(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    with pytest.raises(LocalIOError, match="cannot use download directory"):
        resolve_destination(blocker / "sub", "a.txt")


def test_unique_path_avoids_clobbering(tmp_path):
    first = tmp_path / "a.txt"
    first.write_text("1")
    second = unique_path(first)
    assert second.name == "a (1).txt"
    second.write_text("2")
    assert unique_path(first).name == "a (2).txt"


def test_ensure_readable_file_accepts_regular_file(tmp_path):
    target = tmp_path / "ok.bin"
    target.write_bytes(b"data")
    assert ensure_readable_file(target) == target


def test_ensure_readable_file_rejects_missing(tmp_path):
    with pytest.raises(LocalIOError, match="no such file"):
        ensure_readable_file(tmp_path / "ghost")


def test_ensure_readable_file_rejects_directory(tmp_path):
    with pytest.raises(LocalIOError, match="not a regular file"):
        ensure_readable_file(tmp_path)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, "0 B"), (512, "512 B"), (1024, "1.0 KiB"), (1536, "1.5 KiB"),
     (1024**2, "1.0 MiB"), (1024**3, "1.0 GiB"), (1024**4, "1.0 TiB")],
)
def test_human_size(value, expected):
    assert human_size(value) == expected
