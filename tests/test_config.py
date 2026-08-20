"""Configuration layering, validation, secret handling, and file permissions.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import json
import stat

import pytest

from core.config import (
    REDACTED,
    Settings,
    insecure_permissions,
    load_env,
    load_file,
    load_settings,
    save_settings,
)
from core.errors import ConfigError


def test_defaults_are_safe():
    settings = Settings()
    settings.validate()
    assert settings.base_url.startswith("https://")
    assert settings.verify_ssl is True
    assert settings.has_credentials is False


def test_require_credentials_names_what_is_missing():
    with pytest.raises(ConfigError) as excinfo:
        Settings(email="a@b.c").require_credentials()
    message = str(excinfo.value)
    assert "password" in message and "api_key" in message
    assert "CYPHER_MF_PASSWORD" in (excinfo.value.hint or "")


def test_validate_rejects_plain_http():
    with pytest.raises(ConfigError, match="https"):
        Settings(base_url="http://www.mediafire.com/api/1.5").validate()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout": 0},
        {"timeout": -1},
        {"max_retries": -1},
        {"backoff_factor": -0.5},
        {"poll_interval": 0},
        {"poll_timeout": 0},
        {"verify_ssl": False},
    ],
)
def test_validate_rejects_hostile_values(kwargs):
    with pytest.raises(ConfigError):
        Settings(**kwargs).validate()


def test_redacted_hides_secrets():
    settings = Settings(
        email="operator@example.test",
        password="hunter2",
        application_id="9999",
        api_key="topsecretkey",
    )
    shown = settings.redacted()
    assert shown["password"] == REDACTED
    assert shown["api_key"] == REDACTED
    assert "hunter2" not in json.dumps(shown)
    assert "topsecretkey" not in json.dumps(shown)
    assert shown["email"].endswith("@example.test")
    assert "operator" not in shown["email"]


def test_load_file_returns_empty_when_absent(tmp_path):
    assert load_file(tmp_path / "nope.json") == {}


def test_load_file_rejects_corrupt_json(tmp_path):
    target = tmp_path / "config.json"
    target.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_file(target)


def test_load_file_rejects_non_object(tmp_path):
    target = tmp_path / "config.json"
    target.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ConfigError, match="JSON object"):
        load_file(target)


def test_load_file_ignores_unknown_keys(tmp_path):
    target = tmp_path / "config.json"
    target.write_text(json.dumps({"email": "a@b.c", "rogue": "x"}), encoding="utf-8")
    assert load_file(target) == {"email": "a@b.c"}


def test_load_env_reads_prefixed_variables():
    env = {"CYPHER_MF_EMAIL": "e@x.y", "CYPHER_MF_TIMEOUT": "12", "OTHER": "no"}
    assert load_env(env) == {"email": "e@x.y", "timeout": "12"}


def test_environment_overrides_file(tmp_path):
    target = tmp_path / "config.json"
    target.write_text(json.dumps({"email": "file@x.y", "timeout": 5}), encoding="utf-8")
    settings = load_settings(target, {"CYPHER_MF_EMAIL": "env@x.y"})
    assert settings.email == "env@x.y"
    assert settings.timeout == 5.0
    assert isinstance(settings.timeout, float)


def test_load_settings_coerces_types(tmp_path):
    target = tmp_path / "config.json"
    target.write_text(
        json.dumps({"max_retries": "3", "verify_ssl": "yes", "timeout": "2.5"}),
        encoding="utf-8",
    )
    settings = load_settings(target, {})
    assert settings.max_retries == 3
    assert settings.verify_ssl is True
    assert settings.timeout == 2.5


def test_load_settings_rejects_uncoercible_value(tmp_path):
    target = tmp_path / "config.json"
    target.write_text(json.dumps({"timeout": "soon"}), encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid value for timeout"):
        load_settings(target, {})


def test_save_settings_uses_owner_only_permissions(tmp_path):
    target = tmp_path / "nested" / "config.json"
    settings = Settings(email="a@b.c", password="p", application_id="1", api_key="k")
    written = save_settings(settings, target)
    mode = stat.S_IMODE(written.stat().st_mode)
    assert mode == 0o600
    assert insecure_permissions(written) is False
    assert json.loads(written.read_text())["email"] == "a@b.c"


def test_save_settings_round_trips(tmp_path):
    target = tmp_path / "config.json"
    original = Settings(email="a@b.c", password="p", application_id="1", api_key="k")
    save_settings(original, target)
    assert load_settings(target, {}).persistable() == original.persistable()


def test_insecure_permissions_detects_world_readable(tmp_path):
    target = tmp_path / "config.json"
    target.write_text("{}", encoding="utf-8")
    target.chmod(0o644)
    assert insecure_permissions(target) is True


def test_merged_ignores_none():
    base = Settings(timeout=10.0)
    assert base.merged(timeout=None).timeout == 10.0
    assert base.merged(timeout=2.0).timeout == 2.0
