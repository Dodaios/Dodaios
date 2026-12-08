"""The model list each coding CLI last answered with, kept on disk.

Asking a CLI for its models can take half a minute (``agy models`` boots every
MCP server first), and a picker cannot wait for that. The picker shows the list
the CLI gave last time while a new read runs in the background. The lists
shipped with the app are only for a CLI that has never answered here: they are
out of date as soon as the vendor adds a model.

Only a list the CLI itself returned is stored, never a shipped one. Each login
has its own entry, and so does each folder for a CLI whose models depend on it.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Final

log = logging.getLogger(__name__)

Rows = list[dict[str, Any]]

#: runner -> the account platform its login belongs to.
_PLATFORMS: Final[dict[str, str]] = {
    "agy-cli": "antigravity",
    "codex-cli": "codex",
    "grok-cli": "grok-build",
    "opencode-cli": "opencode",
}
#: Runners whose models come from the project folder's own config too.
_PER_FOLDER: Final[frozenset[str]] = frozenset({"opencode-cli"})

#: Entries kept; the oldest go first.
_MAX_ENTRIES: Final[int] = 48
#: An unchanged list is written again only after this long.
_REWRITE_AFTER_S: Final[float] = 3600.0

_lock = threading.Lock()


def _path() -> Path:
    from dodaios.core.config import DATA_DIR

    return Path(DATA_DIR) / "agent_chat" / "cli_models.json"


def _entry_key(runner: str) -> str:
    """``runner`` on the login (and folder) the current catalog scope names."""
    from dodaios.agent_chat.runner_cli import base

    platform = _PLATFORMS[runner]
    try:
        from dodaios import agent_accounts

        pinned = agent_accounts.resolve(base._login_id(base.ACCOUNT_OVERRIDE.get() or "") or None)
        if pinned is None or pinned.platform != platform:
            # Nothing pinned, or another CLI's login: this CLI runs on its active one.
            pinned = agent_accounts.active_account(platform)  # type: ignore[arg-type]
        account = pinned.id
    except Exception as exc:  # noqa: BLE001 # broad-except: an optional account layer must not hide a list
        log.debug("model lists: no account for %s (%s)", runner, type(exc).__name__)
        account = ""
    folder = str(base._catalog_cwd()) if runner in _PER_FOLDER else ""
    return "|".join((runner, account, folder))


def _read() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:  # no CLI has answered yet
        return {}
    except (OSError, ValueError) as exc:
        log.warning("model lists: unreadable store, starting over: %s", exc)
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def remember(runner: str, rows: Rows) -> None:
    """Store what ``runner`` just answered. Blocking; never raises."""
    if runner not in _PLATFORMS or not rows:
        return
    key = _entry_key(runner)
    now = time.time()
    with _lock:
        entries = _read()
        old = entries.get(key) or {}
        if old.get("rows") == rows and 0 <= now - _saved_at(old) < _REWRITE_AFTER_S:
            return
        entries[key] = {"at": now, "rows": rows}
        newest = sorted(entries.items(), key=lambda item: _saved_at(item[1]), reverse=True)
        path = _path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(dict(newest[:_MAX_ENTRIES])), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            # The picker still has this answer in memory for now.
            log.warning("model lists: could not save the %s list: %s", runner, exc)


def recall(runner: str, *, max_age_s: float | None = None) -> Rows | None:
    """The list ``runner`` last answered with; ``None`` when there is none.

    ``max_age_s`` leaves out an older one. Blocking (one small file).
    """
    if runner not in _PLATFORMS:
        return None
    entry = _read().get(_entry_key(runner))
    if entry is None:
        return None
    if max_age_s is not None and time.time() - _saved_at(entry) > max_age_s:
        return None
    rows = entry.get("rows")
    if not isinstance(rows, list):
        return None
    return [row for row in rows if isinstance(row, dict) and row.get("id")] or None


def _saved_at(entry: dict[str, Any]) -> float:
    at = entry.get("at")
    return float(at) if isinstance(at, (int, float)) else 0.0
