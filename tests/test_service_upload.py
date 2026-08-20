"""Upload pipeline: strategy selection, resumption, polling, failure paths.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import httpx
import pytest

from adapters.mediafire import MediaFireClient
from core.errors import LocalIOError, UploadError
from core.hashing import sha256_bytes, sha256_file
from core.service import SIMPLE_UPLOAD_LIMIT, MediaFireService
from tests.conftest import API_KEY, APP_ID, EMAIL, PASSWORD, envelope


@pytest.fixture
def service(api, http_factory):
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    return MediaFireService(
        client, poll_interval=0.0, poll_timeout=5.0,
        sleep=lambda _s: None, clock=_ticking(),
    )


def _ticking():
    state = {"t": 0.0}

    def clock():
        state["t"] += 0.01
        return state["t"]

    return clock


def route_poll(api, *, quickkey="qk-done", statuses=(99,)):
    queue = list(statuses)

    def handler(request):
        status = queue.pop(0) if len(queue) > 1 else queue[0]
        done = status >= 99
        return httpx.Response(
            200,
            json=envelope(
                "upload/poll_upload",
                doupload={
                    "status": str(status),
                    "fileerror": "0",
                    "quickkey": quickkey if done else "",
                    "filename": "a.bin",
                },
            ),
        )

    api.route("upload/poll_upload", handler)


def test_instant_upload_when_hash_exists(service, api, tmp_path):
    source = tmp_path / "a.bin"
    source.write_bytes(b"hello raven")
    api.route(
        "upload/check",
        envelope("upload/check", hash_exists="yes", in_account="yes"),
    )
    api.route("upload/instant", envelope("upload/instant", quickkey="qk-instant"))

    seen = []
    result = service.upload(source, progress=lambda d, t: seen.append((d, t)))

    assert result.method == "instant"
    assert result.quickkey == "qk-instant"
    assert seen[-1] == (11, 11)
    assert not api.calls_to("upload/simple")
    request = api.calls_to("upload/check")[-1]
    assert request.url.params["hash"] == sha256_file(source)


def test_instant_failure_falls_back_to_simple(service, api, tmp_path):
    source = tmp_path / "a.bin"
    source.write_bytes(b"legacy md5 file")
    api.route(
        "upload/check", envelope("upload/check", hash_exists="yes", in_account="yes"),
    )
    api.route(
        "upload/instant",
        httpx.Response(
            200,
            json={"response": {"result": "Error", "error": 158,
                               "message": "legacy hash"}},
        ),
    )
    api.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    route_poll(api, quickkey="qk-simple")

    result = service.upload(source)
    assert result.method == "simple"
    assert result.quickkey == "qk-simple"


def test_small_file_uses_simple_upload(service, api, tmp_path):
    source = tmp_path / "small.bin"
    source.write_bytes(b"x" * 1024)
    api.route("upload/check", envelope("upload/check", hash_exists="no"))
    api.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    route_poll(api, quickkey="qk-small")

    result = service.upload(source, folder_key="fk1")
    assert result.method == "simple"
    assert result.uploaded_units == 1
    assert api.calls_to("upload/simple")[-1].url.params["folder_key"] == "fk1"
    # A small file must not ask for a resumable plan.
    assert api.calls_to("upload/check")[-1].url.params["resumable"] == "no"


def test_large_file_uses_resumable_and_skips_uploaded_units(
    service, api, tmp_path,
):
    unit_size = 1024
    payload = bytes(range(256)) * 16  # 4096 bytes → 4 units
    source = tmp_path / "large.bin"
    source.write_bytes(payload)

    # Pretend the file is above the simple-upload threshold.
    api.route(
        "upload/check",
        envelope(
            "upload/check",
            hash_exists="no",
            resumable_upload={
                "all_units_ready": "no",
                "number_of_units": "4",
                "unit_size": str(unit_size),
                "bitmap": {"count": 1, "words": ["1"]},  # unit 0 already there
                "upload_key": "uk",
            },
        ),
    )
    api.route(
        "upload/resumable",
        envelope(
            "upload/resumable",
            doupload={"key": "dk-res"},
            resumable_upload={"all_units_ready": "no", "number_of_units": "4",
                              "unit_size": str(unit_size)},
        ),
    )
    route_poll(api, quickkey="qk-large")

    service_low = MediaFireService(
        service.client, poll_interval=0.0, poll_timeout=5.0,
        sleep=lambda _s: None, clock=_ticking(),
    )
    import core.service as service_module

    original = service_module.SIMPLE_UPLOAD_LIMIT
    service_module.SIMPLE_UPLOAD_LIMIT = 512
    try:
        result = service_low.upload(source)
    finally:
        service_module.SIMPLE_UPLOAD_LIMIT = original

    assert result.method == "resumable"
    assert result.skipped_units == 1
    assert result.uploaded_units == 3
    sent_ids = [
        int(req.headers["x-unit-id"]) for req in api.calls_to("upload/resumable")
    ]
    assert sent_ids == [1, 2, 3]
    # Unit hashes must match the exact slices sent.
    for req in api.calls_to("upload/resumable"):
        assert req.headers["x-unit-hash"] == sha256_bytes(req.content)
        assert req.headers["x-filehash"] == sha256_file(source)


def test_resumable_stops_early_when_all_units_ready(service, api, tmp_path):
    source = tmp_path / "large.bin"
    source.write_bytes(b"y" * 4096)
    api.route(
        "upload/check",
        envelope(
            "upload/check",
            hash_exists="no",
            resumable_upload={
                "all_units_ready": "no", "number_of_units": "4",
                "unit_size": "1024", "bitmap": {"count": 1, "words": ["0"]},
            },
        ),
    )
    api.route(
        "upload/resumable",
        envelope(
            "upload/resumable",
            doupload={"key": "dk"},
            resumable_upload={"all_units_ready": "yes", "number_of_units": "4",
                              "unit_size": "1024"},
        ),
    )
    route_poll(api)

    import core.service as service_module

    service_module.SIMPLE_UPLOAD_LIMIT = 512
    try:
        result = service_module.MediaFireService(
            service.client, poll_interval=0.0, sleep=lambda _s: None,
            clock=_ticking(),
        ).upload(source)
    finally:
        service_module.SIMPLE_UPLOAD_LIMIT = SIMPLE_UPLOAD_LIMIT
    assert result.uploaded_units == 1


def test_unusable_resumable_plan_falls_back_to_simple(service, api, tmp_path):
    source = tmp_path / "f.bin"
    source.write_bytes(b"z" * 2048)
    api.route(
        "upload/check",
        envelope(
            "upload/check",
            hash_exists="no",
            resumable_upload={"all_units_ready": "no", "number_of_units": "0",
                              "unit_size": "0"},
        ),
    )
    api.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    route_poll(api)
    import core.service as service_module

    service_module.SIMPLE_UPLOAD_LIMIT = 512
    try:
        result = service_module.MediaFireService(
            service.client, poll_interval=0.0, sleep=lambda _s: None,
            clock=_ticking(),
        ).upload(source)
    finally:
        service_module.SIMPLE_UPLOAD_LIMIT = SIMPLE_UPLOAD_LIMIT
    assert result.method == "simple"


def test_poll_waits_until_processing_completes(service, api, tmp_path):
    source = tmp_path / "a.bin"
    source.write_bytes(b"data")
    api.route("upload/check", envelope("upload/check", hash_exists="no"))
    api.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    route_poll(api, quickkey="qk-late", statuses=(1, 17, 99))

    result = service.upload(source)
    assert result.quickkey == "qk-late"
    assert len(api.calls_to("upload/poll_upload")) == 3


def test_poll_reports_file_error(service, api, tmp_path):
    source = tmp_path / "a.bin"
    source.write_bytes(b"data")
    api.route("upload/check", envelope("upload/check", hash_exists="no"))
    api.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    api.route(
        "upload/poll_upload",
        envelope(
            "upload/poll_upload",
            doupload={"status": "99", "fileerror": "14", "quickkey": ""},
        ),
    )
    with pytest.raises(UploadError, match="fileerror 14"):
        service.upload(source)


def test_poll_times_out(api, http_factory, tmp_path):
    source = tmp_path / "a.bin"
    source.write_bytes(b"data")
    api.route("upload/check", envelope("upload/check", hash_exists="no"))
    api.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    route_poll(api, statuses=(5,))
    ticks = {"t": 0.0}

    def clock():
        ticks["t"] += 1.0
        return ticks["t"]

    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    service = MediaFireService(
        client, poll_interval=0.0, poll_timeout=3.0, sleep=lambda _s: None,
        clock=clock,
    )
    with pytest.raises(UploadError, match="timed out"):
        service.upload(source)


def test_upload_rejects_missing_file(service, tmp_path):
    with pytest.raises(LocalIOError, match="no such file"):
        service.upload(tmp_path / "ghost.bin")


def test_upload_rejects_directory(service, tmp_path):
    with pytest.raises(LocalIOError, match="not a regular file"):
        service.upload(tmp_path)


def test_upload_many_returns_all_results(service, api, tmp_path):
    api.route("upload/check", envelope("upload/check", hash_exists="no"))
    api.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    route_poll(api)
    sources = []
    for index in range(3):
        path = tmp_path / f"f{index}.bin"
        path.write_bytes(b"x" * (index + 1))
        sources.append(path)
    assert len(service.upload_many(sources)) == 3


def test_empty_file_uploads_via_simple(service, api, tmp_path):
    source = tmp_path / "empty.bin"
    source.write_bytes(b"")
    api.route("upload/check", envelope("upload/check", hash_exists="no"))
    api.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    route_poll(api, quickkey="qk-empty")
    result = service.upload(source)
    assert result.size == 0
    assert result.quickkey == "qk-empty"
