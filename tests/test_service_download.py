"""Download pipeline: resume, verification, hostile filenames, walking.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import hashlib

import httpx
import pytest

from adapters.mediafire import MediaFireClient
from core.errors import LocalIOError, NotFoundError
from core.service import MediaFireService, parse_quickkey
from tests.conftest import API_KEY, APP_ID, EMAIL, PASSWORD, envelope

PAYLOAD = b"raven-signal-payload-" * 64
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()
QUICKKEY = "abcdefghijklm"
DOWNLOAD_URL = "https://download.example.test/abcdefghijklm/report.bin"


def build(api, http_factory):
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    return MediaFireService(client, poll_interval=0.0, sleep=lambda _s: None)


def route_file(api, *, filename="report.bin", size=None, file_hash=DIGEST):
    size = len(PAYLOAD) if size is None else size
    api.route(
        "file/get_info",
        envelope(
            "file/get_info",
            file_info={
                "quickkey": QUICKKEY,
                "filename": filename,
                "size": str(size),
                "hash": file_hash,
            },
        ),
    )
    api.route(
        "file/get_links",
        envelope(
            "file/get_links",
            links=[{"quickkey": QUICKKEY, "direct_download": DOWNLOAD_URL}],
        ),
    )


class ContentServer:
    """Serves PAYLOAD with Range support, optionally truncating."""

    def __init__(self, payload=PAYLOAD, *, honour_range=True, truncate_at=None):
        self.payload = payload
        self.honour_range = honour_range
        self.truncate_at = truncate_at
        self.ranges: list[str | None] = []

    def __call__(self, request):
        header = request.headers.get("range")
        self.ranges.append(header)
        body = self.payload
        status = 200
        if header and self.honour_range:
            start = int(header.split("=")[1].split("-")[0])
            if start >= len(self.payload):
                return httpx.Response(416)
            body = self.payload[start:]
            status = 206
        if self.truncate_at is not None:
            body = body[: self.truncate_at]
        return httpx.Response(status, content=body)


@pytest.fixture
def content(api):
    """Route the CDN URL through the same mock transport."""
    server = ContentServer()

    original = api.handler

    def handler(request):
        if request.url.host == "download.example.test":
            api.requests.append(request)
            return server(request)
        return original(request)

    api.handler = handler  # type: ignore[method-assign]
    return server


# ------------------------------------------------------------------ quickkeys
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("abcdefghijklm", "abcdefghijklm"),
        ("ABCDEFGHIJKLM", "abcdefghijklm"),
        ("https://www.mediafire.com/file/abcdefghijklm/report.bin/file", "abcdefghijklm"),
        ("https://www.mediafire.com/download/abcdefghijklm", "abcdefghijklm"),
        ("http://mediafire.com/view/abcdefghijklm/x.pdf", "abcdefghijklm"),
        ("https://www.mediafire.com/?abcdefghijklm", "abcdefghijklm"),
        ("  abcdefghijklm  ", "abcdefghijklm"),
    ],
)
def test_parse_quickkey_accepts_valid_forms(raw, expected):
    assert parse_quickkey(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "not a key", "https://evil.test/file/abcdefghijklm",
     "../../etc/passwd", "abc", "a" * 40, "javascript:alert(1)"],
)
def test_parse_quickkey_rejects_junk(raw):
    with pytest.raises(NotFoundError):
        parse_quickkey(raw)


# ------------------------------------------------------------------ downloads
def test_download_writes_file_and_verifies_hash(api, http_factory, content, tmp_path):
    route_file(api)
    service = build(api, http_factory)
    seen = []
    result = service.download(
        QUICKKEY, dest_dir=tmp_path, progress=lambda d, t: seen.append((d, t)),
    )
    written = tmp_path / "report.bin"
    assert written.read_bytes() == PAYLOAD
    assert result.verified is True
    assert result.size == len(PAYLOAD)
    assert seen[-1] == (len(PAYLOAD), len(PAYLOAD))
    assert not list(tmp_path.glob("*.part"))


def test_download_resumes_from_partial_file(api, http_factory, content, tmp_path):
    route_file(api)
    part = tmp_path / "report.bin.part"
    part.write_bytes(PAYLOAD[:100])
    service = build(api, http_factory)
    result = service.download(QUICKKEY, dest_dir=tmp_path)
    assert (tmp_path / "report.bin").read_bytes() == PAYLOAD
    assert result.resumed_from == 100
    assert content.ranges[-1] == "bytes=100-"


def test_download_restarts_when_server_ignores_range(api, http_factory, tmp_path):
    route_file(api)
    server = ContentServer(honour_range=False)
    original = api.handler

    def handler(request):
        if request.url.host == "download.example.test":
            return server(request)
        return original(request)

    api.handler = handler  # type: ignore[method-assign]
    (tmp_path / "report.bin.part").write_bytes(PAYLOAD[:50])
    service = build(api, http_factory)
    result = service.download(QUICKKEY, dest_dir=tmp_path)
    assert (tmp_path / "report.bin").read_bytes() == PAYLOAD
    assert result.size == len(PAYLOAD)


def test_download_discards_oversized_partial(api, http_factory, content, tmp_path):
    route_file(api)
    (tmp_path / "report.bin.part").write_bytes(b"Z" * (len(PAYLOAD) + 10))
    service = build(api, http_factory)
    result = service.download(QUICKKEY, dest_dir=tmp_path)
    assert (tmp_path / "report.bin").read_bytes() == PAYLOAD
    assert result.resumed_from == 0


def test_download_detects_size_mismatch(api, http_factory, tmp_path):
    route_file(api)
    server = ContentServer(truncate_at=10)
    original = api.handler

    def handler(request):
        if request.url.host == "download.example.test":
            return server(request)
        return original(request)

    api.handler = handler  # type: ignore[method-assign]
    service = build(api, http_factory)
    with pytest.raises(LocalIOError, match="size mismatch"):
        service.download(QUICKKEY, dest_dir=tmp_path)


def test_download_detects_hash_mismatch(api, http_factory, content, tmp_path):
    route_file(api, file_hash="0" * 64)
    service = build(api, http_factory)
    with pytest.raises(LocalIOError, match="hash mismatch"):
        service.download(QUICKKEY, dest_dir=tmp_path)
    assert not list(tmp_path.glob("*"))


def test_download_accepts_md5_hash(api, http_factory, content, tmp_path):
    md5_hex = hashlib.md5(PAYLOAD).hexdigest()  # noqa: S324 - MediaFire protocol digest, not a security control
    route_file(api, file_hash=md5_hex)
    service = build(api, http_factory)
    assert service.download(QUICKKEY, dest_dir=tmp_path).verified is True


def test_download_skips_verification_for_unknown_hash_format(
    api, http_factory, content, tmp_path,
):
    route_file(api, file_hash="abc")
    result = build(api, http_factory).download(QUICKKEY, dest_dir=tmp_path)
    assert result.verified is False


def test_download_sanitises_hostile_remote_filename(
    api, http_factory, content, tmp_path,
):
    route_file(api, filename="../../../../etc/passwd")
    service = build(api, http_factory)
    result = service.download(QUICKKEY, dest_dir=tmp_path)
    written = tmp_path.resolve()
    assert written in (tmp_path / result.filename).resolve().parents
    assert "/" not in result.filename
    assert (tmp_path / "passwd").exists()


def test_download_does_not_clobber_existing_file(
    api, http_factory, content, tmp_path,
):
    route_file(api)
    (tmp_path / "report.bin").write_bytes(b"keep me")
    result = build(api, http_factory).download(QUICKKEY, dest_dir=tmp_path)
    assert (tmp_path / "report.bin").read_bytes() == b"keep me"
    assert result.filename == "report (1).bin"


def test_download_overwrite_flag_replaces(api, http_factory, content, tmp_path):
    route_file(api)
    (tmp_path / "report.bin").write_bytes(b"old")
    result = build(api, http_factory).download(
        QUICKKEY, dest_dir=tmp_path, overwrite=True,
    )
    assert result.filename == "report.bin"
    assert (tmp_path / "report.bin").read_bytes() == PAYLOAD


def test_download_without_link_raises(api, http_factory, tmp_path):
    route_file(api)
    api.route(
        "file/get_links",
        envelope(
            "file/get_links",
            links=[{"quickkey": QUICKKEY,
                    "direct_download_error_message": "bandwidth exceeded"}],
        ),
    )
    with pytest.raises(NotFoundError, match="no usable link"):
        build(api, http_factory).download(QUICKKEY, dest_dir=tmp_path)


def test_download_reports_http_failure(api, http_factory, tmp_path):
    route_file(api)
    original = api.handler

    def handler(request):
        if request.url.host == "download.example.test":
            return httpx.Response(403, text="forbidden")
        return original(request)

    api.handler = handler  # type: ignore[method-assign]
    with pytest.raises(NotFoundError, match="HTTP 403"):
        build(api, http_factory).download(QUICKKEY, dest_dir=tmp_path)


def test_download_many(api, http_factory, content, tmp_path):
    route_file(api)
    results = build(api, http_factory).download_many(
        [QUICKKEY, QUICKKEY], dest_dir=tmp_path,
    )
    assert len(results) == 2
    assert results[1].filename == "report (1).bin"


# ---------------------------------------------------------------------- walk
def test_walk_is_depth_limited(api, http_factory):
    def handler(request):
        key = request.url.params.get("folder_key")
        content_type = request.url.params.get("content_type")
        if content_type == "folders":
            child = {"folderkey": f"{key}-child", "name": f"child of {key}"}
            body = {"folders": [child] if len(key) < 20 else []}
        else:
            body = {"files": [{"quickkey": "q", "filename": "f.bin", "size": "1"}]}
        return httpx.Response(
            200, json=envelope("folder/get_content", folder_content=body),
        )

    api.route("folder/get_content", handler)
    service = build(api, http_factory)
    nodes = service.walk("root", depth=3)
    assert [node.depth for node in nodes] == [1, 2, 3]
    assert service.walk("root", depth=0) == []


def test_walk_ignores_cycles(api, http_factory):
    def handler(request):
        content_type = request.url.params.get("content_type")
        body = (
            {"folders": [{"folderkey": "loop", "name": "loop"}]}
            if content_type == "folders"
            else {"files": []}
        )
        return httpx.Response(
            200, json=envelope("folder/get_content", folder_content=body),
        )

    api.route("folder/get_content", handler)
    nodes = build(api, http_factory).walk("loop", depth=5)
    assert len(nodes) == 1


def test_remove_tries_file_then_folder(api, http_factory):
    api.route(
        "file/delete",
        httpx.Response(
            200,
            json={"response": {"result": "Error", "error": 110, "message": "no file"}},
        ),
    )
    api.route("folder/delete", envelope("folder/delete"))
    assert build(api, http_factory).remove("fk1") == "folder"


def test_remove_reports_file(api, http_factory):
    api.route("file/delete", envelope("file/delete"))
    assert build(api, http_factory).remove("qk1") == "file"
