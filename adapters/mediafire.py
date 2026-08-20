"""MediaFire Core API v1.5 client.

Implements the documented public contract only:

* ``user/get_session_token`` with ``token_version=2``
* the call-signature chain ``MD5(secret_key % 256 + time + uri)``
* the secret-key ratchet ``key = (key * 16807) % 2147483647``
* folder / file / upload endpoints used by the CLI

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from adapters.http import HttpClient
from core.errors import (
    NOT_FOUND_ERROR_CODES,
    SESSION_ERROR_CODES,
    ApiError,
    AuthError,
    NetworkError,
    NotFoundError,
)
from core.logging_setup import get_logger
from core.models import (
    Account,
    FileLinks,
    FolderListing,
    PollStatus,
    RemoteFile,
    RemoteFolder,
    ResumableInfo,
    UploadCheck,
)

KEY_MULTIPLIER = 16807
KEY_MODULUS = 2147483647
SESSION_LIFETIME = 600.0
SESSION_REFRESH_MARGIN = 120.0
SIGNATURE_ERROR_CODES: frozenset[int] = frozenset({127})
MAX_CHUNKS = 500
CONTENT_TYPES = ("folders", "files")


def bootstrap_signature(
    email: str, password: str, application_id: str, api_key: str,
) -> str:
    """SHA-1 of ``email + password + application_id + api_key``."""
    payload = f"{email}{password}{application_id}{api_key}".encode()
    return hashlib.sha1(payload, usedforsecurity=False).hexdigest()


def call_signature(secret_key: int, time_value: str, uri: str) -> str:
    """MD5 of ``(secret_key % 256) + time + uri`` as required for token v2."""
    payload = f"{secret_key % 256}{time_value}{uri}".encode()
    return hashlib.md5(payload, usedforsecurity=False).hexdigest()


def ratchet(secret_key: int) -> int:
    """Advance the secret key: ``(key * 16807) % 2147483647``."""
    return secret_key * KEY_MULTIPLIER % KEY_MODULUS


@dataclass(slots=True)
class Session:
    """Live session-token-v2 state."""

    token: str
    secret_key: int
    time_value: str
    issued_at: float

    def expired(self, now: float, *, margin: float = SESSION_REFRESH_MARGIN) -> bool:
        """True once the token is inside its refresh margin."""
        return now - self.issued_at >= SESSION_LIFETIME - margin


class MediaFireClient:
    """Authenticated access to the official MediaFire Core API."""

    def __init__(
        self,
        http: HttpClient,
        *,
        email: str,
        password: str,
        application_id: str,
        api_key: str,
        base_url: str = "https://www.mediafire.com/api/1.5",
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = http
        self._email = email
        self._password = password
        self._application_id = application_id
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._clock = clock
        self._session: Session | None = None
        self._log = get_logger()

        split = urlsplit(self._base_url)
        self._origin = f"{split.scheme}://{split.netloc}"
        self._base_path = split.path.rstrip("/")

    # ------------------------------------------------------------- internals
    @property
    def session(self) -> Session | None:
        """Current session state, if authenticated."""
        return self._session

    def _uri(self, action: str, params: Mapping[str, Any]) -> str:
        """Signable URI: path + query, excluding host and ``signature``."""
        ordered = {
            key: str(value)
            for key, value in params.items()
            if value is not None and value != ""
        }
        query = urlencode(ordered)
        path = f"{self._base_path}/{action}.php"
        return f"{path}?{query}" if query else path

    @staticmethod
    def _envelope(response: httpx.Response, action: str) -> dict[str, Any]:
        """Extract and validate the ``response`` object of an API reply."""
        try:
            payload = json.loads(response.text)
        except json.JSONDecodeError as exc:
            snippet = response.text.strip()[:120]
            raise ApiError(
                f"non-JSON reply from {action} (HTTP {response.status_code}): "
                f"{snippet!r}",
                action=action,
                hint="MediaFire may be rate-limiting or returning an error page",
            ) from exc
        body = payload.get("response") if isinstance(payload, dict) else None
        if not isinstance(body, dict):
            raise ApiError(f"malformed reply from {action}", action=action)
        return body

    @staticmethod
    def _raise_for_result(body: dict[str, Any], action: str) -> None:
        """Translate ``result=Error`` envelopes into typed exceptions."""
        if str(body.get("result", "")).lower() == "success":
            return
        try:
            code: int | None = int(body.get("error", 0)) or None
        except (TypeError, ValueError):
            code = None
        message = str(body.get("message") or "MediaFire rejected the request")
        if code in NOT_FOUND_ERROR_CODES:
            raise NotFoundError(f"{message} (error {code})")
        raise ApiError(message, code=code, action=action)

    def _advance_key(self, body: Mapping[str, Any]) -> None:
        """Ratchet the secret key when the API asks for a new one."""
        if self._session is None:
            return
        if str(body.get("new_key", "")).lower() == "yes":
            self._session.secret_key = ratchet(self._session.secret_key)

    # -------------------------------------------------------- authentication
    def authenticate(self, *, force: bool = False) -> Session:
        """Obtain (or reuse) a session token v2."""
        current = self._session
        if current is not None and not force and not current.expired(self._clock()):
            return current

        missing = [
            name
            for name, value in (
                ("email", self._email),
                ("password", self._password),
                ("application_id", self._application_id),
                ("api_key", self._api_key),
            )
            if not value
        ]
        if missing:
            raise AuthError(
                "cannot authenticate, missing: " + ", ".join(missing),
                hint="run 'python run.py login'",
            )

        action = "user/get_session_token"
        form = {
            "email": self._email,
            "password": self._password,
            "application_id": self._application_id,
            "signature": bootstrap_signature(
                self._email, self._password, self._application_id, self._api_key,
            ),
            "token_version": "2",
            "response_format": "json",
        }
        # POST: credentials travel in the TLS-protected body, never in a URL.
        url = f"{self._origin}{self._base_path}/{action}.php"
        response = self._http.post(
            url,
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        body = self._envelope(response, action)
        if str(body.get("result", "")).lower() != "success":
            code = body.get("error")
            raise AuthError(
                f"{body.get('message', 'authentication failed')} (error {code})",
                hint="verify email, password, application_id and api_key",
            )

        token = str(body.get("session_token") or "")
        if not token:
            raise AuthError("MediaFire returned an empty session token")
        try:
            secret_key = int(body.get("secret_key"))
        except (TypeError, ValueError) as exc:
            raise AuthError(
                "MediaFire did not return a usable secret_key",
                hint="token_version=2 is required for signed calls",
            ) from exc

        self._session = Session(
            token=token,
            secret_key=secret_key,
            time_value=str(body.get("time") or ""),
            issued_at=self._clock(),
        )
        self._log.info("authenticated with MediaFire (token v2)")
        return self._session

    # ------------------------------------------------------------ signed call
    def call(
        self,
        action: str,
        params: Mapping[str, Any] | None = None,
        *,
        method: str = "GET",
        content: bytes | None = None,
        files: Any = None,
        headers: Mapping[str, str] | None = None,
        _retried: bool = False,
    ) -> dict[str, Any]:
        """Invoke a signed API action and return the ``response`` object."""
        session = self.authenticate()
        query: dict[str, Any] = {
            "session_token": session.token,
            "response_format": "json",
        }
        query.update({k: v for k, v in (params or {}).items() if v is not None})

        uri = self._uri(action, query)
        signature = call_signature(session.secret_key, session.time_value, uri)
        url = f"{self._origin}{uri}&signature={signature}"

        response = self._http.request(
            method,
            url,
            content=content,
            files=files,
            headers=headers,
        )
        body = self._envelope(response, action)
        self._advance_key(body)

        result_ok = str(body.get("result", "")).lower() == "success"
        if not result_ok and not _retried:
            code = _as_int(body.get("error"))
            if code in SESSION_ERROR_CODES or code in SIGNATURE_ERROR_CODES:
                self._log.warning(
                    "re-authenticating after error %s on %s", code, action,
                )
                self.authenticate(force=True)
                return self.call(
                    action,
                    params,
                    method=method,
                    content=content,
                    files=files,
                    headers=headers,
                    _retried=True,
                )
        self._raise_for_result(body, action)
        return body

    # ------------------------------------------------------------------ user
    def get_account(self) -> Account:
        """Account profile and storage usage."""
        body = self.call("user/get_info")
        info = body.get("user_info")
        if not isinstance(info, dict):
            raise ApiError("user/get_info returned no user_info block")
        return Account.from_api(info)

    # ---------------------------------------------------------------- folders
    def _content_page(
        self, folder_key: str, content_type: str, chunk: int,
    ) -> dict[str, Any]:
        body = self.call(
            "folder/get_content",
            {
                "folder_key": folder_key,
                "content_type": content_type,
                "chunk": chunk,
                "chunk_size": 100,
                "order_by": "name",
                "order_direction": "asc",
                "filter": "all",
            },
        )
        content = body.get("folder_content")
        return content if isinstance(content, dict) else {}

    def list_folder(self, folder_key: str = "myfiles") -> FolderListing:
        """All direct children of ``folder_key``, following chunk pagination."""
        folders: list[RemoteFolder] = []
        files: list[RemoteFile] = []
        for content_type in CONTENT_TYPES:
            chunk = 1
            while chunk <= MAX_CHUNKS:
                content = self._content_page(folder_key, content_type, chunk)
                if content_type == "folders":
                    folders.extend(
                        RemoteFolder.from_api(item)
                        for item in _as_list(content.get("folders"))
                    )
                else:
                    files.extend(
                        RemoteFile.from_api(item)
                        for item in _as_list(content.get("files"))
                    )
                if str(content.get("more_chunks", "no")).lower() != "yes":
                    break
                chunk += 1
        return FolderListing(
            folder_key=folder_key, folders=tuple(folders), files=tuple(files),
        )

    def create_folder(self, name: str, parent_key: str = "myfiles") -> RemoteFolder:
        """Create a folder and return it."""
        body = self.call(
            "folder/create",
            {
                "foldername": name,
                "parent_key": parent_key,
                "action_on_duplicate": "keep",
            },
            method="POST",
        )
        return RemoteFolder.from_api(
            {
                "folderkey": body.get("folder_key", ""),
                "name": body.get("name", name),
                "created": body.get("created", ""),
            },
        )

    def delete_folder(self, folder_key: str) -> None:
        """Move a folder to the account's trash."""
        self.call("folder/delete", {"folder_key": folder_key}, method="POST")

    def search(
        self, text: str, *, folder_key: str = "myfiles", search_all: bool = True,
    ) -> tuple[tuple[RemoteFolder, ...], tuple[RemoteFile, ...]]:
        """Search the account for ``text``."""
        body = self.call(
            "folder/search",
            {
                "search_text": text,
                "folder_key": folder_key,
                "search_all": "yes" if search_all else "no",
                "filter": "all",
            },
        )
        folders: list[RemoteFolder] = []
        files: list[RemoteFile] = []
        for item in _as_list(body.get("results")):
            if not isinstance(item, dict):
                continue
            if item.get("folderkey"):
                folders.append(RemoteFolder.from_api(item))
            elif item.get("quickkey"):
                files.append(RemoteFile.from_api(item))
        return tuple(folders), tuple(files)

    # ------------------------------------------------------------------ files
    def get_file(self, quickkey: str) -> RemoteFile:
        """Metadata for one file."""
        body = self.call("file/get_info", {"quick_key": quickkey})
        info = body.get("file_info")
        if not isinstance(info, dict):
            raise NotFoundError(f"no file information for quickkey {quickkey}")
        return RemoteFile.from_api(info)

    def get_links(self, quickkey: str, link_type: str = "") -> FileLinks:
        """View / normal / direct download links for one file."""
        params: dict[str, Any] = {"quick_key": quickkey}
        if link_type:
            params["link_type"] = link_type
        body = self.call("file/get_links", params)
        links = _as_list(body.get("links"))
        if not links or not isinstance(links[0], dict):
            raise NotFoundError(f"no links returned for quickkey {quickkey}")
        return FileLinks.from_api(links[0])

    def delete_file(self, quickkey: str) -> None:
        """Move a file to the account's trash."""
        self.call("file/delete", {"quick_key": quickkey}, method="POST")

    # ---------------------------------------------------------------- uploads
    def upload_check(
        self,
        *,
        filename: str,
        size: int,
        file_hash: str,
        folder_key: str = "myfiles",
        resumable: bool = True,
    ) -> UploadCheck:
        """Ask the API which upload strategy applies."""
        body = self.call(
            "upload/check",
            {
                "filename": filename,
                "size": size,
                "hash": file_hash,
                "folder_key": folder_key,
                "resumable": "yes" if resumable else "no",
            },
        )
        return UploadCheck.from_api(body)

    def upload_instant(
        self,
        *,
        filename: str,
        size: int,
        file_hash: str,
        folder_key: str = "myfiles",
    ) -> str:
        """Clone bytes already present in the cloud; returns the quickkey."""
        body = self.call(
            "upload/instant",
            {
                "filename": filename,
                "size": size,
                "hash": file_hash,
                "folder_key": folder_key,
                "action_on_duplicate": "keep",
            },
            method="POST",
        )
        quickkey = str(body.get("quickkey") or "")
        if not quickkey:
            raise ApiError("upload/instant returned no quickkey", action="upload/instant")
        return quickkey

    def upload_simple(
        self,
        *,
        filename: str,
        size: int,
        file_hash: str,
        payload: bytes,
        folder_key: str = "myfiles",
    ) -> str:
        """Single-chunk upload; returns the doupload key for polling."""
        body = self.call(
            "upload/simple",
            {"folder_key": folder_key, "action_on_duplicate": "keep"},
            method="POST",
            files={"file": (filename, payload, "application/octet-stream")},
            headers={
                "x-filename": _header_safe(filename),
                "x-filesize": str(size),
                "x-filehash": file_hash,
            },
        )
        return _doupload_key(body, "upload/simple")

    def upload_unit(
        self,
        *,
        filename: str,
        size: int,
        file_hash: str,
        unit_id: int,
        unit_hash: str,
        unit: bytes,
        folder_key: str = "myfiles",
    ) -> tuple[str, ResumableInfo]:
        """Upload one unit of a resumable upload."""
        body = self.call(
            "upload/resumable",
            {"folder_key": folder_key, "action_on_duplicate": "keep"},
            method="POST",
            content=unit,
            headers={
                "Content-Type": "application/octet-stream",
                "x-filename": _header_safe(filename),
                "x-filesize": str(size),
                "x-filehash": file_hash,
                "x-unit-id": str(unit_id),
                "x-unit-size": str(len(unit)),
                "x-unit-hash": unit_hash,
            },
        )
        block = body.get("resumable_upload")
        info = ResumableInfo.from_api(block if isinstance(block, dict) else {})
        return _doupload_key(body, "upload/resumable", required=False), info

    def poll_upload(self, key: str) -> PollStatus:
        """One poll of an in-flight upload."""
        body = self.call("upload/poll_upload", {"key": key})
        doupload = body.get("doupload")
        if not isinstance(doupload, dict):
            raise ApiError("upload/poll_upload returned no doupload block")
        return PollStatus.from_api(doupload)

    # -------------------------------------------------------------- downloads
    def open_stream(self, url: str, *, offset: int = 0) -> Any:
        """Context manager yielding a streaming response, optionally ranged."""
        headers = {"Range": f"bytes={offset}-"} if offset > 0 else {}
        if not url.lower().startswith(("http://", "https://")):
            raise NetworkError(f"refusing to fetch non-HTTP URL: {url!r}")
        return self._http.stream("GET", url, headers=headers)


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    return []


def _header_safe(value: str) -> str:
    """Strip characters that cannot legally appear in an HTTP header value."""
    cleaned = "".join(ch for ch in value if 32 <= ord(ch) < 127)
    return cleaned or "upload.bin"


def _doupload_key(
    body: Mapping[str, Any], action: str, *, required: bool = True,
) -> str:
    doupload = body.get("doupload")
    key = ""
    if isinstance(doupload, dict):
        key = str(doupload.get("key") or "")
        error = _as_int(doupload.get("result"))
        if error:
            raise ApiError(
                f"{action} rejected the file (result {error})", action=action,
            )
    if not key and required:
        raise ApiError(f"{action} returned no upload key", action=action)
    return key
