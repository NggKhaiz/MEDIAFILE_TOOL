"""Domain models mapped from MediaFire Core API v1.5 JSON envelopes.

Every ``from_api`` constructor is defensive: the API returns numbers as
strings, omits optional keys, and occasionally returns ``null``.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

ROOT_FOLDER_KEY = "myfiles"
"""Moniker accepted by the API for the account's cloud root."""


def _text(payload: dict[str, Any], *keys: str, default: str = "") -> str:
    for key in keys:
        value = payload.get(key)
        if value not in (None, ""):
            return str(value)
    return default


def _number(payload: dict[str, Any], *keys: str, default: int = 0) -> int:
    for key in keys:
        value = payload.get(key)
        if value in (None, ""):
            continue
        try:
            return int(float(value))
        except (TypeError, ValueError):
            continue
    return default


def _flag(payload: dict[str, Any], key: str, *, default: bool = False) -> bool:
    value = payload.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"yes", "true", "1"}


@dataclass(slots=True, frozen=True)
class Account:
    """Subset of ``user/get_info`` relevant to the CLI."""

    email: str
    display_name: str
    storage_used: int
    storage_limit: int
    premium: bool

    @property
    def storage_free(self) -> int:
        """Bytes still available, never negative."""
        return max(self.storage_limit - self.storage_used, 0)

    @property
    def usage_ratio(self) -> float:
        """Fraction of the quota in use, ``0.0`` when the quota is unknown."""
        if self.storage_limit <= 0:
            return 0.0
        return min(self.storage_used / self.storage_limit, 1.0)

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> Account:
        """Build from a MediaFire API payload."""
        return cls(
            email=_text(payload, "email"),
            display_name=_text(payload, "display_name", "first_name"),
            storage_used=_number(payload, "used_storage_size"),
            storage_limit=_number(payload, "storage_limit"),
            premium=_flag(payload, "premium"),
        )


@dataclass(slots=True, frozen=True)
class RemoteFile:
    """A file in the user's cloud."""

    quickkey: str
    filename: str
    size: int
    created: str
    filetype: str
    hash_: str
    privacy: str

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> RemoteFile:
        """Build from a MediaFire API payload."""
        return cls(
            quickkey=_text(payload, "quickkey"),
            filename=_text(payload, "filename", default="(unnamed)"),
            size=_number(payload, "size"),
            created=_text(payload, "created"),
            filetype=_text(payload, "filetype", "mimetype"),
            hash_=_text(payload, "hash"),
            privacy=_text(payload, "privacy", default="private"),
        )


@dataclass(slots=True, frozen=True)
class RemoteFolder:
    """A folder in the user's cloud."""

    folderkey: str
    name: str
    created: str
    file_count: int
    folder_count: int
    privacy: str

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> RemoteFolder:
        """Build from a MediaFire API payload."""
        return cls(
            folderkey=_text(payload, "folderkey"),
            name=_text(payload, "name", default="(unnamed)"),
            created=_text(payload, "created"),
            file_count=_number(payload, "file_count"),
            folder_count=_number(payload, "folder_count"),
            privacy=_text(payload, "privacy", default="private"),
        )


@dataclass(slots=True, frozen=True)
class FolderListing:
    """One folder's direct children."""

    folder_key: str
    folders: tuple[RemoteFolder, ...] = ()
    files: tuple[RemoteFile, ...] = ()

    @property
    def total(self) -> int:
        """Number of children in this listing."""
        return len(self.folders) + len(self.files)


@dataclass(slots=True, frozen=True)
class FileLinks:
    """Link bundle returned by ``file/get_links``."""

    quickkey: str
    view: str = ""
    normal_download: str = ""
    direct_download: str = ""
    error: str = ""

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> FileLinks:
        """Build from a MediaFire API payload."""
        return cls(
            quickkey=_text(payload, "quickkey"),
            view=_text(payload, "view"),
            normal_download=_text(payload, "normal_download"),
            direct_download=_text(payload, "direct_download"),
            error=_text(payload, "direct_download_error_message", "error_message"),
        )

    @property
    def best(self) -> str:
        """Preferred URL for fetching bytes."""
        return self.direct_download or self.normal_download or self.view


@dataclass(slots=True, frozen=True)
class ResumableInfo:
    """``resumable_upload`` block of ``upload/check`` / ``upload/resumable``."""

    all_units_ready: bool
    number_of_units: int
    unit_size: int
    words: tuple[int, ...] = ()
    upload_key: str = ""

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> ResumableInfo:
        """Build from a MediaFire API payload."""
        bitmap = payload.get("bitmap")
        words: list[int] = []
        if isinstance(bitmap, dict):
            for word in bitmap.get("words") or []:
                try:
                    words.append(int(word))
                except (TypeError, ValueError):
                    words.append(0)
        return cls(
            all_units_ready=_flag(payload, "all_units_ready"),
            number_of_units=_number(payload, "number_of_units"),
            unit_size=_number(payload, "unit_size"),
            words=tuple(words),
            upload_key=_text(payload, "upload_key"),
        )

    @property
    def usable(self) -> bool:
        """True when the API supplied a workable chunking plan."""
        return self.unit_size > 0 and self.number_of_units > 0


@dataclass(slots=True, frozen=True)
class UploadCheck:
    """Decision inputs returned by ``upload/check``."""

    hash_exists: bool
    in_account: bool
    in_folder: bool
    file_exists: bool
    different_hash: bool
    resumable: ResumableInfo | None = None

    @property
    def instant_possible(self) -> bool:
        """The cloud already stores these bytes, so no transfer is needed."""
        return self.hash_exists and self.in_account

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> UploadCheck:
        """Build from a MediaFire API payload."""
        block = payload.get("resumable_upload")
        resumable = (
            ResumableInfo.from_api(block) if isinstance(block, dict) else None
        )
        return cls(
            hash_exists=_flag(payload, "hash_exists"),
            in_account=_flag(payload, "in_account"),
            in_folder=_flag(payload, "in_folder"),
            file_exists=_flag(payload, "file_exists"),
            different_hash=_flag(payload, "different_hash"),
            resumable=resumable,
        )


@dataclass(slots=True, frozen=True)
class PollStatus:
    """One ``upload/poll_upload`` observation."""

    status: int
    fileerror: int
    quickkey: str
    filename: str
    description: str = ""

    DONE_STATUS = 99

    @property
    def finished(self) -> bool:
        """True once the upload has a quickkey."""
        return self.status >= self.DONE_STATUS and bool(self.quickkey)

    @property
    def failed(self) -> bool:
        """True when MediaFire reported a file error."""
        return self.fileerror != 0

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> PollStatus:
        """Build from a MediaFire API payload."""
        return cls(
            status=_number(payload, "status"),
            fileerror=_number(payload, "fileerror"),
            quickkey=_text(payload, "quickkey"),
            filename=_text(payload, "filename"),
            description=_text(payload, "description"),
        )


@dataclass(slots=True, frozen=True)
class UploadResult:
    """Outcome of one upload, whatever path it took."""

    source: str
    filename: str
    quickkey: str
    size: int
    method: str
    skipped_units: int = 0
    uploaded_units: int = 0


@dataclass(slots=True, frozen=True)
class DownloadResult:
    """Outcome of one download."""

    quickkey: str
    filename: str
    path: str
    size: int
    resumed_from: int = 0
    verified: bool = False


@dataclass(slots=True)
class TransferSummary:
    """Aggregate report printed at the end of every run."""

    uploads: list[UploadResult] = field(default_factory=list)
    downloads: list[DownloadResult] = field(default_factory=list)
    failures: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when nothing failed during the run."""
        return not self.failures

    @property
    def bytes_moved(self) -> int:
        """Total bytes transferred in this run."""
        return sum(item.size for item in self.uploads) + sum(
            item.size - item.resumed_from for item in self.downloads
        )
