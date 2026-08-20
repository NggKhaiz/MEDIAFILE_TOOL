"""Cypher_Mediafire brand assets: palette, banner, and console theming.

Visual identity "Raven Signal" is unique to this tool — no banner, wordmark,
or colour scheme is shared with any other Cypher Office project.

Raven Hub — Cypher Office. Coded by: Cypher.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from core import __version__

PROJECT = "Cypher_Mediafire"
SUITE = "Cypher Office"
PUBLISHER = "Raven Hub"
CODER = "Cypher"
TAGLINE = "official MediaFire Core API v1.5 client"

PALETTE_PATH = Path(__file__).resolve().parent.parent / "data" / "palette.json"

DEFAULT_PALETTE: dict[str, Any] = {
    "name": "Raven Signal",
    "colors": {
        "raven": "#6c5ce7",
        "signal": "#ffb454",
        "wing": "#4c566a",
        "ink": "#8fa1b3",
        "ok": "#3fb950",
        "warn": "#d29922",
        "fail": "#f85149",
        "accent": "#00d3d3",
    },
    "glyphs": {
        "bullet": "▪",
        "arrow": "›",  # noqa: RUF001 - deliberate brand glyph
        "up": "▲",
        "down": "▼",
        "folder": "▤",
        "file": "▫",
        "spark": "◆",
    },
}

WORDMARK = (
    "╔═╗╦ ╦╔═╗╦ ╦╔═╗╦═╗   ╔╦╗╔═╗╔╦╗╦╔═╗╔═╗╦╦═╗╔═╗\n"
    "║  ╚╦╝╠═╝╠═╣║╣ ╠╦╝   ║║║║╣  ║║║╠═╣╠╣ ║╠╦╝║╣ \n"
    "╚═╝ ╩ ╩  ╩ ╩╚═╝╩╚═   ╩ ╩╚═╝═╩╝╩╩ ╩╚  ╩╩╚═╚═╝\n"
    "        ▚ R A V E N   S I G N A L ▞         "
)


@lru_cache(maxsize=1)
def palette() -> dict[str, Any]:
    """Load ``data/palette.json``, falling back to the embedded palette."""
    try:
        loaded = json.loads(PALETTE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return DEFAULT_PALETTE
    if not isinstance(loaded, dict):
        return DEFAULT_PALETTE
    merged = dict(DEFAULT_PALETTE)
    merged.update(loaded)
    for section in ("colors", "glyphs"):
        base = dict(DEFAULT_PALETTE[section])
        candidate = loaded.get(section)
        if isinstance(candidate, dict):
            base.update({str(k): str(v) for k, v in candidate.items()})
        merged[section] = base
    return merged


def color(name: str) -> str:
    """Hex colour by palette name, defaulting to the ink tone."""
    colors: dict[str, str] = palette()["colors"]
    return colors.get(name, colors["ink"])


def glyph(name: str) -> str:
    """Palette glyph by name, defaulting to a bullet."""
    glyphs: dict[str, str] = palette()["glyphs"]
    return glyphs.get(name, glyphs["bullet"])


def banner_lines() -> list[str]:
    """Banner rows, returned as plain text for testability."""
    return [line for line in WORDMARK.strip("\n").splitlines() if line.strip()]


def subtitle() -> str:
    """One-line credit block shown under the wordmark."""
    return (
        f"{PROJECT} v{__version__} {glyph('arrow')} {TAGLINE}  "
        f"{glyph('spark')} {PUBLISHER} — {SUITE}  {glyph('spark')} coded by {CODER}"
    )


def plain_banner() -> str:
    """Full banner as plain text (used when colour is disabled)."""
    return "\n".join([*banner_lines(), subtitle()])
