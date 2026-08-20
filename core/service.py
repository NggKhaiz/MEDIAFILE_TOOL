"""Business logic: transfers, listings, and run summaries.

Pure orchestration — the API client and the progress sink are injected, so the
whole layer is testable without a network.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from adapters.mediafire import MediaFireClient
from core.errors import ApiError, LocalIOError, NotFoundError, UploadError
from core.hashing import missing_units, read_unit, sha256_bytes, sha256_file
from core.logging_setup import get_logger
from core.models import (
    DownloadResult,
    FolderListing,
    RemoteFile,
    RemoteFolder,
    UploadResult,
)
from core.paths import ensure_readable_file, resolve_destination, unique_path

SIMPLE_UPLOAD_LIMIT = 4 * 1024 * 1024
"""MediaFire's single-chunk comfort zone: files at or below 4 MiB."""

DOWNLOAD_BLOCK = 256 * 1024
QUICKKEY_RE = re.compile(r"^[0-9a-z]{11,15}$", re.IGNORECASE)
_URL_QUICKKEY_RE = re.compile(
    r"mediafire\.com/(?:file|file_premium|download|view|listen)/([0-9a-z]{11,15})",
    re.IGNORECASE,
)
_URL_QUERY_RE = re.compile(r"mediafire\.com/\?([0-9a-z]{11,15})", re.IGNORECASE)

ProgressCallback = Callable[[int, int], None]
"""``(bytes_done, bytes_total)`` — total may be 0 when unknown."""


def _noop(_done: int, _total: int) -> None:
    """Default progress sink."""


def parse_quickkey(target: str) -> str:
    """Accept a raw quickkey or a MediaFire URL and return the quickkey."""
    candidate = (target or "").strip()
    if not candidate:
        raise NotFoundError("empty download target")
    if QUICKKEY_RE.match(candidate):
        return candidate.lower()
    for pattern in (_URL_QUICKKEY_RE, _URL_QUERY_RE):
        found = pattern.search(candidate)
        if found:
            return found.group(1).lower()
    raise NotFoundError(
        f"cannot extract a quickkey from {target!r}",
        hint="pass a quickkey or a https://www.mediafire.com/file/<key>/… URL",
    )


@dataclass(slots=True, frozen=True)
class TreeNode:
    """One node of a recursive listing."""

    folder: RemoteFolder
    depth: int
    files: tuple[RemoteFile, ...] = ()


class MediaFireService:
    """High-level operations composed from official API calls."""

    def __init__(
        self,
        client: MediaFireClient,
        *,
        poll_interval: float = 2.0,
        poll_timeout: float = 900.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._poll_interval = poll_interval
        self._poll_timeout = poll_timeout
        self._sleep = sleep
        self._clock = clock
        self._log = get_logger()

    @property
    def client(self) -> MediaFireClient:
        """The underlying MediaFire API client."""
        return self._client

    # ------------------------------------------------------------- listings
    def list_folder(self, folder_key: str = "myfiles") -> FolderListing:
        """List one folder's direct children."""
        return self._client.list_folder(folder_key)

    def walk(
        self, folder_key: str = "myfiles", *, depth: int = 3,
    ) -> list[TreeNode]:
        """Breadth-first recursive listing, bounded by ``depth``."""
        if depth < 1:
            return []
        nodes: list[TreeNode] = []
        seen: set[str] = set()
        frontier: list[tuple[str, RemoteFolder | None, int]] = [
            (folder_key, None, 1),
        ]
        while frontier:
            key, folder, level = frontier.pop(0)
            if key in seen:
                continue
            seen.add(key)
            listing = self._client.list_folder(key)
            placeholder = folder or RemoteFolder(
                folderkey=key,
                name=key,
                created="",
                file_count=len(listing.files),
                folder_count=len(listing.folders),
                privacy="",
            )
            nodes.append(TreeNode(folder=placeholder, depth=level, files=listing.files))
            if level < depth:
                frontier.extend(
                    (child.folderkey, child, level + 1)
                    for child in listing.folders
                    if child.folderkey
                )
        return nodes

    # -------------------------------------------------------------- uploads
    def upload(
        self,
        source: Path,
        *,
        folder_key: str = "myfiles",
        progress: ProgressCallback = _noop,
    ) -> UploadResult:
        """Upload one file using the best available strategy."""
        path = ensure_readable_file(source)
        size = path.stat().st_size
        filename = path.name
        digest = sha256_file(path)
        self._log.info("upload start %s (%d bytes)", filename, size)

        check = self._client.upload_check(
            filename=filename,
            size=size,
            file_hash=digest,
            folder_key=folder_key,
            resumable=size > SIMPLE_UPLOAD_LIMIT,
        )

        if check.instant_possible:
            try:
                quickkey = self._client.upload_instant(
                    filename=filename,
                    size=size,
                    file_hash=digest,
                    folder_key=folder_key,
                )
            except ApiError as exc:
                # Legacy MD5 in the cloud: fall back to a real transfer.
                self._log.warning("instant upload unavailable (%s), uploading", exc)
            else:
                progress(size, size)
                return UploadResult(
                    source=str(path),
                    filename=filename,
                    quickkey=quickkey,
                    size=size,
                    method="instant",
                )

        resumable = check.resumable
        if size > SIMPLE_UPLOAD_LIMIT and resumable is not None and resumable.usable:
            return self._upload_resumable(
                path,
                size=size,
                digest=digest,
                folder_key=folder_key,
                progress=progress,
            )
        return self._upload_simple(
            path, size=size, digest=digest, folder_key=folder_key, progress=progress,
        )

    def _upload_simple(
        self,
        path: Path,
        *,
        size: int,
        digest: str,
        folder_key: str,
        progress: ProgressCallback,
    ) -> UploadResult:
        try:
            payload = path.read_bytes()
        except OSError as exc:
            raise LocalIOError(f"cannot read {path}: {exc}") from exc
        key = self._client.upload_simple(
            filename=path.name,
            size=size,
            file_hash=digest,
            payload=payload,
            folder_key=folder_key,
        )
        progress(size, size)
        quickkey = self._await_quickkey(key, path.name)
        return UploadResult(
            source=str(path),
            filename=path.name,
            quickkey=quickkey,
            size=size,
            method="simple",
            uploaded_units=1,
        )

    def _upload_resumable(
        self,
        path: Path,
        *,
        size: int,
        digest: str,
        folder_key: str,
        progress: ProgressCallback,
    ) -> UploadResult:
        check = self._client.upload_check(
            filename=path.name,
            size=size,
            file_hash=digest,
            folder_key=folder_key,
            resumable=True,
        )
        info = check.resumable
        if info is None or not info.usable:
            self._log.warning("no resumable plan for %s, using simple", path.name)
            return self._upload_simple(
                path,
                size=size,
                digest=digest,
                folder_key=folder_key,
                progress=progress,
            )

        unit_size = info.unit_size
        total_units = info.number_of_units
        pending = missing_units(list(info.words), total_units)
        skipped = total_units - len(pending)
        done_bytes = min(skipped * unit_size, size)
        progress(done_bytes, size)

        key = ""
        uploaded = 0
        with path.open("rb") as handle:
            for unit_id in pending:
                unit = read_unit(handle, unit_id, unit_size)
                if not unit:
                    continue
                returned_key, state = self._client.upload_unit(
                    filename=path.name,
                    size=size,
                    file_hash=digest,
                    unit_id=unit_id,
                    unit_hash=sha256_bytes(unit),
                    unit=unit,
                    folder_key=folder_key,
                )
                key = returned_key or key
                uploaded += 1
                done_bytes = min(done_bytes + len(unit), size)
                progress(done_bytes, size)
                if state.all_units_ready:
                    break

        if not key:
            raise UploadError(
                f"MediaFire returned no upload key for {path.name}",
                action="upload/resumable",
                hint="re-run the command; completed units are not re-sent",
            )
        quickkey = self._await_quickkey(key, path.name)
        return UploadResult(
            source=str(path),
            filename=path.name,
            quickkey=quickkey,
            size=size,
            method="resumable",
            skipped_units=skipped,
            uploaded_units=uploaded,
        )

    def _await_quickkey(self, key: str, filename: str) -> str:
        """Poll ``upload/poll_upload`` until the file materialises."""
        deadline = self._clock() + self._poll_timeout
        last_status = -1
        while self._clock() < deadline:
            status = self._client.poll_upload(key)
            if status.failed:
                raise UploadError(
                    f"MediaFire could not process {filename} "
                    f"(fileerror {status.fileerror})",
                    action="upload/poll_upload",
                )
            if status.finished:
                return status.quickkey
            if status.status != last_status:
                self._log.info(
                    "upload %s processing, status %d", filename, status.status,
                )
                last_status = status.status
            self._sleep(self._poll_interval)
        raise UploadError(
            f"timed out waiting for MediaFire to finish {filename}",
            action="upload/poll_upload",
            hint="the bytes were sent; check the account before re-uploading",
        )

    def upload_many(
        self,
        sources: Iterable[Path],
        *,
        folder_key: str = "myfiles",
        progress: ProgressCallback = _noop,
    ) -> list[UploadResult]:
        """Upload several files, returning one result each."""
        return [
            self.upload(source, folder_key=folder_key, progress=progress)
            for source in sources
        ]

    # ------------------------------------------------------------ downloads
    def download(
        self,
        target: str,
        *,
        dest_dir: Path,
        progress: ProgressCallback = _noop,
        overwrite: bool = False,
        verify: bool = True,
    ) -> DownloadResult:
        """Download one file by quickkey or URL, resuming a partial fetch."""
        quickkey = parse_quickkey(target)
        meta = self._client.get_file(quickkey)
        links = self._client.get_links(quickkey, link_type="direct_download")
        url = links.best
        if not url:
            raise NotFoundError(
                f"MediaFire returned no usable link for {quickkey}",
                hint=links.error or "the file may be private or removed",
            )

        final_path = resolve_destination(dest_dir, meta.filename or quickkey)
        if final_path.exists() and not overwrite:
            final_path = unique_path(final_path)
        part_path = final_path.with_name(final_path.name + ".part")

        resume_from = part_path.stat().st_size if part_path.exists() else 0
        if meta.size and resume_from >= meta.size:
            resume_from = 0
        received = resume_from
        progress(received, meta.size)

        try:
            with self._client.open_stream(url, offset=resume_from) as response:
                if response.status_code == 416:  # already complete
                    received = resume_from
                elif response.status_code >= 400:
                    raise NotFoundError(
                        f"download failed with HTTP {response.status_code}",
                        hint="the direct link may have expired; retry",
                    )
                else:
                    ranged = response.status_code == 206
                    mode = "ab" if (resume_from and ranged) else "wb"
                    if mode == "wb":
                        received = 0
                        resume_from = 0
                        progress(0, meta.size)
                    with part_path.open(mode) as sink:
                        for block in response.iter_bytes(DOWNLOAD_BLOCK):
                            sink.write(block)
                            received += len(block)
                            progress(received, meta.size)
        except OSError as exc:
            raise LocalIOError(f"cannot write {part_path}: {exc}") from exc

        if meta.size and received != meta.size:
            raise LocalIOError(
                f"size mismatch for {meta.filename}: got {received}, "
                f"expected {meta.size}",
                hint="re-run the command to resume the transfer",
            )

        verified = False
        if verify and meta.hash_:
            outcome = self._verify(part_path, meta.hash_)
            if outcome is False:
                part_path.unlink(missing_ok=True)
                raise LocalIOError(
                    f"hash mismatch for {meta.filename}; partial file discarded",
                    hint="re-run the command to download again",
                )
            if outcome is None:
                # Unknown digest format is "cannot verify", never "corrupt":
                # the bytes are kept and simply reported as unverified.
                self._log.warning(
                    "unrecognised hash format for %s; skipping verification",
                    meta.filename,
                )
            verified = outcome is True

        try:
            part_path.replace(final_path)
        except OSError as exc:
            raise LocalIOError(f"cannot finalise {final_path}: {exc}") from exc

        return DownloadResult(
            quickkey=quickkey,
            filename=final_path.name,
            path=str(final_path),
            size=received,
            resumed_from=resume_from,
            verified=verified,
        )

    @staticmethod
    def _verify(path: Path, expected: str) -> bool | None:
        """Compare the on-disk digest with the value MediaFire reported.

        Returns:
            ``True`` when it matches, ``False`` when it does not, and ``None``
            when the reported digest is in a format this tool cannot check.
        """
        expected = expected.strip().lower()
        if len(expected) == 64:
            return sha256_file(path) == expected
        if len(expected) == 32:
            digest = hashlib.md5(usedforsecurity=False)
            with path.open("rb") as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(block)
            return digest.hexdigest() == expected
        return None

    def download_many(
        self,
        targets: Sequence[str],
        *,
        dest_dir: Path,
        progress: ProgressCallback = _noop,
        overwrite: bool = False,
    ) -> list[DownloadResult]:
        """Download several targets, returning one result each."""
        return [
            self.download(
                target, dest_dir=dest_dir, progress=progress, overwrite=overwrite,
            )
            for target in targets
        ]

    # ---------------------------------------------------------------- delete
    def remove(self, key: str) -> str:
        """Delete a file (quickkey) or folder (folderkey); returns the kind."""
        try:
            self._client.delete_file(key)
        except (ApiError, NotFoundError):
            self._client.delete_folder(key)
            return "folder"
        return "file"
