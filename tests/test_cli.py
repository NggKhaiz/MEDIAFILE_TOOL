"""CLI behaviour: parsing, exit codes, output modes, and error mapping.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import json

import httpx
import pytest

from cli.app import build_parser, main
from core.branding import PROJECT, PUBLISHER, plain_banner
from core.errors import ExitCode
from tests.conftest import API_KEY, APP_ID, EMAIL, PASSWORD, RecordingApi, envelope


def flat(text: str) -> str:
    """Collapse rich's console wrapping so assertions test content, not layout."""
    return " ".join(text.split())


COMMANDS = [
    "login", "whoami", "config", "ls", "tree", "search", "mkdir", "links",
    "upload", "download", "rm",
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Isolate config, state, and credentials from the developer's machine."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CYPHER_MF_EMAIL", EMAIL)
    monkeypatch.setenv("CYPHER_MF_PASSWORD", PASSWORD)
    monkeypatch.setenv("CYPHER_MF_APPLICATION_ID", APP_ID)
    monkeypatch.setenv("CYPHER_MF_API_KEY", API_KEY)
    monkeypatch.setenv("CYPHER_MF_DOWNLOAD_DIR", str(tmp_path / "dl"))
    return tmp_path


@pytest.fixture
def wired(monkeypatch, api):
    """Point the CLI's HttpClient at the scripted API."""
    from adapters import http as http_module

    original = http_module.HttpClient.build

    def build(**kwargs):
        kwargs["transport"] = httpx.MockTransport(api.handler)
        kwargs.pop("verify", None)
        return original(**kwargs)

    monkeypatch.setattr(http_module.HttpClient, "build", staticmethod(build))
    monkeypatch.setattr("cli.app.HttpClient", http_module.HttpClient)
    return api


# ------------------------------------------------------------------- parsing
def test_parser_exposes_every_command():
    parser = build_parser()
    for command in COMMANDS:
        args = parser.parse_args([command, *_operands(command)])
        assert args.command == command


def _operands(command: str) -> list[str]:
    return {
        "search": ["text"],
        "mkdir": ["name"],
        "links": ["qk"],
        "upload": ["file.bin"],
        "download": ["qk"],
        "rm": ["qk"],
    }.get(command, [])


def test_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    assert PROJECT in capsys.readouterr().out


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert "1.0.0" in capsys.readouterr().out


def test_no_command_prints_help_and_usage_code(env, capsys):
    assert main([]) == ExitCode.USAGE
    assert "COMMAND" in capsys.readouterr().out


def test_unknown_command_is_a_usage_error():
    with pytest.raises(SystemExit) as excinfo:
        main(["definitely-not-a-command"])
    assert excinfo.value.code == 2


@pytest.mark.parametrize("command", COMMANDS)
def test_every_subcommand_has_help(command, capsys):
    with pytest.raises(SystemExit) as excinfo:
        main([command, "--help"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip()


# -------------------------------------------------------------------- config
def test_config_command_redacts_secrets(env, capsys):
    assert main(["config"]) == ExitCode.OK
    out = capsys.readouterr().out
    assert PASSWORD not in out
    assert API_KEY not in out
    assert "••" in out


def test_config_json_mode_is_valid_json(env, capsys):
    assert main(["--json", "config"]) == ExitCode.OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["settings"]["password"] != PASSWORD
    assert payload["config_exists"] in (True, False)


def test_missing_credentials_exit_code(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    for name in ("EMAIL", "PASSWORD", "APPLICATION_ID", "API_KEY"):
        monkeypatch.delenv(f"CYPHER_MF_{name}", raising=False)
    assert main(["whoami"]) == ExitCode.CONFIG
    assert "missing credentials" in flat(capsys.readouterr().err)


def test_corrupt_config_file_exit_code(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    assert main(["--config", str(bad), "whoami"]) == ExitCode.CONFIG
    assert "not valid JSON" in flat(capsys.readouterr().err)


def test_insecure_config_permissions_warn(tmp_path, monkeypatch, capsys):
    loose = tmp_path / "loose.json"
    loose.write_text(json.dumps({"email": "a@b.c"}), encoding="utf-8")
    loose.chmod(0o644)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    main(["--config", str(loose), "config"])
    assert "chmod 600" in flat(capsys.readouterr().out)


# ------------------------------------------------------------------ commands
def test_whoami_renders_account(env, wired, capsys):
    wired.route(
        "user/get_info",
        envelope(
            "user/get_info",
            user_info={"email": "op@example.test", "display_name": "Op",
                       "used_storage_size": "1024", "storage_limit": "2048"},
        ),
    )
    assert main(["whoami"]) == ExitCode.OK
    assert "op@example.test" in flat(capsys.readouterr().out)


def test_whoami_json(env, wired, capsys):
    wired.route(
        "user/get_info",
        envelope("user/get_info", user_info={"email": "op@example.test"}),
    )
    assert main(["--json", "whoami"]) == ExitCode.OK
    assert json.loads(capsys.readouterr().out)["email"] == "op@example.test"


def test_ls_renders_listing(env, wired, capsys):
    def handler(request):
        content_type = request.url.params.get("content_type")
        body = (
            {"folders": [{"folderkey": "fk1", "name": "Docs"}]}
            if content_type == "folders"
            else {"files": [{"quickkey": "qk1", "filename": "a.pdf",
                             "size": "2048"}]}
        )
        return httpx.Response(
            200, json=envelope("folder/get_content", folder_content=body),
        )

    wired.route("folder/get_content", handler)
    assert main(["ls"]) == ExitCode.OK
    out = flat(capsys.readouterr().out)
    assert "Docs" in out and "a.pdf" in out and "2.0 KiB" in out


def test_ls_json(env, wired, capsys):
    wired.route("folder/get_content", envelope("folder/get_content"))
    assert main(["--json", "ls", "fk1"]) == ExitCode.OK
    assert json.loads(capsys.readouterr().out)["folder_key"] == "fk1"


def test_tree_depth_is_clamped(env, wired, capsys):
    wired.route("folder/get_content", envelope("folder/get_content"))
    assert main(["tree", "--depth", "99"]) == ExitCode.OK
    assert main(["tree", "--depth", "-5"]) == ExitCode.OK


def test_mkdir_reports_new_key(env, wired, capsys):
    wired.route("folder/create", envelope("folder/create", folder_key="nk", name="New"))
    assert main(["mkdir", "New"]) == ExitCode.OK
    assert "nk" in flat(capsys.readouterr().out)


def test_links_prints_all_types(env, wired, capsys):
    wired.route(
        "file/get_links",
        envelope(
            "file/get_links",
            links=[{"quickkey": "abcdefghijklm",
                    "view": "https://v.test/x",
                    "direct_download": "https://d.test/x"}],
        ),
    )
    assert main(["links", "abcdefghijklm"]) == ExitCode.OK
    out = flat(capsys.readouterr().out)
    assert "https://v.test/x" in out and "https://d.test/x" in out


def test_links_rejects_bad_quickkey(env, wired, capsys):
    assert main(["links", "not-a-key"]) == ExitCode.NOT_FOUND
    assert "quickkey" in flat(capsys.readouterr().err)


def test_search_renders(env, wired, capsys):
    wired.route(
        "folder/search",
        envelope("folder/search",
                 results=[{"quickkey": "qk1", "filename": "found.txt",
                           "size": "1"}]),
    )
    assert main(["search", "found"]) == ExitCode.OK
    assert "found.txt" in flat(capsys.readouterr().out)


def test_upload_reports_summary(env, wired, tmp_path, capsys):
    source = tmp_path / "up.bin"
    source.write_bytes(b"payload")
    wired.route("upload/check", envelope("upload/check", hash_exists="no"))
    wired.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    wired.route(
        "upload/poll_upload",
        envelope("upload/poll_upload",
                 doupload={"status": "99", "fileerror": "0", "quickkey": "qk-up"}),
    )
    assert main(["upload", str(source)]) == ExitCode.OK
    out = flat(capsys.readouterr().out)
    assert "qk-up" in out and "Run summary" in out


def test_upload_missing_file_is_reported_not_crashed(env, wired, tmp_path, capsys):
    assert main(["upload", str(tmp_path / "ghost.bin")]) == ExitCode.API
    assert "ghost.bin" in flat(capsys.readouterr().err)


def test_upload_continues_after_one_failure(env, wired, tmp_path, capsys):
    good = tmp_path / "good.bin"
    good.write_bytes(b"ok")
    wired.route("upload/check", envelope("upload/check", hash_exists="no"))
    wired.route("upload/simple", envelope("upload/simple", doupload={"key": "dk"}))
    wired.route(
        "upload/poll_upload",
        envelope("upload/poll_upload",
                 doupload={"status": "99", "fileerror": "0", "quickkey": "qk"}),
    )
    code = main(["upload", str(tmp_path / "missing.bin"), str(good)])
    assert code == ExitCode.API
    assert "qk" in flat(capsys.readouterr().out)


def test_download_bad_target_exit_code(env, wired, capsys):
    assert main(["download", "not-a-quickkey"]) == ExitCode.API
    assert "quickkey" in flat(capsys.readouterr().err)


def test_rm_requires_confirmation_when_not_a_tty(env, wired, capsys):
    assert main(["rm", "qk1"]) == ExitCode.USAGE
    assert "--yes" in flat(capsys.readouterr().err)


def test_rm_with_yes_deletes(env, wired, capsys):
    wired.route("file/delete", envelope("file/delete"))
    assert main(["rm", "--yes", "qk1"]) == ExitCode.OK
    assert "trashed file" in flat(capsys.readouterr().out)


def test_rm_reports_failures(env, wired, capsys):
    wired.route(
        "file/delete",
        {"response": {"result": "Error", "error": 120, "message": "denied"}},
    )
    wired.route(
        "folder/delete",
        {"response": {"result": "Error", "error": 120, "message": "denied"}},
    )
    assert main(["rm", "--yes", "qk1"]) == ExitCode.API


# ------------------------------------------------------------------- errors
def test_network_failure_maps_to_network_exit_code(env, monkeypatch, capsys):
    from adapters import http as http_module

    def build(**kwargs):
        def handler(request):
            raise httpx.ConnectError("no route", request=request)

        kwargs["transport"] = httpx.MockTransport(handler)
        kwargs.pop("verify", None)
        kwargs["policy"] = None
        client = httpx.Client(transport=kwargs["transport"])
        return http_module.HttpClient(
            client,
            policy=http_module.RetryPolicy(max_retries=0, backoff_factor=0.0),
            sleep=lambda _s: None,
        )

    monkeypatch.setattr(http_module.HttpClient, "build", staticmethod(build))
    assert main(["whoami"]) == ExitCode.NETWORK
    assert "failed" in flat(capsys.readouterr().err)


def test_keyboard_interrupt_exits_130(env, monkeypatch, capsys):
    def boom(_ctx):
        raise KeyboardInterrupt

    monkeypatch.setitem(__import__("cli.app", fromlist=["HANDLERS"]).HANDLERS,
                        "whoami", boom)
    assert main(["whoami"]) == ExitCode.INTERRUPTED
    assert "interrupted" in flat(capsys.readouterr().err)


def test_api_error_maps_to_api_exit_code(env, wired, capsys):
    wired.route(
        "user/get_info",
        {"response": {"result": "Error", "error": 120, "message": "over quota"}},
    )
    assert main(["whoami"]) == ExitCode.API
    assert "over quota" in flat(capsys.readouterr().err)


def test_auth_failure_maps_to_auth_exit_code(env, capsys, monkeypatch):
    stub = RecordingApi()
    stub.route(
        "user/get_session_token",
        {"response": {"result": "Error", "error": 107, "message": "bad password"}},
    )
    from adapters import http as http_module

    original = http_module.HttpClient.build

    def build(**kwargs):
        kwargs["transport"] = httpx.MockTransport(stub.handler)
        kwargs.pop("verify", None)
        return original(**kwargs)

    monkeypatch.setattr(http_module.HttpClient, "build", staticmethod(build))
    assert main(["whoami"]) == ExitCode.AUTH
    assert "bad password" in flat(capsys.readouterr().err)


# ------------------------------------------------------------------ branding
def test_banner_carries_the_brand(env, wired, capsys):
    wired.route("user/get_info", envelope("user/get_info", user_info={}))
    main(["whoami"])
    out = flat(capsys.readouterr().out)
    assert PUBLISHER in out
    assert "Cypher" in out


def test_no_banner_flag(env, wired, capsys):
    wired.route("user/get_info", envelope("user/get_info", user_info={}))
    main(["--no-banner", "whoami"])
    assert "RAVEN" not in capsys.readouterr().out.upper().replace(" ", "")


def test_quiet_suppresses_decoration(env, wired, capsys):
    wired.route("user/get_info", envelope("user/get_info", user_info={}))
    main(["--quiet", "whoami"])
    assert capsys.readouterr().out.strip() == ""


def test_plain_banner_is_stable_text():
    text = plain_banner()
    assert PUBLISHER in text
    assert "coded by Cypher" in text
