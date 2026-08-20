"""Safe filesystem naming and destination resolution.

Remote-controlled strings (MediaFire filenames) are untrusted input: they may
contain ``..``, absolute prefixes, separators, NUL bytes, or Windows-reserved
device names. Everything that turns a remote name into a local path goes
through this module.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path, PurePosixPath, PureWindowsPath

from core.errors import LocalIOError

MAX_NAME_BYTES = 200
"""Byte budget for a sanitised filename, leaving room for ``.part`` suffixes."""

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE_CHARS = re.compile(r'[<>:"/\\|?*]')
_WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
FALLBACK_NAME = "cypher_download"


def _truncate_utf8(name: str, limit: int) -> str:
    """Trim ``name`` so its UTF-8 encoding fits in ``limit`` bytes."""
    encoded = name.encode("utf-8")
    if len(encoded) <= limit:
        return name
    stem, dot, suffix = name.rpartition(".")
    suffix_bytes = len(suffix.encode("utf-8"))
    if dot and 0 < suffix_bytes <= 16:
        keep = limit - suffix_bytes - 1
        if keep > 0:
            trimmed = stem.encode("utf-8")[:keep].decode("utf-8", "ignore")
            return f"{trimmed}.{suffix}"
    return encoded[:limit].decode("utf-8", "ignore")


def safe_filename(raw: str, *, fallback: str = FALLBACK_NAME) -> str:
    """Reduce an untrusted remote filename to a single safe path component."""
    candidate = unicodedata.normalize("NFC", raw or "")
    candidate = _CONTROL_CHARS.sub("", candidate)
    # Strip any directory structure using both POSIX and Windows semantics.
    candidate = PurePosixPath(candidate.replace("\\", "/")).name
    candidate = PureWindowsPath(candidate).name
    candidate = _UNSAFE_CHARS.sub("_", candidate).strip(" .")
    if not candidate or candidate in {".", ".."}:
        return fallback
    if candidate.split(".")[0].upper() in _WINDOWS_RESERVED:
        candidate = f"_{candidate}"
    candidate = _truncate_utf8(candidate, MAX_NAME_BYTES).strip(" .")
    return candidate or fallback


def resolve_destination(directory: Path, filename: str) -> Path:
    """Join a sanitised ``filename`` onto ``directory`` and verify containment.

    Raises:
        LocalIOError: if the result would escape ``directory`` (traversal or
            symlink pointing outside), or the directory cannot be created.
    """
    try:
        base = directory.expanduser().resolve()
        base.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LocalIOError(
            f"cannot use download directory {directory}: {exc}",
            hint="check permissions or pass --dest",
        ) from exc

    target = (base / safe_filename(filename)).resolve()
    if target != base and base not in target.parents:
        raise LocalIOError(
            f"refusing to write outside {base}: {filename!r}",
            hint="the remote filename attempted a path traversal",
        )
    if target.is_dir():
        raise LocalIOError(f"destination {target} is a directory")
    return target


def unique_path(path: Path) -> Path:
    """Return ``path`` or the first free ``name (n).ext`` variant beside it."""
    if not path.exists():
        return path
    stem, suffix, parent = path.stem, path.suffix, path.parent
    for index in range(1, 1000):
        candidate = parent / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
    raise LocalIOError(f"cannot find a free filename next to {path}")


def ensure_readable_file(path: Path) -> Path:
    """Validate that ``path`` is an existing, readable, regular file."""
    resolved = path.expanduser()
    if not resolved.exists():
        raise LocalIOError(f"no such file: {path}")
    if not resolved.is_file():
        raise LocalIOError(f"not a regular file: {path}")
    try:
        with resolved.open("rb"):
            pass
    except OSError as exc:
        raise LocalIOError(f"cannot read {path}: {exc}") from exc
    return resolved


def human_size(num_bytes: float) -> str:
    """Format a byte count for humans (1024-based, one decimal)."""
    value = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(value) < 1024.0 or unit == "TiB":
            precision = 0 if unit == "B" else 1
            return f"{value:.{precision}f} {unit}"
        value /= 1024.0
    return f"{value:.1f} TiB"  # pragma: no cover - unreachable guard
