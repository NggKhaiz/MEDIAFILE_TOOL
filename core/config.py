"""Layered configuration: defaults → config file → environment.

Secrets are never written to the repository. The config file is created with
mode ``0600`` and refused (with a warning) if it is world/group readable.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Final

from core.errors import ConfigError

ENV_PREFIX: Final = "CYPHER_MF_"
APP_DIRNAME: Final = "cypher_mediafire"
CONFIG_FILENAME: Final = "config.json"
SECRET_FIELDS: Final = frozenset({"password", "api_key"})
SEMI_SECRET_FIELDS: Final = frozenset({"email", "application_id"})
REDACTED: Final = "••••••••"


def _xdg(env_var: str, default_suffix: str) -> Path:
    raw = os.environ.get(env_var)
    base = Path(raw) if raw else Path.home() / default_suffix
    return base / APP_DIRNAME


def config_dir() -> Path:
    """Directory holding ``config.json``."""
    return _xdg("XDG_CONFIG_HOME", ".config")


def state_dir() -> Path:
    """Directory holding logs and transfer state."""
    return _xdg("XDG_STATE_HOME", ".local/state")


def config_path() -> Path:
    """Effective config file path, honouring ``CYPHER_MF_CONFIG``."""
    override = os.environ.get(f"{ENV_PREFIX}CONFIG")
    return Path(override).expanduser() if override else config_dir() / CONFIG_FILENAME


@dataclass(slots=True)
class Settings:
    """Effective runtime configuration."""

    email: str = ""
    password: str = field(default="", repr=False)
    application_id: str = ""
    api_key: str = field(default="", repr=False)
    base_url: str = "https://www.mediafire.com/api/1.5"
    download_dir: str = "downloads"
    timeout: float = 30.0
    max_retries: int = 4
    backoff_factor: float = 0.75
    log_level: str = "INFO"
    poll_interval: float = 2.0
    poll_timeout: float = 900.0
    verify_ssl: bool = True

    # ---------------------------------------------------------------- helpers
    @property
    def has_credentials(self) -> bool:
        """True when all four credential fields are populated."""
        return all(
            (self.email, self.password, self.application_id, self.api_key),
        )

    def require_credentials(self) -> None:
        """Raise a helpful :class:`ConfigError` when credentials are missing."""
        missing = [
            name
            for name in ("email", "password", "application_id", "api_key")
            if not getattr(self, name)
        ]
        if missing:
            raise ConfigError(
                "missing credentials: " + ", ".join(missing),
                hint="run 'python run.py login' or export "
                + ", ".join(f"{ENV_PREFIX}{name.upper()}" for name in missing),
            )

    def validate(self) -> None:
        """Reject values that would make the HTTP layer misbehave."""
        if not self.base_url.startswith("https://"):
            raise ConfigError(
                f"base_url must use https, got {self.base_url!r}",
                hint="MediaFire authentication requires TLS",
            )
        if self.timeout <= 0:
            raise ConfigError("timeout must be greater than zero")
        if self.max_retries < 0:
            raise ConfigError("max_retries must be zero or greater")
        if self.backoff_factor < 0:
            raise ConfigError("backoff_factor must be zero or greater")
        if self.poll_interval <= 0:
            raise ConfigError("poll_interval must be greater than zero")
        if self.poll_timeout <= 0:
            raise ConfigError("poll_timeout must be greater than zero")
        if not self.verify_ssl:
            raise ConfigError(
                "verify_ssl cannot be disabled",
                hint="Cypher Office forbids shipping a TLS bypass switch",
            )

    def redacted(self) -> dict[str, Any]:
        """Config as a dict safe to print or log."""
        out: dict[str, Any] = {}
        for spec in fields(self):
            value = getattr(self, spec.name)
            if spec.name in SECRET_FIELDS and value:
                value = REDACTED
            elif spec.name in SEMI_SECRET_FIELDS and value:
                value = _mask(str(value))
            out[spec.name] = value
        return out

    def persistable(self) -> dict[str, Any]:
        """Config as a dict for on-disk storage (secrets included, mode 0600)."""
        return {spec.name: getattr(self, spec.name) for spec in fields(self)}

    def merged(self, **overrides: Any) -> Settings:
        """Return a copy with non-``None`` overrides applied."""
        clean = {key: val for key, val in overrides.items() if val is not None}
        return replace(self, **clean) if clean else self


def _mask(value: str) -> str:
    """Show only enough of a semi-secret to be recognisable."""
    if "@" in value:
        local, _, domain = value.partition("@")
        head = local[:2] if len(local) > 2 else local[:1]
        return f"{head}{'*' * 4}@{domain}"
    return value[:2] + "*" * max(len(value) - 2, 0)


_FIELD_TYPES = {spec.name: spec.type for spec in fields(Settings)}


def _coerce(name: str, raw: Any) -> Any:
    """Convert a config-file or environment value to the field's type."""
    annotation = str(_FIELD_TYPES.get(name, "str"))
    try:
        if annotation.startswith("float"):
            return float(raw)
        if annotation.startswith("int"):
            return int(raw)
        if annotation.startswith("bool"):
            if isinstance(raw, bool):
                return raw
            return str(raw).strip().lower() in {"1", "true", "yes", "on"}
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"invalid value for {name}: {raw!r}") from exc
    return str(raw)


def _checked_path(path: Path) -> Path:
    """Reject paths the OS cannot represent (embedded NUL bytes)."""
    if "\x00" in str(path):
        raise ConfigError(
            "config path contains a NUL byte",
            hint="pass a plain filesystem path",
        )
    return path


def load_file(path: Path | None = None) -> dict[str, Any]:
    """Read the JSON config file, tolerating absence, rejecting corruption."""
    target = _checked_path(path or config_path())
    if not target.exists():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"config file {target} is not valid JSON: {exc}",
            hint="fix or delete the file, then run 'login' again",
        ) from exc
    except OSError as exc:
        raise ConfigError(f"cannot read config file {target}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"config file {target} must contain a JSON object")
    return {key: val for key, val in raw.items() if key in _FIELD_TYPES}


def load_env(environ: dict[str, str] | None = None) -> dict[str, Any]:
    """Read ``CYPHER_MF_*`` overrides from the environment."""
    source = environ if environ is not None else dict(os.environ)
    out: dict[str, Any] = {}
    for name in _FIELD_TYPES:
        raw = source.get(f"{ENV_PREFIX}{name.upper()}")
        if raw is not None and raw != "":
            out[name] = raw
    return out


def insecure_permissions(path: Path) -> bool:
    """True when the config file is readable by group or others."""
    try:
        mode = path.stat().st_mode
    except OSError:  # pragma: no cover - race with deletion
        return False
    return bool(mode & (stat.S_IRWXG | stat.S_IRWXO))


def load_settings(
    path: Path | None = None,
    environ: dict[str, str] | None = None,
) -> Settings:
    """Build effective settings: defaults → file → environment."""
    merged: dict[str, Any] = {}
    merged.update(load_file(path))
    merged.update(load_env(environ))
    coerced = {name: _coerce(name, value) for name, value in merged.items()}
    settings = Settings(**coerced)
    settings.validate()
    return settings


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    """Persist settings to disk with owner-only permissions."""
    target = _checked_path(path or config_path())
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(settings.persistable(), indent=2, sort_keys=True)
        # Create with 0600 from the start: never widen then narrow.
        descriptor = os.open(
            target,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
            stat.S_IRUSR | stat.S_IWUSR,
        )
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(payload + "\n")
        target.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError as exc:
        raise ConfigError(f"cannot write config file {target}: {exc}") from exc
    return target
