"""MediaFire API client: signature chain, session lifecycle, endpoint mapping.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import hashlib

import httpx
import pytest

from adapters.mediafire import (
    MediaFireClient,
    Session,
    bootstrap_signature,
    call_signature,
    ratchet,
)
from core.errors import ApiError, AuthError, NetworkError, NotFoundError
from tests.conftest import (
    API_KEY,
    APP_ID,
    EMAIL,
    PASSWORD,
    TOKEN,
    envelope,
    error_envelope,
)


# ------------------------------------------------------------------ signatures
def test_bootstrap_signature_matches_official_example():
    """Official doc: SHA1('testemail@domain.com' + '111111' + '9999' + key)."""
    expected = hashlib.sha1(  # noqa: S324 - MediaFire protocol digest, not a security control
        b"testemail@domain.com1111119999abcdefghijklmnopqrst",
    ).hexdigest()
    assert (
        bootstrap_signature(
            "testemail@domain.com", "111111", "9999", "abcdefghijklmnopqrst",
        )
        == expected
    )


def test_call_signature_uses_secret_modulo_256_then_time_then_uri():
    uri = "/api/1.5/user/get_info.php?session_token=abc"
    payload = f"671359061000.8125{uri}".encode()
    expected = hashlib.md5(payload).hexdigest()  # noqa: S324 - MediaFire protocol digest, not a security control
    assert call_signature(9316931, "1359061000.8125", uri) == expected


def test_ratchet_matches_official_worked_example():
    """Official doc: 9316931 → 1970836733, and 67 → 253 modulo 256."""
    assert ratchet(9316931) == 1970836733
    assert 9316931 % 256 == 67
    assert ratchet(9316931) % 256 == 253


def test_ratchet_stays_in_range():
    key = 9316931
    for _ in range(500):
        key = ratchet(key)
        assert 0 <= key < 2147483647


def test_session_expiry_uses_refresh_margin():
    session = Session(token="t", secret_key=1, time_value="0", issued_at=0.0)
    assert session.expired(0.0) is False
    assert session.expired(479.0) is False
    assert session.expired(481.0) is True


# --------------------------------------------------------------- authentication
def test_authenticate_posts_credentials_in_body(client, api):
    session = client.authenticate()
    assert session.token == TOKEN
    assert session.secret_key == 9316931
    request = api.calls_to("user/get_session_token")[-1]
    assert request.method == "POST"
    assert PASSWORD not in str(request.url)
    assert API_KEY not in str(request.url)
    body = request.content.decode()
    assert "token_version=2" in body
    assert bootstrap_signature(EMAIL, PASSWORD, APP_ID, API_KEY) in body


def test_authenticate_is_cached(client, api):
    client.authenticate()
    client.authenticate()
    assert len(api.calls_to("user/get_session_token")) == 1


def test_authenticate_force_refreshes(client, api):
    client.authenticate()
    client.authenticate(force=True)
    assert len(api.calls_to("user/get_session_token")) == 2


def test_authenticate_refreshes_when_expired(api, http_factory):
    clock = {"t": 0.0}
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
        clock=lambda: clock["t"],
    )
    client.authenticate()
    clock["t"] = 500.0
    client.authenticate()
    assert len(api.calls_to("user/get_session_token")) == 2


def test_authenticate_rejects_missing_credentials(http_factory, api):
    client = MediaFireClient(
        http_factory(api), email="", password="", application_id="", api_key="",
    )
    with pytest.raises(AuthError, match="missing"):
        client.authenticate()


def test_authenticate_surfaces_api_rejection(api, client):
    api.route(
        "user/get_session_token",
        error_envelope("user/get_session_token", 127, "The signature is invalid"),
    )
    with pytest.raises(AuthError, match="signature is invalid"):
        client.authenticate()


def test_authenticate_rejects_empty_token(api, client):
    api.route(
        "user/get_session_token",
        {"response": {"result": "Success", "session_token": "", "secret_key": "1"}},
    )
    with pytest.raises(AuthError, match="empty session token"):
        client.authenticate()


def test_authenticate_requires_secret_key(api, client):
    api.route(
        "user/get_session_token",
        {"response": {"result": "Success", "session_token": TOKEN}},
    )
    with pytest.raises(AuthError, match="secret_key"):
        client.authenticate()


# ------------------------------------------------------------------ signed call
def test_signed_call_appends_matching_signature(client, api):
    api.route("user/get_info", envelope("user/get_info", user_info={"email": "a@b.c"}))
    client.get_account()
    request = api.calls_to("user/get_info")[-1]
    url = str(request.url)
    uri, _, signature = url.partition("&signature=")
    path_and_query = uri.split("www.mediafire.com", 1)[1]
    assert signature == call_signature(9316931, "1359061000.8125", path_and_query)
    assert path_and_query.startswith("/api/1.5/user/get_info.php?session_token=")


def test_secret_key_ratchets_on_new_key(client, api):
    api.route("user/get_info", envelope("user/get_info", user_info={}))
    client.get_account()
    assert client.session.secret_key == ratchet(9316931)
    client.get_account()
    assert client.session.secret_key == ratchet(ratchet(9316931))


def test_secret_key_holds_when_new_key_is_no(client, api):
    api.route(
        "user/get_info",
        {"response": {"result": "Success", "user_info": {}, "new_key": "no"}},
    )
    client.get_account()
    assert client.session.secret_key == 9316931


def test_session_error_triggers_reauth_and_replay(client, api):
    attempts = {"n": 0}

    def handler(request):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(
                200, json=error_envelope("user/get_info", 105, "session expired"),
            )
        return httpx.Response(200, json=envelope("user/get_info", user_info={}))

    api.route("user/get_info", handler)
    client.get_account()
    assert attempts["n"] == 2
    assert len(api.calls_to("user/get_session_token")) == 2


def test_signature_error_triggers_reauth(client, api):
    attempts = {"n": 0}

    def handler(request):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(
                200, json=error_envelope("user/get_info", 127, "bad signature"),
            )
        return httpx.Response(200, json=envelope("user/get_info", user_info={}))

    api.route("user/get_info", handler)
    client.get_account()
    assert attempts["n"] == 2


def test_reauth_is_attempted_only_once(client, api):
    api.route("user/get_info", error_envelope("user/get_info", 105, "expired"))
    with pytest.raises(ApiError, match="expired"):
        client.get_account()
    assert len(api.calls_to("user/get_info")) == 2


def test_api_error_is_typed(client, api):
    api.route("user/get_info", error_envelope("user/get_info", 120, "quota exceeded"))
    with pytest.raises(ApiError) as excinfo:
        client.get_account()
    assert excinfo.value.code == 120
    assert "user/get_info" in str(excinfo.value)


def test_not_found_codes_map_to_not_found(client, api):
    api.route("file/get_info", error_envelope("file/get_info", 110, "unknown quickkey"))
    with pytest.raises(NotFoundError, match="unknown quickkey"):
        client.get_file("abcdefghijklm")


def test_non_json_reply_is_reported(client, api):
    api.route("user/get_info", httpx.Response(503, text="<html>maintenance</html>"))
    with pytest.raises(ApiError, match="non-JSON reply"):
        client.get_account()


def test_malformed_envelope_is_reported(client, api):
    api.route("user/get_info", {"unexpected": True})
    with pytest.raises(ApiError, match="malformed reply"):
        client.get_account()


def test_missing_user_info_block(client, api):
    api.route("user/get_info", envelope("user/get_info"))
    with pytest.raises(ApiError, match="no user_info"):
        client.get_account()


# ---------------------------------------------------------------------- reads
def test_get_account_parses_storage(client, api):
    api.route(
        "user/get_info",
        envelope(
            "user/get_info",
            user_info={
                "email": "op@example.test",
                "display_name": "Operator",
                "used_storage_size": "1073741824",
                "storage_limit": "10737418240",
                "premium": "no",
            },
        ),
    )
    account = client.get_account()
    assert account.storage_used == 1073741824
    assert account.storage_free == 9663676416
    assert round(account.usage_ratio, 2) == 0.10
    assert account.premium is False


def test_list_folder_follows_chunk_pagination(client, api):
    pages = {"folders": 0, "files": 0}

    def handler(request):
        content_type = request.url.params.get("content_type")
        pages[content_type] += 1
        page = pages[content_type]
        if content_type == "folders":
            body = {
                "folders": [{"folderkey": f"fk{page}", "name": f"dir{page}"}],
                "more_chunks": "yes" if page == 1 else "no",
            }
        else:
            body = {
                "files": [{"quickkey": f"qk{page}", "filename": f"f{page}.bin",
                           "size": "10"}],
                "more_chunks": "no",
            }
        return httpx.Response(
            200, json=envelope("folder/get_content", folder_content=body),
        )

    api.route("folder/get_content", handler)
    listing = client.list_folder("myfiles")
    assert [f.folderkey for f in listing.folders] == ["fk1", "fk2"]
    assert [f.quickkey for f in listing.files] == ["qk1"]
    assert listing.total == 3


def test_list_folder_tolerates_empty_content(client, api):
    api.route("folder/get_content", envelope("folder/get_content"))
    listing = client.list_folder()
    assert listing.total == 0


def test_search_splits_folders_and_files(client, api):
    api.route(
        "folder/search",
        envelope(
            "folder/search",
            results=[
                {"folderkey": "fk1", "name": "docs"},
                {"quickkey": "qk1", "filename": "a.pdf", "size": "5"},
                {"noise": True},
            ],
        ),
    )
    folders, files = client.search("a")
    assert len(folders) == 1
    assert len(files) == 1


def test_get_links_returns_best_url(client, api):
    api.route(
        "file/get_links",
        envelope(
            "file/get_links",
            links=[{
                "quickkey": "qk1",
                "normal_download": "https://www.mediafire.com/file/qk1",
                "direct_download": "https://download.example.test/qk1/a.bin",
            }],
        ),
    )
    links = client.get_links("qk1", link_type="direct_download")
    assert links.best == "https://download.example.test/qk1/a.bin"


def test_get_links_without_links_raises(client, api):
    api.route("file/get_links", envelope("file/get_links", links=[]))
    with pytest.raises(NotFoundError, match="no links"):
        client.get_links("qk1")


def test_create_folder_returns_model(client, api):
    api.route("folder/create", envelope("folder/create", folder_key="nk", name="new"))
    folder = client.create_folder("new", "myfiles")
    assert (folder.folderkey, folder.name) == ("nk", "new")
    assert api.calls_to("folder/create")[-1].method == "POST"


def test_delete_helpers_use_post(client, api):
    api.route("file/delete", envelope("file/delete"))
    api.route("folder/delete", envelope("folder/delete"))
    client.delete_file("qk1")
    client.delete_folder("fk1")
    assert api.calls_to("file/delete")[-1].method == "POST"
    assert api.calls_to("folder/delete")[-1].method == "POST"


# -------------------------------------------------------------------- uploads
def test_upload_check_parses_resumable_block(client, api):
    api.route(
        "upload/check",
        envelope(
            "upload/check",
            hash_exists="no",
            in_account="no",
            resumable_upload={
                "all_units_ready": "no",
                "number_of_units": "4",
                "unit_size": "1048576",
                "bitmap": {"count": 1, "words": ["3"]},
                "upload_key": "uk1",
            },
        ),
    )
    check = client.upload_check(
        filename="a.bin", size=4194304, file_hash="0" * 64,
    )
    assert check.instant_possible is False
    assert check.resumable is not None
    assert check.resumable.unit_size == 1048576
    assert check.resumable.words == (3,)
    assert check.resumable.usable is True


def test_upload_instant_returns_quickkey(client, api):
    api.route("upload/instant", envelope("upload/instant", quickkey="qk9"))
    assert (
        client.upload_instant(filename="a.bin", size=1, file_hash="0" * 64) == "qk9"
    )


def test_upload_instant_without_quickkey_raises(client, api):
    api.route("upload/instant", envelope("upload/instant"))
    with pytest.raises(ApiError, match="no quickkey"):
        client.upload_instant(filename="a.bin", size=1, file_hash="0" * 64)


def test_upload_simple_sends_headers_and_multipart(client, api):
    api.route("upload/simple", envelope("upload/simple", doupload={"key": "dk1"}))
    key = client.upload_simple(
        filename="a.bin", size=4, file_hash="f" * 64, payload=b"data",
    )
    assert key == "dk1"
    request = api.calls_to("upload/simple")[-1]
    assert request.headers["x-filesize"] == "4"
    assert request.headers["x-filehash"] == "f" * 64
    assert b"data" in request.content
    assert "multipart/form-data" in request.headers["content-type"]


def test_upload_simple_reports_doupload_error(client, api):
    api.route(
        "upload/simple",
        envelope("upload/simple", doupload={"key": "dk1", "result": "-8"}),
    )
    with pytest.raises(ApiError, match="rejected the file"):
        client.upload_simple(
            filename="a.bin", size=4, file_hash="f" * 64, payload=b"data",
        )


def test_upload_unit_sends_unit_headers(client, api):
    api.route(
        "upload/resumable",
        envelope(
            "upload/resumable",
            doupload={"key": "dk2"},
            resumable_upload={"all_units_ready": "yes", "number_of_units": "2",
                              "unit_size": "4"},
        ),
    )
    key, info = client.upload_unit(
        filename="a.bin", size=8, file_hash="f" * 64,
        unit_id=1, unit_hash="e" * 64, unit=b"abcd",
    )
    assert key == "dk2"
    assert info.all_units_ready is True
    request = api.calls_to("upload/resumable")[-1]
    assert request.headers["x-unit-id"] == "1"
    assert request.headers["x-unit-size"] == "4"
    assert request.headers["x-unit-hash"] == "e" * 64
    assert request.content == b"abcd"


def test_upload_headers_strip_non_ascii(client, api):
    api.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    client.upload_simple(
        filename="báo cáo\r\nX-Injected: 1.pdf",
        size=1, file_hash="f" * 64, payload=b"x",
    )
    header = api.calls_to("upload/simple")[-1].headers["x-filename"]
    assert "\r" not in header and "\n" not in header
    assert "X-Injected" in header  # flattened into the value, not a new header


def test_poll_upload_parses_status(client, api):
    api.route(
        "upload/poll_upload",
        envelope(
            "upload/poll_upload",
            doupload={"status": "99", "fileerror": "0", "quickkey": "qk1",
                      "filename": "a.bin"},
        ),
    )
    status = client.poll_upload("dk1")
    assert status.finished is True
    assert status.failed is False


def test_poll_upload_without_doupload(client, api):
    api.route("upload/poll_upload", envelope("upload/poll_upload"))
    with pytest.raises(ApiError, match="no doupload"):
        client.poll_upload("dk1")


def test_open_stream_rejects_non_http_url(client):
    with pytest.raises(NetworkError, match="non-HTTP URL"):
        client.open_stream("file:///etc/passwd")
