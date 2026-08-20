"""Cypher_Mediafire command-line entrypoint.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from adapters.http import HttpClient, RetryPolicy
from adapters.mediafire import MediaFireClient
from cli.ui import Ui, download_payload, upload_payload
from core import __version__
from core.branding import CODER, PROJECT, PUBLISHER, SUITE, TAGLINE
from core.config import (
    Settings,
    config_path,
    insecure_permissions,
    load_settings,
    save_settings,
    state_dir,
)
from core.errors import (
    CypherError,
    ExitCode,
    LocalIOError,
)
from core.logging_setup import get_logger, setup_logging
from core.models import TransferSummary
from core.paths import human_size
from core.service import MediaFireService, parse_quickkey

LOG_FILENAME = "cypher_mediafire.log"
ROOT = "myfiles"


@dataclass(slots=True)
class Context:
    """Everything a command handler needs."""

    args: argparse.Namespace
    settings: Settings
    ui: Ui


# --------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    """Construct the full argument parser."""
    parser = argparse.ArgumentParser(
        prog="cypher-mediafire",
        description=(
            f"{PROJECT} v{__version__} — {TAGLINE}. "
            f"{PUBLISHER} — {SUITE}, coded by {CODER}."
        ),
        epilog=(
            "Operates only on the MediaFire account whose credentials you "
            "supply, through the official Core API v1.5."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"{PROJECT} {__version__}")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--quiet", action="store_true", help="suppress decoration")
    parser.add_argument("--no-color", action="store_true", help="disable ANSI colour")
    parser.add_argument("--no-banner", action="store_true", help="skip the banner")
    parser.add_argument("--config", type=Path, default=None, help="config file path")
    parser.add_argument(
        "--log-level",
        default=None,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="log verbosity",
    )
    parser.add_argument("--timeout", type=float, default=None, help="HTTP timeout (s)")
    parser.add_argument("--retries", type=int, default=None, help="retry attempts")

    subs = parser.add_subparsers(dest="command", metavar="COMMAND")

    subs.add_parser("login", help="authenticate and store credentials (mode 0600)")
    subs.add_parser("whoami", help="show the authenticated account")
    subs.add_parser("config", help="show effective configuration (secrets redacted)")

    p_ls = subs.add_parser("ls", help="list a folder's contents")
    p_ls.add_argument("folder_key", nargs="?", default=ROOT, help="folder key")

    p_tree = subs.add_parser("tree", help="recursive listing")
    p_tree.add_argument("folder_key", nargs="?", default=ROOT, help="folder key")
    p_tree.add_argument("--depth", type=int, default=3, help="maximum depth")

    p_search = subs.add_parser("search", help="search the account")
    p_search.add_argument("text", help="search text")
    p_search.add_argument("--folder-key", default=ROOT, help="restrict to a folder")

    p_mkdir = subs.add_parser("mkdir", help="create a folder")
    p_mkdir.add_argument("name", help="new folder name")
    p_mkdir.add_argument("--parent", default=ROOT, help="parent folder key")

    p_links = subs.add_parser("links", help="show a file's links")
    p_links.add_argument("quickkey", help="quickkey or MediaFire URL")

    p_up = subs.add_parser("upload", help="upload one or more files")
    p_up.add_argument("paths", nargs="+", type=Path, help="local files")
    p_up.add_argument("--folder-key", default=ROOT, help="destination folder key")

    p_down = subs.add_parser("download", help="download one or more files")
    p_down.add_argument("targets", nargs="+", help="quickkeys or MediaFire URLs")
    p_down.add_argument("--dest", type=Path, default=None, help="destination directory")
    p_down.add_argument("--overwrite", action="store_true", help="replace existing files")

    p_rm = subs.add_parser("rm", help="move files or folders to the trash")
    p_rm.add_argument("keys", nargs="+", help="quickkeys or folder keys")
    p_rm.add_argument("--yes", action="store_true", help="skip the confirmation prompt")

    return parser


# ------------------------------------------------------------------ plumbing
def _make_service(ctx: Context) -> tuple[MediaFireService, HttpClient]:
    """Wire settings → HTTP client → API client → service."""
    ctx.settings.require_credentials()
    policy = RetryPolicy(
        max_retries=ctx.settings.max_retries,
        backoff_factor=ctx.settings.backoff_factor,
    )
    http = HttpClient.build(timeout=ctx.settings.timeout, policy=policy)
    client = MediaFireClient(
        http,
        email=ctx.settings.email,
        password=ctx.settings.password,
        application_id=ctx.settings.application_id,
        api_key=ctx.settings.api_key,
        base_url=ctx.settings.base_url,
    )
    service = MediaFireService(
        client,
        poll_interval=ctx.settings.poll_interval,
        poll_timeout=ctx.settings.poll_timeout,
    )
    return service, http


def _confirm(ui: Ui, question: str, *, assume_yes: bool) -> bool:
    """Ask for confirmation; never block when stdin is not a TTY."""
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        ui.error("refusing to continue without --yes in a non-interactive shell")
        return False
    answer = input(f"{question} [y/N] ").strip().lower()
    return answer in {"y", "yes"}


def _prompt_credentials(settings: Settings, ui: Ui) -> Settings:
    """First-run onboarding: collect what is missing, keep what exists."""
    if not sys.stdin.isatty():
        settings.require_credentials()
        return settings

    ui.info("Register an app at mediafire.com/developers to get an ID and key.")
    email = input(f"MediaFire email [{settings.email}]: ").strip() or settings.email
    app_id = (
        input(f"Application ID [{settings.application_id}]: ").strip()
        or settings.application_id
    )
    api_key = getpass.getpass("API key (hidden): ").strip() or settings.api_key
    password = getpass.getpass("Account password (hidden): ").strip() or settings.password
    updated = settings.merged(
        email=email or None,
        application_id=app_id or None,
        api_key=api_key or None,
        password=password or None,
    )
    updated.require_credentials()
    return updated


# ------------------------------------------------------------------ commands
def cmd_config(ctx: Context) -> int:
    """Show the effective configuration with secrets redacted."""
    path = ctx.args.config or config_path()
    payload = {
        "config_file": str(path),
        "config_exists": path.exists(),
        "settings": ctx.settings.redacted(),
    }
    if ctx.ui.json_mode:
        ctx.ui.emit(payload)
    else:
        ctx.ui.info(f"config file: {path} ({'present' if path.exists() else 'absent'})")
        for key, value in ctx.settings.redacted().items():
            ctx.ui.print(f"  {key:<16} {value}")
    if path.exists() and insecure_permissions(path):
        ctx.ui.warn(f"{path} is readable by others — run: chmod 600 {path}")
    return ExitCode.OK


def cmd_login(ctx: Context) -> int:
    """Authenticate, verify, and persist credentials at mode 0600."""
    settings = _prompt_credentials(ctx.settings, ctx.ui)
    ctx.settings = settings
    service, http = _make_service(ctx)
    try:
        account = service.client.get_account()
    finally:
        http.close()
    path = save_settings(settings, ctx.args.config)
    ctx.ui.success(f"authenticated as {account.email or settings.email}")
    ctx.ui.info(f"credentials saved to {path} (mode 0600)")
    ctx.ui.account(account)
    ctx.ui.emit({"authenticated": True, "config_file": str(path)})
    return ExitCode.OK


def cmd_whoami(ctx: Context) -> int:
    """Show the authenticated account and its storage usage."""
    service, http = _make_service(ctx)
    try:
        account = service.client.get_account()
    finally:
        http.close()
    ctx.ui.account(account)
    ctx.ui.emit(
        {
            "email": account.email,
            "display_name": account.display_name,
            "premium": account.premium,
            "storage_used": account.storage_used,
            "storage_limit": account.storage_limit,
        },
    )
    return ExitCode.OK


def cmd_ls(ctx: Context) -> int:
    """List a folder's contents."""
    service, http = _make_service(ctx)
    try:
        listing = service.list_folder(ctx.args.folder_key)
    finally:
        http.close()
    ctx.ui.listing(listing.folder_key, listing.folders, listing.files)
    ctx.ui.emit(
        {
            "folder_key": listing.folder_key,
            "folders": [vars_of(f) for f in listing.folders],
            "files": [vars_of(f) for f in listing.files],
        },
    )
    return ExitCode.OK


def cmd_tree(ctx: Context) -> int:
    """Print a depth-limited recursive listing."""
    depth = max(1, min(int(ctx.args.depth), 10))
    service, http = _make_service(ctx)
    try:
        nodes = service.walk(ctx.args.folder_key, depth=depth)
    finally:
        http.close()
    ctx.ui.tree(nodes)
    ctx.ui.emit(
        [
            {
                "depth": node.depth,
                "folder": vars_of(node.folder),
                "files": [vars_of(f) for f in node.files],
            }
            for node in nodes
        ],
    )
    return ExitCode.OK


def cmd_search(ctx: Context) -> int:
    """Search the account for matching files and folders."""
    service, http = _make_service(ctx)
    try:
        folders, files = service.client.search(
            ctx.args.text, folder_key=ctx.args.folder_key,
        )
    finally:
        http.close()
    ctx.ui.listing(f"search: {ctx.args.text}", folders, files)
    ctx.ui.emit(
        {
            "query": ctx.args.text,
            "folders": [vars_of(f) for f in folders],
            "files": [vars_of(f) for f in files],
        },
    )
    return ExitCode.OK


def cmd_mkdir(ctx: Context) -> int:
    """Create a folder."""
    service, http = _make_service(ctx)
    try:
        folder = service.client.create_folder(ctx.args.name, ctx.args.parent)
    finally:
        http.close()
    ctx.ui.success(f"created {folder.name} ({folder.folderkey})")
    ctx.ui.emit(vars_of(folder))
    return ExitCode.OK


def cmd_links(ctx: Context) -> int:
    """Print the view/normal/direct links for one file."""
    quickkey = parse_quickkey(ctx.args.quickkey)
    service, http = _make_service(ctx)
    try:
        links = service.client.get_links(quickkey)
    finally:
        http.close()
    for label, value in (
        ("view", links.view),
        ("normal", links.normal_download),
        ("direct", links.direct_download),
    ):
        if value:
            ctx.ui.print(f"  {label:<7} {value}")
    if links.error:
        ctx.ui.warn(links.error)
    ctx.ui.emit(vars_of(links))
    return ExitCode.OK


def cmd_upload(ctx: Context) -> int:
    """Upload one or more local files."""
    report = TransferSummary()
    service, http = _make_service(ctx)
    try:
        for path in ctx.args.paths:
            label = Path(path).name
            try:
                size = Path(path).expanduser().stat().st_size
            except OSError as exc:
                report.failures.append((label, str(exc)))
                ctx.ui.error(f"{label}: {exc}")
                continue
            try:
                with ctx.ui.transfer(label, size, download=False) as progress:
                    result = service.upload(
                        Path(path),
                        folder_key=ctx.args.folder_key,
                        progress=progress,
                    )
            except CypherError as exc:
                report.failures.append((label, str(exc)))
                ctx.ui.error(f"{label}: {exc}", hint=exc.hint)
                continue
            report.uploads.append(result)
            ctx.ui.success(
                f"{result.filename} {human_size(result.size)} "
                f"→ {result.quickkey} ({result.method})",
            )
    finally:
        http.close()
    ctx.ui.summary(report)
    ctx.ui.emit(
        {
            "uploads": [upload_payload(item) for item in report.uploads],
            "failures": report.failures,
        },
    )
    return ExitCode.OK if report.ok else ExitCode.API


def cmd_download(ctx: Context) -> int:
    """Download one or more files by quickkey or URL."""
    dest = Path(ctx.args.dest or ctx.settings.download_dir)
    report = TransferSummary()
    service, http = _make_service(ctx)
    try:
        for target in ctx.args.targets:
            label = str(target)[:48]
            try:
                with ctx.ui.transfer(label, 0, download=True) as progress:
                    result = service.download(
                        target,
                        dest_dir=dest,
                        progress=progress,
                        overwrite=ctx.args.overwrite,
                    )
            except CypherError as exc:
                report.failures.append((label, str(exc)))
                ctx.ui.error(f"{label}: {exc}", hint=exc.hint)
                continue
            report.downloads.append(result)
            ctx.ui.success(f"{result.filename} → {result.path}")
    finally:
        http.close()
    ctx.ui.summary(report)
    ctx.ui.emit(
        {
            "downloads": [download_payload(item) for item in report.downloads],
            "failures": report.failures,
        },
    )
    return ExitCode.OK if report.ok else ExitCode.API


def cmd_rm(ctx: Context) -> int:
    """Move files or folders to the account's trash."""
    keys = list(ctx.args.keys)
    question = f"Move {len(keys)} item(s) to the MediaFire trash?"
    if not _confirm(ctx.ui, question, assume_yes=ctx.args.yes):
        ctx.ui.warn("aborted")
        return ExitCode.USAGE
    removed: list[dict[str, str]] = []
    failures: list[tuple[str, str]] = []
    service, http = _make_service(ctx)
    try:
        for key in keys:
            try:
                kind = service.remove(key)
            except CypherError as exc:
                failures.append((key, str(exc)))
                ctx.ui.error(f"{key}: {exc}", hint=exc.hint)
                continue
            removed.append({"key": key, "kind": kind})
            ctx.ui.success(f"trashed {kind} {key}")
    finally:
        http.close()
    ctx.ui.emit({"removed": removed, "failures": failures})
    return ExitCode.OK if not failures else ExitCode.API


HANDLERS = {
    "config": cmd_config,
    "login": cmd_login,
    "whoami": cmd_whoami,
    "ls": cmd_ls,
    "tree": cmd_tree,
    "search": cmd_search,
    "mkdir": cmd_mkdir,
    "links": cmd_links,
    "upload": cmd_upload,
    "download": cmd_download,
    "rm": cmd_rm,
}


def vars_of(obj: Any) -> dict[str, Any]:
    """Dataclass → JSON-ready dict.

    Trailing underscores (used to dodge Python keywords, e.g. ``hash_``) are
    stripped so the JSON contract stays clean for downstream consumers.
    """
    slots = getattr(type(obj), "__slots__", ())
    return {name.rstrip("_"): getattr(obj, name) for name in slots}


# ---------------------------------------------------------------------- main
def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments, dispatch, and map errors to exit codes."""
    parser = build_parser()
    args = parser.parse_args(argv)

    ui = Ui(
        quiet=args.quiet,
        json_mode=args.json,
        no_color=args.no_color or bool(os.environ.get("NO_COLOR")),
    )

    if not args.command:
        ui.banner()
        parser.print_help()
        return ExitCode.USAGE

    try:
        settings = load_settings(args.config)
        settings = settings.merged(
            timeout=args.timeout,
            max_retries=args.retries,
            log_level=args.log_level,
        )
        settings.validate()
    except CypherError as exc:
        ui.error(str(exc), hint=exc.hint)
        return int(exc.exit_code)

    setup_logging(
        level=settings.log_level,
        log_file=state_dir() / LOG_FILENAME,
        console=settings.log_level == "DEBUG",
    )
    log = get_logger()
    log.info("command=%s", args.command)

    path = args.config or config_path()
    if path.exists() and insecure_permissions(path) and args.command != "config":
        ui.warn(f"{path} is readable by others — run: chmod 600 {path}")

    if not args.no_banner and args.command not in {"config"}:
        ui.banner()

    handler = HANDLERS[args.command]
    ctx = Context(args=args, settings=settings, ui=ui)
    try:
        return int(handler(ctx))
    except KeyboardInterrupt:
        ui.error("interrupted — partial transfers are resumable")
        log.warning("interrupted by user")
        return int(ExitCode.INTERRUPTED)
    except CypherError as exc:
        ui.error(str(exc), hint=exc.hint)
        log.error("%s: %s", type(exc).__name__, exc)
        return int(exc.exit_code)
    except OSError as exc:
        wrapped = LocalIOError(str(exc))
        ui.error(f"local I/O failure: {exc}")
        log.error("OSError: %s", exc)
        return int(wrapped.exit_code)


def run() -> None:
    """Console-script shim."""
    sys.exit(main())
