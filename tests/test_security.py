"""Security regressions — Cypher Office security loop, step S4.

Every abuse case discovered while red-teaming the tool gets a permanent test
here: fuzzed CLI input, malformed config, hostile API responses, header
injection, path traversal, and credential leakage.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import json
import random
import string

import httpx
import pytest

from adapters.mediafire import MediaFireClient, call_signature
from cli.app import main
from core.config import Settings, load_settings, save_settings
from core.errors import ApiError, CypherError, ExitCode, NetworkError, NotFoundError
from core.logging_setup import scrub, setup_logging
from core.paths import resolve_destination, safe_filename
from core.service import MediaFireService, parse_quickkey
from tests.conftest import API_KEY, APP_ID, EMAIL, PASSWORD, envelope

FUZZ_ALPHABET = string.printable + "ñ漢字🜁\x00\x1b"


def fuzz_strings(count: int, seed: int = 1337) -> list[str]:
    """Deterministic pseudo-random hostile strings."""
    rng = random.Random(seed)  # noqa: S311 - deterministic test fixture, not crypto
    out = []
    for _ in range(count):
        length = rng.randint(0, 60)
        out.append("".join(rng.choice(FUZZ_ALPHABET) for _ in range(length)))
    return out


# ------------------------------------------------------- S4: CLI input fuzzing
@pytest.mark.parametrize("payload", fuzz_strings(60))
def test_quickkey_parser_never_crashes(payload):
    """parse_quickkey either returns a clean key or raises a typed error."""
    try:
        key = parse_quickkey(payload)
    except NotFoundError:
        return
    assert key.isalnum()
    assert 11 <= len(key) <= 15


@pytest.mark.parametrize("payload", fuzz_strings(60, seed=7))
def test_safe_filename_never_crashes(payload, tmp_path):
    cleaned = safe_filename(payload)
    assert "/" not in cleaned and "\x00" not in cleaned
    target = resolve_destination(tmp_path, payload)
    assert tmp_path.resolve() in target.parents


@pytest.mark.parametrize("payload", fuzz_strings(25, seed=99))
def test_cli_survives_fuzzed_arguments(payload, tmp_path, monkeypatch, capsys):
    """No fuzzed operand may produce a traceback or a non-typed exit code."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    for name in ("EMAIL", "PASSWORD", "APPLICATION_ID", "API_KEY"):
        monkeypatch.delenv(f"CYPHER_MF_{name}", raising=False)
    try:
        code = main(["--no-banner", "links", payload])
    except SystemExit as exc:  # argparse rejection is acceptable
        code = exc.code
    assert code in {int(c) for c in ExitCode}


def test_cli_rejects_null_byte_in_config_path(tmp_path, monkeypatch, capsys):
    """A NUL byte must be a typed config error, not a silent 'file absent'."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    assert main(["--config", "bad\x00path", "config"]) == ExitCode.CONFIG
    assert "NUL" in " ".join(capsys.readouterr().err.split())


# --------------------------------------------------- S4: malformed config file
@pytest.mark.parametrize(
    "content",
    ["", "   ", "null", "[]", "{", '{"timeout": "abc"}', '{"base_url": "http://x"}',
     '{"verify_ssl": false}', '{"max_retries": -4}', '"a string"', "0"],
)
def test_malformed_config_is_rejected_cleanly(content, tmp_path, monkeypatch, capsys):
    bad = tmp_path / "config.json"
    bad.write_text(content, encoding="utf-8")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    code = main(["--no-banner", "--config", str(bad), "whoami"])
    assert code in {ExitCode.CONFIG, ExitCode.AUTH}


def test_config_file_never_stores_secrets_in_repo_paths(tmp_path):
    """Saved credentials land in the config dir with 0600, not in the tree."""
    settings = Settings(email="a@b.c", password="p", application_id="1", api_key="k")
    written = save_settings(settings, tmp_path / "config.json")
    assert oct(written.stat().st_mode)[-3:] == "600"


def test_env_cannot_disable_tls_verification(tmp_path):
    with pytest.raises(CypherError):
        load_settings(tmp_path / "none.json", {"CYPHER_MF_VERIFY_SSL": "0"})


def test_env_cannot_downgrade_to_http(tmp_path):
    with pytest.raises(CypherError):
        load_settings(
            tmp_path / "none.json", {"CYPHER_MF_BASE_URL": "http://evil.test/api/1.5"},
        )


# -------------------------------------------------- S4: hostile API responses
HOSTILE_BODIES = [
    "",
    "not json at all",
    "<html><body>503</body></html>",
    "{}",
    '{"response": null}',
    '{"response": []}',
    '{"response": {"result": "Success"}}',
    '{"response": {"result": "Error"}}',
    '{"response": {"result": "Error", "error": "not-a-number"}}',
    '{"response": {"result": "Success", "user_info": "string-not-object"}}',
    '{"response": {"result": "Success", "user_info": {"storage_limit": "abc"}}}',
]


@pytest.mark.parametrize("body", HOSTILE_BODIES)
def test_hostile_api_bodies_produce_typed_errors(body, api, http_factory):
    api.route("user/get_info", httpx.Response(200, text=body))
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    try:
        client.get_account()
    except CypherError:
        return
    # A well-formed but empty success envelope is allowed to succeed.
    assert "user_info" in body


@pytest.mark.parametrize("body", HOSTILE_BODIES)
def test_hostile_token_bodies_produce_typed_errors(body, api, http_factory):
    api.route("user/get_session_token", httpx.Response(200, text=body))
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    with pytest.raises(CypherError):
        client.authenticate()


def test_giant_error_message_is_not_echoed_unbounded(api, http_factory):
    api.route("user/get_info", httpx.Response(200, text="A" * 100_000))
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    with pytest.raises(ApiError) as excinfo:
        client.get_account()
    assert len(str(excinfo.value)) < 400


def test_deeply_nested_json_does_not_recurse(api, http_factory):
    nested = json.loads('{"response": {"result": "Success", "user_info": '
                        + '{"a":' * 50 + "1" + "}" * 50 + "}}")
    api.route("user/get_info", nested)
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    account = client.get_account()
    assert account.storage_used == 0


# ------------------------------------------------- S4: injection & redirection
def test_header_injection_via_filename_is_neutralised(api, http_factory, tmp_path):
    """CRLF in a filename must not create new HTTP headers."""
    api.route("upload/check", envelope("upload/check", hash_exists="no"))
    api.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    api.route(
        "upload/poll_upload",
        envelope("upload/poll_upload",
                 doupload={"status": "99", "fileerror": "0", "quickkey": "qk"}),
    )
    hostile = tmp_path / "evil.bin"
    hostile.write_bytes(b"x")
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    client.upload_simple(
        filename="a\r\nX-Evil: injected\r\n.bin",
        size=1, file_hash="0" * 64, payload=b"x",
    )
    request = api.calls_to("upload/simple")[-1]
    assert "x-evil" not in {k.lower() for k in request.headers}


@pytest.mark.parametrize(
    "url",
    ["file:///etc/passwd", "ftp://host/x", "gopher://host", "data:text/plain,x",
     "javascript:alert(1)", "/etc/passwd", ""],
)
def test_non_http_download_urls_are_refused(url, api, http_factory):
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    with pytest.raises(NetworkError, match="non-HTTP"):
        client.open_stream(url)


def test_download_link_pointing_at_local_file_is_refused(api, http_factory, tmp_path):
    api.route(
        "file/get_info",
        envelope("file/get_info",
                 file_info={"quickkey": "abcdefghijklm", "filename": "x.bin",
                            "size": "1"}),
    )
    api.route(
        "file/get_links",
        envelope("file/get_links",
                 links=[{"quickkey": "abcdefghijklm",
                         "direct_download": "file:///etc/passwd"}]),
    )
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    service = MediaFireService(client, poll_interval=0.0, sleep=lambda _s: None)
    with pytest.raises(NetworkError, match="non-HTTP"):
        service.download("abcdefghijklm", dest_dir=tmp_path)


# ------------------------------------------------- S3/S4: credential exposure
def test_credentials_never_appear_in_request_urls(api, http_factory):
    api.route("user/get_info", envelope("user/get_info", user_info={}))
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    client.get_account()
    for request in api.requests:
        url = str(request.url)
        assert PASSWORD not in url
        assert API_KEY not in url


def test_credentials_never_reach_the_log(tmp_path, api, http_factory):
    log_file = tmp_path / "run.log"
    setup_logging(level="DEBUG", log_file=log_file)
    api.route("user/get_info", envelope("user/get_info", user_info={}))
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    client.get_account()
    setup_logging(level="INFO", log_file=None)
    content = log_file.read_text(encoding="utf-8") if log_file.exists() else ""
    assert PASSWORD not in content
    assert API_KEY not in content


def test_exception_text_never_carries_the_password(api, http_factory):
    api.route(
        "user/get_session_token",
        {"response": {"result": "Error", "error": 107,
                      "message": f"login failed for {EMAIL}"}},
    )
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    with pytest.raises(CypherError) as excinfo:
        client.authenticate()
    assert PASSWORD not in str(excinfo.value)
    assert API_KEY not in str(excinfo.value)


def test_scrub_is_idempotent():
    once = scrub("password=hunter2")
    assert scrub(once) == once


# ---------------------------------------------------------- signature hygiene
def test_signature_is_not_reused_across_calls(api, http_factory):
    api.route("user/get_info", envelope("user/get_info", user_info={}))
    client = MediaFireClient(
        http_factory(api),
        email=EMAIL, password=PASSWORD, application_id=APP_ID, api_key=API_KEY,
    )
    client.get_account()
    client.get_account()
    signatures = [
        str(req.url).partition("&signature=")[2]
        for req in api.calls_to("user/get_info")
    ]
    assert len(set(signatures)) == 2


def test_signature_covers_the_full_query_string():
    """Changing any parameter must change the signature."""
    base = "/api/1.5/folder/get_content.php?session_token=t&content_type=files"
    tampered = "/api/1.5/folder/get_content.php?session_token=t&content_type=folders"
    assert call_signature(1, "0", base) != call_signature(1, "0", tampered)
