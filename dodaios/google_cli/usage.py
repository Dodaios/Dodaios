"""Plan limits of the Google subscription, read through Antigravity's own ``/usage``.

The Gemini plan has no usage endpoint this app may call: its Code Assist quota
API answers only some accounts and needs the CLI's OAuth token, which this
codebase never reads (see :mod:`dodaios.google_cli.auth_service`). The
Antigravity CLI (``agy``) already shows the same numbers through its ``/usage``
command, and ``agy -p /usage`` prints them as a tab-separated table without
starting a model turn::

    Gemini Models<TAB>Five Hour Limit Remaining<TAB>100%<TAB>2026-12-01T02:17:09Z

So the CLI is asked, not the provider: no token is read, nothing is billed, and
the table is the CLI's own wording. The cost is one short-lived process, so a
reading is reused for :data:`SPAWN_TTL_S` whatever the panel's poll interval is.

Unlike the other subscriptions this one is a **read-only row**: ``agy`` has no
switchable seats here, so it is not a platform in :mod:`dodaios.agent_accounts`.
The row exists only for the Subscriptions tab (``gemini:default``).
"""

from __future__ import annotations

import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

from dodaios.agent_accounts import AccountSnapshot, AgentAccount
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

if TYPE_CHECKING:
    from dodaios.agent_usage import UsageWindow

#: The tab's platform id (the brand mark and the label come from it).
GEMINI_PLATFORM = "gemini"
GEMINI_ACCOUNT_ID = "gemini:default"
GEMINI_DISPLAY_NAME = "Gemini"

#: The CLI group whose limits are the Gemini plan's own; every other group the
#: table lists (e.g. "Claude and GPT models") is shown as a scoped limit.
_PRIMARY_GROUP = "gemini models"

#: Process start-up is seconds; a plan percentage does not move that fast.
SPAWN_TTL_S: float = 300.0
SPAWN_TIMEOUT_S: float = 45.0

_SESSION_MINUTES = 5 * 60
_WEEKLY_MINUTES = 7 * 24 * 60
_PERCENT = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*%\s*$")

_lock = threading.Lock()
#: ``(epoch, stdout)`` of the last successful run, shared by every caller.
_last: tuple[float, str] | None = None


def parse_usage_table(text: str) -> list[dict[str, Any]]:
    """Rows of ``agy -p /usage`` as ``{group, label, remaining, resets_at}``.

    Lines that are not four tab-separated fields with a percentage are skipped:
    a table this build cannot read yields no rows, never a guessed one.
    """
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        fields = [part.strip() for part in line.split("\t")]
        if len(fields) < 4:
            continue
        match = _PERCENT.match(fields[2])
        if match is None:
            continue
        rows.append(
            {
                "group": fields[0],
                "label": fields[1],
                "remaining": float(match.group(1)),
                "resets_at": fields[3] or None,
            }
        )
    return rows


def _window_minutes(label: str) -> int | None:
    lowered = label.lower()
    if "five hour" in lowered or "5 hour" in lowered:
        return _SESSION_MINUTES
    if "weekly" in lowered:
        return _WEEKLY_MINUTES
    return None


def windows_from_table(text: str) -> tuple[UsageWindow, ...]:
    """The table as :class:`dodaios.agent_usage.UsageWindow` s, used (not remaining)."""
    from dodaios.agent_usage import UsageWindow, _clamp_percent, _iso_or_none, _severity

    windows: list[UsageWindow] = []
    for row in parse_usage_table(text):
        minutes = _window_minutes(str(row["label"]))
        percent = _clamp_percent(100.0 - float(row["remaining"]))
        if minutes is None or percent is None:
            continue
        group = str(row["group"])
        primary = group.lower() == _PRIMARY_GROUP
        if primary:
            kind = "session" if minutes == _SESSION_MINUTES else "weekly"
            scope: str | None = None
            raw: str | None = None
        elif minutes == _WEEKLY_MINUTES:
            kind, scope, raw = "weekly_scoped", group, None
        else:
            kind, scope, raw = "other", None, f"{group} · 5 h"
        windows.append(
            UsageWindow(
                kind=kind,
                percent=percent,
                severity=_severity(percent),
                resets_at=_iso_or_none(row["resets_at"]),
                window_minutes=minutes,
                scope_label=scope,
                raw_label=raw,
            )
        )
    return tuple(windows)


def _run_usage(argv_prefix: list[str]) -> str | None:
    """stdout of ``agy -p /usage``, or ``None`` on any failure. Never raises."""
    try:
        done = subprocess.run(  # noqa: S603 - argv comes from the resolver, never a shell
            [*argv_prefix, "-p", "/usage"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=SPAWN_TIMEOUT_S,
            stdin=subprocess.DEVNULL,
            cwd=tempfile.gettempdir(),
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Gemini usage: agy /usage did not run: {}: {}", type(exc).__name__, exc)
        return None
    if done.returncode != 0:
        logger.warning("Gemini usage: agy /usage exited {}", done.returncode)
        return None
    return done.stdout


def read_table(*, now: float | None = None) -> str | None:
    """The CLI's usage table, reusing a recent run. ``None`` when it cannot be read."""
    from dodaios.google_cli.resolver import resolve_google_cli

    global _last
    stamp = time.time() if now is None else now
    with _lock:  # one process at a time: concurrent polls share the run
        if _last is not None and stamp - _last[0] < SPAWN_TTL_S:
            return _last[1]
        cli = resolve_google_cli()
        if cli is None or cli.kind != "agy":
            return None
        out = _run_usage(cli.argv_prefix)
        if out is not None and parse_usage_table(out):
            _last = (time.time(), out)
        return out


def clear_cache() -> None:
    global _last
    with _lock:
        _last = None


def gemini_seat() -> AccountSnapshot | None:
    """The read-only Gemini row, or ``None`` when Antigravity is not signed in.

    No email is shown: the Antigravity login is not the account the Gemini CLI
    lists in ``google_accounts.json``, and a wrong address is worse than none.
    """
    from dodaios.google_cli.auth_service import GoogleCliAuthService, _gemini_home

    status = GoogleCliAuthService().status()
    if not (status.installed and status.connected and status.cli_kind == "agy"):
        return None
    if status.mode != "oauth-personal":
        return None
    account = AgentAccount(
        id=GEMINI_ACCOUNT_ID,
        platform=GEMINI_PLATFORM,
        label="Default Gemini login",
        config_dir=Path(_gemini_home()),
        builtin=True,
    )
    return AccountSnapshot(
        account=account,
        connected=True,
        mode="subscription",
        message="Signed in to Antigravity with a Google plan.",
    )
