"""Console rendering: banner, tables, progress, summaries.

All presentation lives here so the core and adapter layers stay I/O free.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from rich.align import Align
from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)
from rich.table import Table
from rich.text import Text

from core.branding import (
    CODER,
    PROJECT,
    PUBLISHER,
    SUITE,
    TAGLINE,
    banner_lines,
    color,
    glyph,
)
from core.models import Account, DownloadResult, TransferSummary, UploadResult
from core.paths import human_size


class Ui:
    """Branded console surface with a quiet/JSON mode."""

    def __init__(
        self,
        *,
        quiet: bool = False,
        json_mode: bool = False,
        no_color: bool = False,
        console: Console | None = None,
    ) -> None:
        self.quiet = quiet
        self.json_mode = json_mode
        self.console = console or Console(
            no_color=no_color,
            soft_wrap=False,
            highlight=False,
        )
        self.err = Console(stderr=True, no_color=no_color, highlight=False)

    # ---------------------------------------------------------------- basics
    @property
    def silent(self) -> bool:
        """True when decorative output must be suppressed."""
        return self.quiet or self.json_mode

    def print(self, *args: Any, **kwargs: Any) -> None:
        """Print to the console unless output is suppressed."""
        if not self.silent:
            self.console.print(*args, **kwargs)

    def info(self, message: str) -> None:
        """Print a neutral status line."""
        self.print(f"[{color('ink')}]{glyph('arrow')} {message}[/]")

    def success(self, message: str) -> None:
        """Print a success line."""
        self.print(f"[bold {color('ok')}]{glyph('bullet')} {message}[/]")

    def warn(self, message: str) -> None:
        """Print a warning line."""
        self.print(f"[{color('warn')}]{glyph('bullet')} {message}[/]")

    def error(self, message: str, *, hint: str | None = None) -> None:
        """Print an error (and optional hint) to stderr, always."""
        self.err.print(f"[bold {color('fail')}]{glyph('bullet')} {message}[/]")
        if hint:
            self.err.print(f"[{color('ink')}]  {glyph('arrow')} {hint}[/]")

    def emit(self, payload: Any) -> None:
        """Print a JSON document when ``--json`` is active."""
        if self.json_mode:
            self.console.print_json(json.dumps(payload, default=str))

    # ---------------------------------------------------------------- banner
    def banner(self) -> None:
        """Render the Raven Signal wordmark."""
        if self.silent:
            return
        body = Text(justify="center")
        for index, line in enumerate(banner_lines()):
            tone = color("raven") if index % 2 == 0 else color("accent")
            body.append(line + "\n", style=tone)
        body.append(f"{TAGLINE}\n", style=f"italic {color('ink')}")
        body.append(
            f"{PUBLISHER} — {SUITE}  {glyph('spark')} coded by {CODER}",
            style=f"bold {color('signal')}",
        )
        self.console.print(
            Panel(
                Align.center(body),
                border_style=color("raven"),
                title=f"[bold {color('signal')}]{PROJECT}[/]",
                subtitle=f"[{color('wing')}]official API v1.5[/]",
                padding=(0, 2),
            ),
        )

    # ---------------------------------------------------------------- tables
    def _table(self, title: str) -> Table:
        return Table(
            title=f"[bold {color('signal')}]{title}[/]",
            header_style=f"bold {color('raven')}",
            border_style=color("wing"),
            title_justify="left",
            expand=False,
        )

    def account(self, account: Account) -> None:
        """Render the account/storage table."""
        if self.silent:
            return
        table = self._table("Account")
        table.add_column("Field")
        table.add_column("Value")
        used = human_size(account.storage_used)
        limit = human_size(account.storage_limit) if account.storage_limit else "n/a"
        table.add_row("Email", account.email or "—")
        table.add_row("Name", account.display_name or "—")
        table.add_row("Plan", "Premium" if account.premium else "Free")
        table.add_row("Used", f"{used} / {limit} ({account.usage_ratio:.1%})")
        table.add_row("Free", human_size(account.storage_free))
        self.console.print(table)

    def listing(
        self,
        folder_key: str,
        folders: Sequence[Any],
        files: Sequence[Any],
    ) -> None:
        """Render one folder's contents as a table."""
        if self.silent:
            return
        table = self._table(f"Contents of {folder_key}")
        table.add_column("Type", width=6)
        table.add_column("Key", width=16, style=color("wing"))
        table.add_column("Name", overflow="fold")
        table.add_column("Size", justify="right", width=10)
        for folder in folders:
            table.add_row(
                f"[{color('accent')}]{glyph('folder')} dir[/]",
                folder.folderkey,
                f"[bold]{folder.name}[/]",
                f"{folder.file_count + folder.folder_count} items",
            )
        for item in files:
            table.add_row(
                f"[{color('ink')}]{glyph('file')} file[/]",
                item.quickkey,
                item.filename,
                human_size(item.size),
            )
        if not folders and not files:
            table.add_row("—", "—", "[dim]empty folder[/]", "—")
        self.console.print(table)

    def tree(self, nodes: Sequence[Any]) -> None:
        """Render a recursive listing as an indented tree."""
        if self.silent:
            return
        for node in nodes:
            pad = "  " * (node.depth - 1)
            self.console.print(
                f"{pad}[bold {color('accent')}]{glyph('folder')} {node.folder.name}[/]"
                f" [{color('wing')}]{node.folder.folderkey}[/]",
            )
            for item in node.files:
                self.console.print(
                    f"{pad}  [{color('ink')}]{glyph('file')} {item.filename}[/]"
                    f" [{color('wing')}]{human_size(item.size)}[/]",
                )

    # -------------------------------------------------------------- progress
    @contextmanager
    def transfer(self, label: str, total: int, *, download: bool) -> Iterator[Any]:
        """Yield a ``(done, total)`` callback backed by a live progress bar."""
        if self.silent:
            yield lambda _done, _total: None
            return
        arrow = glyph("down") if download else glyph("up")
        progress = Progress(
            SpinnerColumn(style=color("signal")),
            TextColumn(f"[{color('accent')}]{arrow}[/] " + "{task.description}"),
            BarColumn(
                bar_width=28,
                complete_style=color("raven"),
                finished_style=color("ok"),
            ),
            DownloadColumn(),
            TransferSpeedColumn(),
            TimeRemainingColumn(),
            console=self.console,
            transient=True,
        )
        with progress:
            task = progress.add_task(label, total=total or None)

            def update(done: int, task_total: int) -> None:
                progress.update(task, completed=done, total=task_total or None)

            yield update

    # --------------------------------------------------------------- summary
    def summary(self, report: TransferSummary) -> None:
        """Human-readable end-of-run report (SPEC §4)."""
        if self.silent:
            return
        table = self._table("Run summary")
        table.add_column("Result", width=8)
        table.add_column("Item", overflow="fold")
        table.add_column("Detail")
        for up in report.uploads:
            table.add_row(
                f"[{color('ok')}]sent[/]",
                up.filename,
                f"{human_size(up.size)} {glyph('arrow')} {up.quickkey} "
                f"[{color('wing')}]({up.method})[/]",
            )
        for down in report.downloads:
            detail = f"{human_size(down.size)} {glyph('arrow')} {down.path}"
            if down.resumed_from:
                resumed = human_size(down.resumed_from)
                detail += f" [{color('wing')}](resumed @ {resumed})[/]"
            if down.verified:
                detail += f" [{color('ok')}]✓ hash[/]"
            table.add_row(f"[{color('ok')}]got[/]", down.filename, detail)
        for name, reason in report.failures:
            table.add_row(f"[{color('fail')}]fail[/]", name, reason)
        self.console.print(table)
        moved = human_size(report.bytes_moved)
        tone = color("ok") if report.ok else color("fail")
        self.console.print(
            f"[bold {tone}]{glyph('spark')} "
            f"{len(report.uploads)} up · {len(report.downloads)} down · "
            f"{len(report.failures)} failed · {moved} moved[/]",
        )


def upload_payload(result: UploadResult) -> dict[str, Any]:
    """JSON view of an upload result."""
    return {
        "source": result.source,
        "filename": result.filename,
        "quickkey": result.quickkey,
        "size": result.size,
        "method": result.method,
        "uploaded_units": result.uploaded_units,
        "skipped_units": result.skipped_units,
    }


def download_payload(result: DownloadResult) -> dict[str, Any]:
    """JSON view of a download result."""
    return {
        "quickkey": result.quickkey,
        "filename": result.filename,
        "path": result.path,
        "size": result.size,
        "resumed_from": result.resumed_from,
        "verified": result.verified,
    }
