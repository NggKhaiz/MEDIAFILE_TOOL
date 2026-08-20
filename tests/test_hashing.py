"""Hashing, chunking, and bitmap decoding.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import hashlib

import pytest

from core.hashing import (
    decode_bitmap,
    iter_units,
    missing_units,
    read_unit,
    sha256_bytes,
    sha256_file,
    unit_count,
)


def test_sha256_file_matches_hashlib(tmp_path):
    payload = b"raven signal" * 5000
    target = tmp_path / "blob.bin"
    target.write_bytes(payload)
    assert sha256_file(target) == hashlib.sha256(payload).hexdigest()
    assert sha256_bytes(payload) == hashlib.sha256(payload).hexdigest()


def test_sha256_file_handles_empty_file(tmp_path):
    target = tmp_path / "empty.bin"
    target.write_bytes(b"")
    assert sha256_file(target) == hashlib.sha256(b"").hexdigest()


def test_sha256_file_streams_in_small_buffers(tmp_path):
    payload = bytes(range(256)) * 40
    target = tmp_path / "b.bin"
    target.write_bytes(payload)
    assert sha256_file(target, buffer_size=7) == hashlib.sha256(payload).hexdigest()


def test_decode_bitmap_matches_official_worked_example():
    """Official guide: words [1258, 495], 28 units.

    495 == 0b0000000111101111, so unit 24 is uploaded too — matching the
    'uploaded' list in the guide (its 'not uploaded' list is internally
    inconsistent and also names unit 28, which cannot exist in 28 units).
    """
    flags = decode_bitmap([1258, 495], 28)
    uploaded = {index for index, done in enumerate(flags) if done}
    assert uploaded == {1, 3, 5, 6, 7, 10, 16, 17, 18, 19, 21, 22, 23, 24}
    assert len(flags) == 28



def test_decode_bitmap_matches_official_second_example():
    """Official guide: words [17, 32] → units 0 and 4 and 21 uploaded."""
    flags = decode_bitmap([17, 32], 24)
    assert flags[0] is True
    assert flags[3] is False
    assert flags[4] is True
    assert flags[21] is True
    assert flags[22] is False


def test_decode_bitmap_pads_missing_words():
    assert decode_bitmap([], 5) == [False] * 5
    assert decode_bitmap([1], 20)[16:] == [False] * 4


def test_decode_bitmap_rejects_negative_units():
    with pytest.raises(ValueError, match="non-negative"):
        decode_bitmap([1], -1)


def test_missing_units_lists_pending_ids():
    assert missing_units([1], 4) == [1, 2, 3]
    assert missing_units([0xFFFF], 16) == []


def test_unit_count_rounds_up():
    assert unit_count(0, 100) == 1
    assert unit_count(1, 100) == 1
    assert unit_count(100, 100) == 1
    assert unit_count(101, 100) == 2


def test_unit_count_rejects_bad_unit_size():
    with pytest.raises(ValueError, match="positive"):
        unit_count(10, 0)


def test_iter_units_covers_whole_file(tmp_path):
    payload = b"0123456789"
    target = tmp_path / "u.bin"
    target.write_bytes(payload)
    units = list(iter_units(target, 4))
    assert [uid for uid, _ in units] == [0, 1, 2]
    assert b"".join(chunk for _, chunk in units) == payload


def test_read_unit_seeks_correctly(tmp_path):
    target = tmp_path / "u.bin"
    target.write_bytes(b"AAAABBBBCC")
    with target.open("rb") as handle:
        assert read_unit(handle, 0, 4) == b"AAAA"
        assert read_unit(handle, 2, 4) == b"CC"
        assert read_unit(handle, 9, 4) == b""


def test_read_unit_rejects_invalid_arguments(tmp_path):
    target = tmp_path / "u.bin"
    target.write_bytes(b"x")
    with target.open("rb") as handle:
        with pytest.raises(ValueError, match="unit_size"):
            read_unit(handle, 0, 0)
        with pytest.raises(ValueError, match="unit_id"):
            read_unit(handle, -1, 4)
