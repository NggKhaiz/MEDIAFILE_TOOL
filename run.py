#!/usr/bin/env python3
"""Cypher_Mediafire — single-command entrypoint.

    python run.py --help

Raven Hub — Cypher Office. Coded by: Cypher.
Copyright (c) 2026 Ngg.Khaiz (Raven Hub — Cypher Office). MIT licensed.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

MIN_PYTHON = (3, 11)


def _check_python() -> None:
    if sys.version_info < MIN_PYTHON:
        version = ".".join(str(part) for part in MIN_PYTHON)
        sys.stderr.write(f"Cypher_Mediafire requires Python {version} or newer\n")
        raise SystemExit(3)


def main() -> int:
    """Delegate to the CLI layer."""
    _check_python()
    from cli.app import main as cli_main

    return cli_main()


if __name__ == "__main__":
    raise SystemExit(main())
