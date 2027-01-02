"""Plan limits of the Google subscription, as Antigravity's ``/usage`` prints them.

Google offers no usage endpoint this app may call, and the login token is never
read here. ``agy -p /usage`` prints the numbers as a tab-separated table
without starting a model turn, so the CLI is asked instead::

    Gemini Models<TAB>Five Hour Limit Remaining<TAB>99%<TAB>2026-12-01T14:24:50Z

Four rules keep that background call harmless:

* **Version first.** Before 1.1.11 ``/usage`` was an ordinary prompt: it would
  start a model turn. An older or unreadable version is never asked.
* **No hooks, no MCP servers.** agy starts all of them even for ``/usage`` (23
  child processes measured). It runs in an isolated home
  (:mod:`dodaios.google_cli.isolated_home`) and in a folder of its own, never
  in the shared temp folder. Without that home it does not run at all.
* **The program itself, not a wrapper.** A ``agy.cmd`` on PATH may add switches
  such as ``--dangerously-skip-permissions``.
* **Nobody waits for it.** One background thread reads; callers get the last
  answer at once. After a failure the next try waits (:data:`FAILURE_BACKOFF_S`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from loguru import logger

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

if TYPE_CHECKING:
    from dodaios.agent_accounts import AccountSnapshot
    from dodaios.agent_usage import AccountUsage, UsageWindow

#: The Agentic IDE's registry key, so the thread bar of an Antigravity thread
#: finds the same reading. It is not an account platform: agy has one login.
PLATFORM: Final = "antigravity"
ACCOUNT_ID: Final = "antigravity:default"

#: The first agy that answers ``-p /usage`` itself (its changelog).
MIN_VERSION: Final[tuple[int, int, int]] = (1, 1, 11)
#: Versions with the native ``agy usage --json`` subcommand (0-turn JSON).
JSON_USAGE_MIN_VERSION: Final[tuple[int, int, int]] = (1, 6, 0)

SUCCESS_TTL_S: Final = 300.0
#: After the first failure in a row, and after every further one. The first
#: is often only a busy computer.
FAILURE_BACKOFF_S: Final = (120.0, 900.0)
#: The least time between two runs, also for the Refresh button.
FORCED_GAP_S: Final = 20.0
#: An older answer is dropped: a stale percentage is worse than none.
MAX_AGE_S: Final = 3600.0
#: Generous, because nobody waits: ``agy --version`` alone took more than
#: 30 s on a fully loaded computer (measured).
RUN_TIMEOUT_S: Final = 90.0
VERSION_TIMEOUT_S: Final = 60.0

#: The group whose limits are the plan's own; any other one is a scoped limit.
_PRIMARY_GROUP: Final = "gemini models"
_SESSION_MINUTES: Final = 5 * 60
_WEEKLY_MINUTES: Final = 7 * 24 * 60
#: A reset this far in the past is no reset time (agy prints 1970 for "none").
_PAST_RESET_S: Final = 3600.0

_PERCENT = re.compile(r"^(\d+(?:\.\d+)?)\s*%$")
_VERSION = re.compile(r"\b(\d+)\.(\d+)\.(\d+)\b")

#: Keys and config folders that would change which account or home answers.
_DROP_ENV: Final[frozenset[str]] = frozenset(
    {
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_AISTUDIO_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GEMINI_HOME",
    }
)


# ------------------------------------------------------------------ the table


def parse_table(text: str) -> list[dict[str, Any]]:
    """The rows as ``{group, label, remaining, resets_at}``; other lines are skipped."""
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        fields = [part.strip() for part in line.split("\t")]
        match = _PERCENT.match(fields[2]) if len(fields) >= 4 else None
        if match is None:
            continue
        rows.append(
            {
                "group": fields[0],
                "label": fields[1],
                "remaining": float(match.group(1)),
                "resets_at": fields[3],
            }
        )
    return rows


def _window_minutes(label: str) -> int | None:
    lowered = label.lower()
    if "five hour" in lowered or "5 hour" in lowered:
        return _SESSION_MINUTES
    return _WEEKLY_MINUTES if "weekly" in lowered else None


def _reset_time(raw: str, now: float) -> str | None:
    """The reset time, or ``None`` when it is unreadable or long past."""
    try:
        at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        logger.debug("Antigravity usage: unusable reset time {!r} ({})", raw, exc)
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return raw if at.timestamp() > now - _PAST_RESET_S else None


def _build_window(
    *,
    group: str,
    minutes: int,
    remaining_percent: float,
    resets_at: str | None,
    now: float,
) -> UsageWindow:
    from dodaios.agent_usage import UsageWindow, usage_severity

    percent = round(min(100.0, max(0.0, 100.0 - remaining_percent)), 1)
    weekly = minutes == _WEEKLY_MINUTES
    scope = raw = None
    if group.lower() == _PRIMARY_GROUP:
        kind = "weekly" if weekly else "session"
    elif weekly:
        kind, scope = "weekly_scoped", group
    else:
        kind, raw = "other", f"{group} · 5 h"
    return UsageWindow(
        kind=kind,
        percent=percent,
        severity=usage_severity(percent),
        resets_at=_reset_time(resets_at, now) if resets_at else None,
        window_minutes=minutes,
        scope_label=scope,
        raw_label=raw,
    )


def windows_from_table(text: str, *, now: float | None = None) -> tuple[UsageWindow, ...]:
    """The table as usage windows, in percent *used*. A limit of unknown length is left out."""
    stamp = time.time() if now is None else now
    windows: list[UsageWindow] = []
    for row in parse_table(text):
        minutes = _window_minutes(row["label"])
        if minutes is None:
            continue
        windows.append(
            _build_window(
                group=row["group"],
                minutes=minutes,
                remaining_percent=row["remaining"],
                resets_at=row["resets_at"],
                now=stamp,
            )
        )
    return tuple(windows)


def _json_window_minutes(bucket: dict[str, Any]) -> int | None:
    window = str(bucket.get("window") or "").strip().lower()
    if window in ("5h", "five_hour", "five-hour"):
        return _SESSION_MINUTES
    if window == "weekly":
        return _WEEKLY_MINUTES
    return _window_minutes(str(bucket.get("name") or ""))


def windows_from_json(text: str, *, now: float | None = None) -> tuple[UsageWindow, ...]:
    """Parse ``agy usage --json`` output into usage windows, falling back to its ``response``."""
    raw = text.strip()
    if not raw:
        return ()
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        logger.debug("Antigravity usage: invalid JSON from agy usage --json ({})", exc)
        return ()
    if not isinstance(payload, dict):
        return ()
    stamp = time.time() if now is None else now
    command = payload.get("command")
    data = command.get("data") if isinstance(command, dict) else None
    groups = data.get("groups") if isinstance(data, dict) else None
    windows: list[UsageWindow] = []
    if isinstance(groups, list):
        for group in groups:
            if not isinstance(group, dict):
                continue
            group_name = str(group.get("name") or "").strip()
            buckets = group.get("buckets")
            if not group_name or not isinstance(buckets, list):
                continue
            for bucket in buckets:
                if not isinstance(bucket, dict) or bucket.get("disabled"):
                    continue
                minutes = _json_window_minutes(bucket)
                frac = bucket.get("remaining_fraction")
                if minutes is None or not isinstance(frac, (int, float)) or isinstance(frac, bool):
                    continue
                windows.append(
                    _build_window(
                        group=group_name,
                        minutes=minutes,
                        remaining_percent=float(frac) * 100.0,
                        resets_at=str(bucket.get("reset_time") or "") or None,
                        now=stamp,
                    )
                )
    if windows:
        return tuple(windows)
    response = payload.get("response")
    return windows_from_table(response, now=stamp) if isinstance(response, str) else ()


# ------------------------------------------------------------------- the run


def native_agy() -> str | None:
    """The ``agy`` program itself; a batch wrapper on PATH is never used."""
    from dodaios.google_cli.resolver import _default_agy_path

    installed = _default_agy_path()
    if installed:
        return installed
    for name in ("agy.exe", "agy") if sys.platform == "win32" else ("agy",):
        found = shutil.which(name)
        if found and not found.lower().endswith((".cmd", ".bat", ".ps1")):
            return found
    return None


def _usage_home_root() -> str:
    from dodaios.core.paths import user_data_dir

    # Per user and outside any repository: in a project folder agy looks for
    # that project's own settings (``DATA_DIR`` can lie inside a checkout).
    # Not the assistant's own isolated home either: that one pins a model.
    return str(user_data_dir() / "agy-usage-home")


def _isolated_env(root: str) -> dict[str, str] | None:
    """The child's environment, or ``None`` when no isolated home could be built."""
    from dodaios.google_cli.isolated_home import (
        ensure_isolated_home,
        real_gemini_dir,
        redirect_home_env,
    )

    home = ensure_isolated_home(real_dir=real_gemini_dir(), dest_root=root)
    if home is None:
        return None
    env = {key: value for key, value in os.environ.items() if key.upper() not in _DROP_ENV}
    env["AGY_CLI_HIDE_LOGO"] = "1"
    return redirect_home_env(env, home)


def _run(argv: list[str], *, env: dict[str, str], cwd: str, timeout_s: float) -> str | None:
    """stdout of one contained run, ``None`` on any failure. Nothing it starts outlives it."""
    from dodaios.core.process_tree import kill_with_descendants, make_process_tree

    tree = make_process_tree("antigravity-usage")
    try:
        proc = subprocess.Popen(  # noqa: S603 - fixed arguments, resolved program, no shell
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=cwd,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            # Its own process group on POSIX, so closing the tree ends this
            # run only and never the app's own group.
            start_new_session=os.name != "nt",
        )
    except OSError as exc:
        logger.warning("Antigravity usage: agy did not start: {}", exc)
        tree.close()
        return None
    try:
        tree.assign(proc.pid)
        out, _ = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        logger.warning("Antigravity usage: agy gave no answer within {:.0f} s", timeout_s)
        return None
    finally:
        kill_with_descendants(proc)
        tree.close()
        if proc.stdout is not None:
            proc.stdout.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            logger.warning("Antigravity usage: agy process {} did not end", proc.pid)
    if proc.returncode != 0:
        logger.warning("Antigravity usage: agy exited with code {}", proc.returncode)
        return None
    return out


#: ``(path, mtime, size)`` -> version, so an update is seen and nothing else is asked again.
_versions: dict[tuple[str, int, int], tuple[int, int, int]] = {}


def _version(binary: str, *, env: dict[str, str], cwd: str) -> tuple[int, int, int] | None:
    try:
        stat = Path(binary).stat()
    except OSError as exc:
        logger.debug("Antigravity usage: {} could not be checked: {}", binary, exc)
        return None
    key = (binary, stat.st_mtime_ns, stat.st_size)
    if key not in _versions:
        out = _run([binary, "--version"], env=env, cwd=cwd, timeout_s=VERSION_TIMEOUT_S)
        match = _VERSION.search(out or "")
        if match is None:
            return None
        major, minor, patch = (int(part) for part in match.groups())
        _versions[key] = (major, minor, patch)
    return _versions[key]


def read_windows() -> tuple[tuple[UsageWindow, ...], str]:
    """Ask agy once, blocking: ``(windows, why there are none)``."""
    failed = "Antigravity did not report its limits. Open it once and check the sign-in."
    binary = native_agy()
    if binary is None:
        return (), "Antigravity is not installed."
    root = _usage_home_root()
    work = os.path.join(root, "work")
    env = _isolated_env(root)
    if env is None:
        return (), failed
    try:
        os.makedirs(work, exist_ok=True)
    except OSError as exc:
        logger.warning("Antigravity usage: no working folder: {}", exc)
        return (), failed
    version = _version(binary, env=env, cwd=work)
    if version is None:
        return (), failed
    if version < MIN_VERSION:
        wanted = ".".join(str(part) for part in MIN_VERSION)
        return (), f"Update Antigravity to {wanted} or newer to see its limits."
    if version >= JSON_USAGE_MIN_VERSION:
        out = _run([binary, "usage", "--json"], env=env, cwd=work, timeout_s=RUN_TIMEOUT_S)
        windows = windows_from_json(out or "")
        if windows:
            return windows, ""
    out = _run([binary, "-p", "/usage"], env=env, cwd=work, timeout_s=RUN_TIMEOUT_S)
    windows = windows_from_table(out or "")
    return windows, "" if windows else failed


# --------------------------------------------------------- the shared reading


@dataclass(slots=True)
class _State:
    windows: tuple[UsageWindow, ...] = ()
    as_of: float = 0.0
    error: str = ""
    #: Monotonic clock: when the last run started, and when the next one is due.
    started: float | None = None
    due: float = 0.0
    failures: int = 0
    running: bool = False


_lock = threading.Lock()
_state = _State()


def reset() -> None:
    """Forget every reading (signed out). A run still under way is discarded."""
    global _state
    with _lock:
        _state = _State()


def _refresh(state: _State) -> None:
    windows: tuple[UsageWindow, ...] = ()
    error = "Antigravity's limits could not be read."
    try:
        windows, error = read_windows()
    except Exception as exc:  # noqa: BLE001  # broad-except: top of the thread; a crash would leave it 'running' forever
        logger.warning("Antigravity usage: {}: {}", type(exc).__name__, exc)
    with _lock:
        if windows:
            state.windows, state.as_of, state.failures = windows, time.time(), 0
            pause = SUCCESS_TTL_S
        else:
            pause = FAILURE_BACKOFF_S[min(state.failures, len(FAILURE_BACKOFF_S) - 1)]
            state.failures += 1
        state.error = error
        state.due = time.monotonic() + pause
        state.running = False


def reading(*, refresh: bool = False) -> AccountUsage | None:
    """The last known limits, at once; ``None`` while the first run is under way.

    Starts a background run when one is due. ``refresh`` (the panel's button)
    asks earlier, but never more often than every :data:`FORCED_GAP_S`.
    """
    from dodaios.agent_usage import AccountUsage

    with _lock:
        state = _state
        now = time.monotonic()
        rested = state.started is None or now - state.started >= FORCED_GAP_S
        if not state.running and rested and (refresh or now >= state.due):
            state.running, state.started = True, now
            threading.Thread(
                target=_refresh, args=(state,), name="antigravity-usage", daemon=True
            ).start()
        windows, as_of, error, running = state.windows, state.as_of, state.error, state.running
    age = time.time() - as_of
    if windows and age <= MAX_AGE_S:
        # Older than one round means the last run failed: say when it was true.
        source = "live" if age <= SUCCESS_TTL_S + RUN_TIMEOUT_S else "cached"
        return AccountUsage(
            ACCOUNT_ID, PLATFORM, "ok", windows=windows, source=source, as_of=as_of
        )
    if error:
        return AccountUsage(ACCOUNT_ID, PLATFORM, "unavailable", message=error)
    if running:
        return None
    return AccountUsage(
        ACCOUNT_ID, PLATFORM, "unavailable", message="Antigravity's limits are out of date."
    )


def seat() -> AccountSnapshot | None:
    """The read-only Antigravity row, or ``None`` when agy is missing or signed out.

    Starts no process. It names no address: the one in ``google_accounts.json``
    belongs to the Gemini CLI, and a wrong address is worse than none.
    """
    from dodaios.agent_accounts import AccountSnapshot, AgentAccount
    from dodaios.core.path_augment import ensure_cli_paths
    from dodaios.google_cli.auth_service import _gemini_home, agy_login_present

    ensure_cli_paths()
    if native_agy() is None or not agy_login_present():
        reset()
        return None
    return AccountSnapshot(
        account=AgentAccount(
            id=ACCOUNT_ID,
            platform=PLATFORM,
            label="Google",
            config_dir=_gemini_home(),
            builtin=True,
        ),
        connected=True,
        mode="subscription",
        message="Signed in to Antigravity.",
    )
