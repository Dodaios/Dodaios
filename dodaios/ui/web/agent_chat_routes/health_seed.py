"""The last provider-health sweep, kept across a restart.

A sweep reads the login of every coding CLI by starting that CLI, and it ran
once per chat surface right after every start: twice the CLI processes, up to
twenty seconds each, in the seconds when the app is busiest (measured
2026-12-15 on a machine that restarts nine to sixteen times a day). Nothing a
restart does changes who is signed in.

The first read of a surface after a start therefore answers with the rows the
previous run saved, and this run's own sweep follows once the start is over.
A login the person changed while the app was closed is corrected by that
sweep; until then the dot is the one they last saw.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from loguru import logger

FILE_NAME = "provider_health.json"

#: Rows older than this say nothing about today.
MAX_AGE_S = 7 * 24 * 3600.0

#: How long after a seeded answer this run's own sweep starts.
RESWEEP_AFTER_S = 45.0


def _read(folder: Path) -> dict[str, Any]:
    try:
        data = json.loads((folder / FILE_NAME).read_text(encoding="utf-8"))
    except FileNotFoundError:  # no sweep was ever saved here: the caller sweeps
        return {}
    except (OSError, ValueError) as exc:
        logger.info("Provider health: the saved sweep is unreadable ({}); sweeping", exc)
        return {}
    return data if isinstance(data, dict) else {}


def load(folder: Path, surface: str, provider_ids: list[str]) -> list[dict[str, str]] | None:
    """The rows saved for ``surface``; ``None`` if absent, old, or for other rows."""
    entry = _read(folder).get(surface)
    if not isinstance(entry, dict):
        return None
    rows = entry.get("rows")
    saved_at = entry.get("saved_at")
    if not isinstance(rows, list) or not isinstance(saved_at, (int, float)):
        return None
    if not 0 <= time.time() - saved_at <= MAX_AGE_S:
        return None
    clean = [
        {key: str(row.get(key) or "") for key in ("provider", "status", "reason", "detail")}
        for row in rows
        if isinstance(row, dict)
    ]
    if [row["provider"] for row in clean] != list(provider_ids):
        return None
    return clean


def save(folder: Path, surface: str, rows: list[dict[str, str]]) -> None:
    """Keep ``rows`` for the next start. A failed write only costs that start a sweep."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        data = _read(folder)
        data[surface] = {"saved_at": time.time(), "rows": rows}
        tmp = folder / f"{FILE_NAME}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, folder / FILE_NAME)
    except OSError as exc:
        logger.info("Provider health: the sweep could not be saved ({})", exc)
