"""Hashing, chunking, and MediaFire bitmap decoding.

MediaFire Core API v1.5 identifies file content with SHA-256 digests
(``x-filehash``) and per-unit digests (``x-unit-hash``).

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

READ_BUFFER = 1024 * 1024
"""Streaming read size; keeps memory flat for multi-gigabyte files."""


def sha256_bytes(payload: bytes) -> str:
    """Return the lowercase hex SHA-256 digest of ``payload``."""
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path, *, buffer_size: int = READ_BUFFER) -> str:
    """Stream ``path`` and return its lowercase hex SHA-256 digest."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(buffer_size), b""):
            digest.update(block)
    return digest.hexdigest()


def read_unit(handle: BinaryIO, unit_id: int, unit_size: int) -> bytes:
    """Read exactly one upload unit from an open binary handle."""
    if unit_size <= 0:
        raise ValueError("unit_size must be positive")
    if unit_id < 0:
        raise ValueError("unit_id must be non-negative")
    handle.seek(unit_id * unit_size)
    return handle.read(unit_size)


def iter_units(path: Path, unit_size: int) -> Iterator[tuple[int, bytes]]:
    """Yield ``(unit_id, payload)`` pairs for a resumable upload."""
    if unit_size <= 0:
        raise ValueError("unit_size must be positive")
    with path.open("rb") as handle:
        unit_id = 0
        while True:
            payload = handle.read(unit_size)
            if not payload:
                return
            yield unit_id, payload
            unit_id += 1


def unit_count(size: int, unit_size: int) -> int:
    """Number of units a file of ``size`` bytes is split into."""
    if unit_size <= 0:
        raise ValueError("unit_size must be positive")
    if size <= 0:
        return 1
    return (size + unit_size - 1) // unit_size


def decode_bitmap(words: list[int], number_of_units: int) -> list[bool]:
    """Decode a MediaFire resumable-upload bitmap into per-unit flags.

    Each word carries 16 units, least-significant bit first, so word ``i``
    bit ``b`` describes unit ``i * 16 + b``. Units beyond ``number_of_units``
    are discarded; missing words are reported as not uploaded.
    """
    if number_of_units < 0:
        raise ValueError("number_of_units must be non-negative")
    flags: list[bool] = []
    for word in words:
        value = int(word)
        for bit in range(16):
            flags.append(bool(value >> bit & 1))
    if len(flags) < number_of_units:
        flags.extend([False] * (number_of_units - len(flags)))
    return flags[:number_of_units]


def missing_units(words: list[int], number_of_units: int) -> list[int]:
    """Return the ids of units that still need uploading."""
    return [
        unit_id
        for unit_id, uploaded in enumerate(decode_bitmap(words, number_of_units))
        if not uploaded
    ]
