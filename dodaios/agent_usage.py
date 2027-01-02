"""How much of each connected subscription is already spent.

A user who holds several seats of the same coding CLI
(:mod:`dodaios.agent_accounts`) can switch which one the next terminal opens
against — but until now the one number that decides WHICH seat to pick was
invisible here. The plan limits (Claude's rolling 5-hour window and its 7-day
window, Codex's weekly window) were only ever readable by starting the CLI and
typing its own status command, once per seat, in a pane that then had to be
thrown away. This module answers the same question for every registered seat at
once, without opening anything.

**Per account, never "this machine".** The reader is handed ONE account
directory and reports on exactly that login, the same narrow question
:func:`dodaios.agent_accounts.describe` asks. A cross-directory search would be
actively misleading here: it would paint one seat's remaining budget onto a
neighbouring row, and the whole point of the feature is deciding between rows.

**Live first, cached second, and it always says which.** Both CLIs cache their
last known limits on disk, and that cache is genuinely useful — it survives an
expired token and needs no network. It is also, for an idle seat, arbitrarily
old: a weekly window that reads 40% may have been written four days ago. So a
reading carries its ``source`` and its ``as_of``, and the UI states them.
Presenting a stale number as a live one is the single worst outcome here,
because it is the number the user is about to make a decision on.

**Nothing is ever spawned and no token ever leaves.** Usage is one small HTTPS
GET against the provider the account is already signed in to, plus a few file
reads. The bearer is read from the account's own credential file, used for that
one request, and never returned, never logged, never written anywhere.

Cross-platform by construction: ``pathlib`` throughout, no OS branch, and every
failure path — no network, no login, an unknown CLI, a provider that changed its
payload — degrades to an honest "not available" with a reason rather than to a
confident wrong percentage.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.agent_accounts import AgentAccount
from dodaios.core.http_pool import SyncHttpClientPool
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

#: How long a reading is reused before the provider is asked again. The panel
#: polls, several seats are read at once, and a plan percentage simply does not
#: move fast enough to justify a request per render. Deliberately short enough
#: that a user watching a running agent still sees the number climb.
USAGE_TTL_S: float = 60.0

#: One provider request must never hold the panel. Six seconds is far past a
#: healthy response and far short of the point where the user assumes a hang;
#: a timeout degrades to the on-disk snapshot, which is the whole reason it
#: exists.
HTTP_TIMEOUT_S: float = 6.0

#: Newest session transcripts scanned when Codex has no live answer. A busy
#: CODEX_HOME holds thousands; the limits in all but the newest few are strictly
#: older, so scanning further is pure I/O for a worse number.
MAX_ROLLOUT_FILES: int = 12

#: Bytes read from the END of a transcript. The rate-limit record is written on
#: every turn, so the last one is always near the tail — reading a 200 MB
#: transcript to find a line 300 bytes from its end is how a "cheap" status read
#: becomes a disk stall.
ROLLOUT_TAIL_BYTES: int = 512 * 1024

#: Where a percentage stops being routine. Shared by every provider so two rows
#: at the same percentage can never be coloured differently — Claude states its
#: own severity, Codex states none, and inventing a second scale for the second
#: provider is how that inconsistency would arrive.
WARNING_PERCENT: float = 80.0
CRITICAL_PERCENT: float = 95.0

#: Windows shorter than this count as the rolling "session" limit rather than a
#: weekly one. Claude's is 5 hours, Codex's short window is 5 hours; anything up
#: to a day is unambiguously the short one.
SESSION_WINDOW_MAX_MINUTES: int = 24 * 60

#: A 7-day window, in minutes. Codex reports windows numerically, so this is
#: what "weekly" is compared against, with a day of slack either side.
WEEKLY_WINDOW_MINUTES: int = 7 * 24 * 60

#: A 30-day window, in minutes. Measured, not assumed: a ChatGPT seat on this
#: machine reports a 43200-minute window, and without a name for it the panel
#: would have labelled a real monthly budget "other".
MONTHLY_WINDOW_MINUTES: int = 30 * 24 * 60


class _Cache:
    """TTL cache of readings, keyed by account id and its directory.

    The directory is part of the key on purpose: an account that is deleted and
    re-added under the same label gets a new directory, and serving the previous
    one's percentages for a minute would be a wrong answer that looks right.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str], tuple[float, AccountUsage]] = {}

    def get(self, account: AgentAccount, ttl: float) -> AccountUsage | None:
        key = (account.id, os.path.normcase(str(account.config_dir)))
        with self._lock:
            hit = self._entries.get(key)
        if hit is None:
            return None
        stored_at, usage = hit
        return usage if (time.time() - stored_at) < ttl else None

    def put(self, account: AgentAccount, usage: AccountUsage) -> None:
        key = (account.id, os.path.normcase(str(account.config_dir)))
        with self._lock:
            self._entries[key] = (time.time(), usage)

    def drop(self, account_id: str) -> None:
        """Forget one account's reading, so the next read sees news at once."""
        with self._lock:
            for key in [k for k in self._entries if k[0] == account_id]:
                del self._entries[key]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


@dataclass(frozen=True, slots=True)
class UsageWindow:
    """One plan limit, normalised across providers.

    ``kind`` is the vocabulary the UI translates against and is deliberately
    small and closed: ``session`` (the rolling short window), ``weekly``,
    ``weekly_scoped`` (a weekly budget restricted to one model or surface), and
    ``other`` for anything a provider adds that this build has no name for. An
    unrecognised limit is still SHOWN — with its provider label — because a
    limit the user is being throttled by must never be the one the panel hides.
    """

    kind: str
    percent: float
    severity: str  # "normal" | "warning" | "critical"
    #: ISO-8601 UTC. Providers disagree (Claude sends a timestamp, Codex an
    #: epoch), so both are converted here rather than in the browser.
    resets_at: str | None = None
    #: Length of the window, when the provider states it. Lets the UI write
    #: "5 h" without inferring it from the kind.
    window_minutes: int | None = None
    #: What the budget is restricted to, e.g. a model name. Only ever set for
    #: ``weekly_scoped``; the UI appends it to the translated label.
    scope_label: str | None = None
    #: The provider's own wording, kept for ``other`` kinds where this build has
    #: no translation to offer.
    raw_label: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "percent": self.percent,
            "severity": self.severity,
            "resets_at": self.resets_at,
            "window_minutes": self.window_minutes,
            "scope_label": self.scope_label,
            "raw_label": self.raw_label,
        }


@dataclass(frozen=True, slots=True)
class AccountUsage:
    """Everything the panel needs to draw one account's remaining budget.

    ``status`` separates the four outcomes that must not look alike:
    ``ok`` (windows carry real numbers), ``signed_out`` (nothing to measure —
    the row already says so), ``unsupported`` (this CLI publishes no usage this
    build can read) and ``unavailable`` (it should have worked and did not,
    with ``message`` naming why).
    """

    account_id: str
    platform: str
    status: str
    windows: tuple[UsageWindow, ...] = ()
    #: "live" | "cached" — which of the two paths produced these numbers.
    source: str = "live"
    #: Epoch seconds the numbers were true at. For a cached reading this is the
    #: provider's own timestamp, which is the entire reason it is reported.
    as_of: float | None = None
    message: str = ""
    #: Display-only plan name, e.g. "Ultra". Never used for a decision.
    plan: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "platform": self.platform,
            "status": self.status,
            "windows": [w.to_dict() for w in self.windows],
            "source": self.source,
            "as_of": self.as_of,
            "message": self.message,
            "plan": self.plan,
        }


_CACHE = _Cache()
_HTTP_POOL = SyncHttpClientPool(timeout_s=HTTP_TIMEOUT_S)


# ------------------------------------------------------------------ helpers


def clear_cache() -> None:
    """Drop every cached reading, host cooldown and remembered Claude reading."""
    _CACHE.clear()
    _UNREACHABLE_UNTIL.clear()
    _RATE_LIMITED_UNTIL.clear()
    with _REMEMBERED_LOCK:
        _REMEMBERED.clear()
        _REMEMBERED_LOADED[0] = False


def usage_severity(percent: float) -> str:
    """One scale for every provider — see :data:`WARNING_PERCENT`."""
    if percent >= CRITICAL_PERCENT:
        return "critical"
    if percent >= WARNING_PERCENT:
        return "warning"
    return "normal"


def _clamp_percent(value: Any) -> float | None:
    """A usable 0-100 percentage, or ``None`` for anything that is not one.

    Clamped rather than rejected at the top end: a provider that reports 103%
    for an over-consumed window means "full", and refusing to draw that bar
    would hide the one state the user most needs to see.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):  # NaN / inf
        return None
    return max(0.0, min(100.0, number))


def _iso_from_epoch(value: Any) -> str | None:
    """Codex's epoch-seconds reset time as ISO-8601 UTC."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value <= 0:
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=UTC).isoformat()
    except (OSError, OverflowError, ValueError) as exc:
        # A nonsense timestamp costs the countdown, never the percentage.
        logger.debug("Agent usage: unusable reset epoch {!r} ({})", value, exc)
        return None


def _iso_or_none(value: Any) -> str | None:
    """Claude's already-ISO reset time, validated rather than trusted."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        logger.debug("Agent usage: unusable reset timestamp {!r} ({})", text, exc)
        return None
    return text


def _kind_for_window(window_minutes: int | None) -> str:
    """Name a provider's numeric window in the shared vocabulary."""
    if window_minutes is None or window_minutes <= 0:
        return "other"
    if window_minutes <= SESSION_WINDOW_MAX_MINUTES:
        return "session"
    if abs(window_minutes - WEEKLY_WINDOW_MINUTES) <= 24 * 60:
        return "weekly"
    if abs(window_minutes - MONTHLY_WINDOW_MINUTES) <= 3 * 24 * 60:
        return "monthly"
    return "other"


#: How long a host that could not be REACHED at all is left alone.
#:
#: Only unreachability triggers it, never an HTTP error. The distinction is the
#: whole value: an offline machine pays the full timeout on every poll — six
#: seconds a minute, per seat, forever — while a 403 answers instantly and
#: costs nothing worth avoiding. Cooling down on status codes as well would
#: keep a seat on cached numbers for minutes after a one-off server hiccup, and
#: freshness is what this feature is for.
_UNREACHABLE_COOLDOWN_S: float = 180.0

#: ``{url: epoch until which it is not worth trying}``. Process-local and
#: deliberately unsynchronised: a duplicate probe during a race costs one
#: request, and a lock here would serialise every seat's read.
_UNREACHABLE_UNTIL: dict[str, float] = {}

#: How long one login is left alone after the provider answered 429, when it
#: names no longer wait itself. Anthropic's usage endpoint rate-limits per
#: login, and asking again every minute keeps a seat limited for good — the
#: meter then shows the remembered reading, labelled with its age.
_RATE_LIMIT_BACKOFF_S: float = 300.0

#: ``{(url, login fingerprint): epoch until which that login is not asked}``.
#: The fingerprint is a short hash of the Authorization header, kept in memory
#: only, so one rate-limited seat never silences its neighbours.
_RATE_LIMITED_UNTIL: dict[tuple[str, str], float] = {}


def _login_key(url: str, headers: dict[str, str]) -> tuple[str, str]:
    auth = headers.get("Authorization", "")
    return url, hashlib.sha256(auth.encode("utf-8")).hexdigest()[:16] if auth else ""


def _retry_after_s(value: str | None) -> float:
    try:
        return max(0.0, float(value)) if value else 0.0
    except ValueError:  # an HTTP-date Retry-After: the fixed back-off applies
        return 0.0


def _http_send(
    url: str,
    *,
    headers: dict[str, str],
    data: bytes | None = None,
    content_type: str | None = None,
) -> Any | None:
    """One short request's response, or ``None`` for every failure. Never raises.

    The import is local because this module is reached from status paths that
    must stay cheap on a host with no network at all; ``httpx`` is a real
    dependency, but paying its import to read a cached percentage is waste.
    """
    blocked_until = _UNREACHABLE_UNTIL.get(url)
    if blocked_until is not None and time.time() < blocked_until:
        return None
    login = _login_key(url, headers)
    if time.time() < _RATE_LIMITED_UNTIL.get(login, 0.0):
        return None
    request_headers = dict(headers)
    if content_type is not None:
        request_headers["Content-Type"] = content_type
    try:
        client = _HTTP_POOL.client()
        if data is None:
            response = client.get(url, headers=request_headers, timeout=HTTP_TIMEOUT_S)
        else:
            response = client.post(
                url, headers=request_headers, content=data, timeout=HTTP_TIMEOUT_S
            )
    except Exception as exc:  # noqa: BLE001 - every transport failure is "no live answer"
        _UNREACHABLE_UNTIL[url] = time.time() + _UNREACHABLE_COOLDOWN_S
        logger.debug("Agent usage: {} could not be reached ({})", url, type(exc).__name__)
        return None
    _UNREACHABLE_UNTIL.pop(url, None)
    if response.status_code == 429:
        wait = max(_RATE_LIMIT_BACKOFF_S, _retry_after_s(response.headers.get("retry-after")))
        _RATE_LIMITED_UNTIL[login] = time.time() + wait
        logger.debug("Agent usage: {} rate-limited this login; next try in {:.0f} s", url, wait)
        return None
    _RATE_LIMITED_UNTIL.pop(login, None)
    if response.status_code != 200:
        logger.debug("Agent usage: {} answered {}", url, response.status_code)
        return None
    return response


def _http_get_json(url: str, headers: dict[str, str]) -> Any | None:
    """One short GET as JSON, or ``None``. Never raises, never logs a token."""
    response = _http_send(url, headers=headers)
    if response is None:
        return None
    try:
        return response.json()
    except ValueError as exc:
        logger.debug("Agent usage: {} did not answer with JSON ({})", url, exc)
        return None


def _http_post_bytes(
    url: str, body: bytes, *, headers: dict[str, str], content_type: str
) -> bytes | None:
    """One short POST's raw body, or ``None``. Same failure contract as the GET."""
    response = _http_send(url, headers=headers, data=body, content_type=content_type)
    return None if response is None else response.content


def _read_json_file(path: Path) -> Any | None:
    """A JSON file as plain Python values, or ``None`` when it is not usable."""
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError:
        # Absent is the normal state for a seat that has never been used.
        return None
    try:
        return json.loads(raw)
    except ValueError as exc:
        logger.debug("Agent usage: {} is not valid JSON ({})", path.name, exc)
        return None


# ------------------------------------------------------------------- claude


#: The endpoint Claude Code itself reads its usage from. An OAuth bearer is the
#: only credential it accepts, which is exactly what a signed-in seat holds.
#: ``cedar_ember=1`` is the read the CLI makes for its reset menu: the same
#: usage answer plus the seat's banked resets, so one request carries both
#: and the per-login rate limit is not spent twice. ``skip_spend=1`` leaves out
#: the extra-usage billing block nothing here shows.
_CLAUDE_USAGE_URL = "https://api.anthropic.com/api/oauth/usage?cedar_ember=1&skip_spend=1"
_CLAUDE_PLAIN_USAGE_URL = "https://api.anthropic.com/api/oauth/usage"

#: Required by the OAuth surface; without it the bearer is rejected as if it
#: were an API key.
_CLAUDE_OAUTH_BETA = "oauth-2025-04-20"

#: Rate-limit tiers as the account file spells them, mapped to what the plan is
#: called on the invoice. Unknown tiers fall through to a tidied version of the
#: raw string rather than to nothing — a new plan name must still show up.
#: Since 2026-10-30 Anthropic sells the former "Max 20x" as "Ultra" and the
#: former "Max 5x" as "Max"; the account file still carries the old tier keys.
_CLAUDE_PLAN_NAMES: dict[str, str] = {
    "default_claude_max_20x": "Ultra",
    "default_claude_max_5x": "Max",
    "default_claude_ultra": "Ultra",
    "default_claude_max": "Max",
    "default_claude_pro": "Pro",
    "default_claude_team": "Team",
    "default_claude_enterprise": "Enterprise",
}

#: How long each Claude window is. The endpoint states the reset time but not
#: the length, and the UI needs the length to write "5 h" beside the bar.
_CLAUDE_WINDOW_MINUTES: dict[str, int] = {
    "session": 5 * 60,
    "weekly": WEEKLY_WINDOW_MINUTES,
    "weekly_scoped": WEEKLY_WINDOW_MINUTES,
}

#: The named per-window fields, in display order, used only when the payload
#: carries no ``limits`` array. Older builds of the endpoint answered with these
#: alone, and a seat on one must still show its two headline numbers.
_CLAUDE_LEGACY_WINDOWS: tuple[tuple[str, str, int | None], ...] = (
    ("five_hour", "session", 5 * 60),
    ("seven_day", "weekly", WEEKLY_WINDOW_MINUTES),
)


def _claude_plan_name(claude_json: Any) -> str | None:
    account = claude_json.get("oauthAccount") if isinstance(claude_json, dict) else None
    tier = account.get("organizationRateLimitTier") if isinstance(account, dict) else None
    if not isinstance(tier, str) or not tier.strip():
        return None
    known = _CLAUDE_PLAN_NAMES.get(tier.strip())
    if known:
        return known
    # An unmapped tier is still worth showing; strip the prefix every tier
    # carries so a new one reads as "Max 50x" rather than as a database key.
    cleaned = tier.strip().removeprefix("default_claude_").replace("_", " ").strip()
    return cleaned.title() if cleaned else None


def _claude_scope_label(scope: Any) -> str | None:
    """What a scoped weekly budget is restricted to, e.g. the model name."""
    if not isinstance(scope, dict):
        return None
    model = scope.get("model")
    if isinstance(model, dict):
        name = model.get("display_name") or model.get("id")
        if isinstance(name, str) and name.strip():
            return name.strip()
    surface = scope.get("surface")
    if isinstance(surface, str) and surface.strip():
        return surface.strip()
    return None


def _claude_windows(utilization: Any) -> tuple[UsageWindow, ...]:
    """Normalise one Anthropic usage payload into windows.

    Reads the ``limits`` array when it is there and the named fields when it is
    not. The array is preferred because it is self-describing: it carries the
    per-model weekly budgets that have no named field at all, so a seat
    throttled on one model while its overall week sits at 40% shows BOTH, which
    is the difference between "you have plenty left" and the truth.
    """
    if not isinstance(utilization, dict):
        return ()

    entries = utilization.get("limits")
    windows: list[UsageWindow] = []
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            percent = _clamp_percent(entry.get("percent"))
            if percent is None:
                continue
            group = entry.get("group")
            kind_raw = entry.get("kind")
            scope_label = _claude_scope_label(entry.get("scope"))
            if kind_raw == "session" or group == "session":
                kind = "session"
            elif scope_label:
                kind = "weekly_scoped"
            elif group == "weekly":
                kind = "weekly"
            else:
                kind = "other"
            severity = entry.get("severity")
            windows.append(
                UsageWindow(
                    kind=kind,
                    percent=percent,
                    # The provider's own severity wins where it is stated: it
                    # knows about grace periods and soft caps that a bare
                    # percentage does not express.
                    severity=(
                        severity
                        if severity in ("normal", "warning", "critical")
                        else usage_severity(percent)
                    ),
                    resets_at=_iso_or_none(entry.get("resets_at")),
                    window_minutes=_CLAUDE_WINDOW_MINUTES.get(kind),
                    scope_label=scope_label,
                    raw_label=kind_raw if isinstance(kind_raw, str) else None,
                )
            )
    if windows:
        return tuple(windows)

    for field, kind, window_minutes in _CLAUDE_LEGACY_WINDOWS:
        block = utilization.get(field)
        if not isinstance(block, dict):
            continue
        percent = _clamp_percent(block.get("utilization"))
        if percent is None:
            continue
        windows.append(
            UsageWindow(
                kind=kind,
                percent=percent,
                severity=usage_severity(percent),
                resets_at=_iso_or_none(block.get("resets_at")),
                window_minutes=window_minutes,
            )
        )
    return tuple(windows)


# ------------------------------------------------------- claude, remembered
#
# Anthropic's usage endpoint rate-limits per login, and Claude Code no longer
# writes its last reading to disk. Without a memory of its own the meter of
# the seat the user is working on goes blank exactly when they look at it. So
# every reading this module gets for a Claude seat is remembered: a live
# answer of the endpoint, and what the CLI itself reports in its stream during
# a turn (``rate_limit_event``, from the provider's response headers). When no
# live answer comes, the remembered one is shown, marked ``cached`` with its
# time, and a window whose reset time has passed is dropped rather than shown
# at a percentage that is no longer true.

#: Readings older than this are not worth showing: every Claude window has
#: reset by then.
_REMEMBER_MAX_AGE_S: float = 8 * 24 * 3600.0

_REMEMBERED_LOCK = threading.Lock()
#: ``{account id: {"as_of": epoch, "windows": [UsageWindow.to_dict(), ...]}}``
_REMEMBERED: dict[str, dict[str, Any]] = {}
#: Whether the file was read in this process; a list so it mutates in place.
_REMEMBERED_LOADED: list[bool] = [False]

#: Stream windows that are no limit of the plan: the week counted together
#: with extra usage (Claude Code's own status line calls it "7d_oi") and the
#: extra-usage credit. The plan's real week arrives as ``seven_day``.
_CLAUDE_STREAM_SKIPPED: frozenset[str] = frozenset({"seven_day_overage_included", "overage"})

#: The stream's names for Claude's windows: (kind, scope label).
_CLAUDE_STREAM_WINDOWS: dict[str, tuple[str, str | None]] = {
    "five_hour": ("session", None),
    "seven_day": ("weekly", None),
    "seven_day_opus": ("weekly_scoped", "Opus"),
    "seven_day_sonnet": ("weekly_scoped", "Sonnet"),
}


def _remembered_path() -> Path:
    from dodaios.core.paths import user_data_dir

    return user_data_dir() / "agent_usage" / "claude_remembered.json"


def _load_remembered() -> None:
    """Fill the store from disk once per process. Caller holds the lock."""
    if _REMEMBERED_LOADED[0]:
        return
    _REMEMBERED_LOADED[0] = True
    raw = _read_json_file(_remembered_path())
    if isinstance(raw, dict):
        for account_id, entry in raw.items():
            if isinstance(account_id, str) and isinstance(entry, dict):
                _REMEMBERED.setdefault(account_id, entry)


#: Serialises saves, so an older state never lands after a newer one.
_SAVE_LOCK = threading.Lock()


def _save_remembered() -> None:
    """Write the store as it is NOW: the last save always carries the newest state."""
    with _SAVE_LOCK:
        with _REMEMBERED_LOCK:
            snapshot = dict(_REMEMBERED)
        _write_remembered(snapshot)


def _write_remembered(snapshot: dict[str, dict[str, Any]]) -> None:
    path = _remembered_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(snapshot), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        logger.debug("Agent usage: remembered readings not saved ({})", type(exc).__name__)


def _window_key(window: UsageWindow) -> tuple[str, str]:
    """One key per limit, whichever source named it.

    The endpoint calls the overall week ``weekly_all`` and the stream calls it
    ``seven_day``; both are the same limit, so the provider's raw name only
    tells two windows apart when nothing else does (an unrecognised one).
    """
    if window.kind == "other":
        return window.kind, window.raw_label or ""
    return window.kind, window.scope_label or ""


def _window_from_dict(raw: Any) -> UsageWindow | None:
    if not isinstance(raw, dict):
        return None
    percent = _clamp_percent(raw.get("percent"))
    kind = raw.get("kind")
    if percent is None or not isinstance(kind, str):
        return None
    minutes = raw.get("window_minutes")
    scope = raw.get("scope_label")
    label = raw.get("raw_label")
    return UsageWindow(
        kind=kind,
        percent=percent,
        severity=str(raw.get("severity") or usage_severity(percent)),
        resets_at=_iso_or_none(raw.get("resets_at")),
        window_minutes=minutes if isinstance(minutes, int) else None,
        scope_label=scope if isinstance(scope, str) else None,
        raw_label=label if isinstance(label, str) else None,
    )


def _remember(
    account_id: str, windows: tuple[UsageWindow, ...], as_of: float, *, complete: bool = False
) -> None:
    """Keep *windows* for the seat, merged over what it already had.

    A stream event names one or two windows; the others the seat had stay, so
    a turn that reports the week never wipes the session window read earlier.
    A *complete* reading (the usage endpoint lists every limit the plan has)
    replaces them instead: a limit the plan no longer has must not linger.
    Saved at once from a worker thread, and off the event loop from the
    stream pump.
    """
    if not windows:
        return
    with _REMEMBERED_LOCK:
        _load_remembered()
        entry = _REMEMBERED.get(account_id) or {}
        known: dict[tuple[str, str], UsageWindow] = {}
        for old in (_window_from_dict(d) for d in entry.get("windows") or []):
            if old is not None and not complete and not _skipped(old):
                known[_window_key(old)] = old
        for window in windows:
            known[_window_key(window)] = window
        _REMEMBERED[account_id] = {
            **entry,
            "as_of": max(float(entry.get("as_of") or 0.0), as_of),
            "windows": [w.to_dict() for w in known.values()],
        }
    _persist_remembered()


def _persist_remembered() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # A worker thread (the usage read): write right here.
        _save_remembered()
        return
    # The stream pump, on the event loop: never block it on a file write.
    threading.Thread(target=_save_remembered, name="agent-usage-save", daemon=True).start()


# --------------------------------------------------- claude, banked resets
#
# Claude plans can hold resets: a grant refills a limit early, some only once
# that limit is reached. The usage endpoint names them ``cedar_ember`` (the
# kept resets, in grants) and ``juniper_tide`` (the weekly reset offer). They
# are read from the same answer as the usage and remembered beside it, so the
# panel still shows them while the endpoint rate-limits the login. Nothing
# here ever spends one.

#: The limit kinds a grant names (``clears``).
_CLAUDE_RESET_LIMITS = frozenset({"session", "weekly", "weekly_scoped", "full"})


def _iso_text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _claude_reset_limits(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, str) and item in _CLAUDE_RESET_LIMITS]


def _claude_grant(raw: Any) -> dict[str, Any] | None:
    """One banked grant, or ``None`` when it lacks an id or a count."""
    if not isinstance(raw, dict):
        return None
    grant_id = raw.get("id")
    left = raw.get("resets_left")
    if not isinstance(grant_id, str) or not grant_id:
        return None
    if isinstance(left, bool) or not isinstance(left, int) or left < 0:
        return None
    total = raw.get("resets_total")
    label = raw.get("label")
    kind = raw.get("type")
    reason = raw.get("unavailable_reason")
    return {
        "id": grant_id,
        "label": label.strip() if isinstance(label, str) and label.strip() else None,
        "resets_left": left,
        "resets_total": total
        if isinstance(total, int) and not isinstance(total, bool) and total >= left
        else left,
        "starts_at": _iso_text(raw.get("starts_at")),
        "ends_at": _iso_text(raw.get("ends_at")),
        "clears": _claude_reset_limits(raw.get("clears")),
        "paused": raw.get("paused") is True,
        "usable_now": raw.get("usable_now") is True,
        "use_requires_limit": raw.get("use_requires_limit") is not False,
        "type": kind if kind in ("session", "weekly", "full") else None,
        "unavailable_reason": reason if isinstance(reason, str) else None,
    }


def _claude_resets(payload: Any) -> dict[str, Any] | None:
    """The banked resets in one usage answer, or ``None`` when it names none.

    ``eligible`` false keeps its reason: ``surface`` means the provider does
    not show the resets to this kind of client, which is not the same as a
    plan without resets.
    """
    if not isinstance(payload, dict):
        return None
    kept = payload.get("cedar_ember")
    weekly = payload.get("juniper_tide")
    if not isinstance(kept, dict) and not isinstance(weekly, dict):
        return None
    result: dict[str, Any] = {"eligible": False, "ineligible_reason": None, "grants": []}
    if isinstance(kept, dict):
        result["eligible"] = kept.get("eligible") is True
        reason = kept.get("ineligible_reason")
        result["ineligible_reason"] = reason if isinstance(reason, str) else None
        result["at_limit"] = kept.get("at_limit") is True
        result["cooldown_until"] = _iso_text(kept.get("cooldown_until"))
        grants = kept.get("grants")
        if result["eligible"] and isinstance(grants, list):
            result["grants"] = [g for g in (_claude_grant(raw) for raw in grants) if g]
    if isinstance(weekly, dict) and weekly.get("eligible") is True:
        per_week = weekly.get("resets_per_week")
        result["weekly"] = {
            "available": weekly.get("available") is True,
            "resets_per_week": per_week
            if isinstance(per_week, int) and not isinstance(per_week, bool) and per_week > 0
            else 1,
            "next_available_at": _iso_text(weekly.get("next_available_at")),
        }
    return result


def _remember_resets(account_id: str, resets: dict[str, Any], as_of: float) -> None:
    with _REMEMBERED_LOCK:
        _load_remembered()
        entry = dict(_REMEMBERED.get(account_id) or {})
        entry["resets"] = {**resets, "as_of": as_of}
        _REMEMBERED[account_id] = entry
    _persist_remembered()


def claude_resets(account_id: str) -> dict[str, Any] | None:
    """The seat's banked Claude resets as last read, with ``as_of``; ``None`` = never read.

    Read the seat's usage first (:func:`read_usage`): that request is the one
    that carries them.
    """
    with _REMEMBERED_LOCK:
        _load_remembered()
        entry = _REMEMBERED.get(account_id) or {}
        resets = entry.get("resets")
    if not isinstance(resets, dict):
        return None
    if time.time() - float(resets.get("as_of") or 0.0) > _REMEMBER_MAX_AGE_S:
        return None
    return dict(resets)


def _skipped(window: UsageWindow) -> bool:
    """A remembered stream window that is no limit of the plan (see ``_CLAUDE_STREAM_SKIPPED``)."""
    return window.kind == "other" and (window.raw_label or "") in _CLAUDE_STREAM_SKIPPED


def epoch_of_iso(value: str | None) -> float | None:
    """The moment an ISO time in a usage reading names, in seconds; ``None`` without one."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:  # an unreadable reset time keeps the window shown
        return None


def _remembered_usage(account: AgentAccount, plan: str | None) -> AccountUsage | None:
    """The seat's remembered reading, minus windows that have reset since."""
    with _REMEMBERED_LOCK:
        _load_remembered()
        entry = _REMEMBERED.get(account.id)
    if not entry:
        return None
    as_of = float(entry.get("as_of") or 0.0)
    now = time.time()
    if now - as_of > _REMEMBER_MAX_AGE_S:
        return None
    # Keyed, so a file written before the key was fixed shows each limit once.
    by_key: dict[tuple[str, str], UsageWindow] = {}
    for window in (_window_from_dict(d) for d in entry.get("windows") or []):
        if window is None or _skipped(window):
            continue
        resets = epoch_of_iso(window.resets_at)
        if resets is not None and resets <= now:
            continue
        by_key[_window_key(window)] = window
    windows = list(by_key.values())
    if not windows:
        return None
    return AccountUsage(
        account_id=account.id,
        platform=account.platform,
        status="ok",
        windows=tuple(windows),
        source="cached",
        as_of=as_of,
        plan=plan,
    )


def _claude_stream_windows(info: Any) -> tuple[UsageWindow, ...]:
    """The windows one ``rate_limit_event`` carries, as percentages.

    The stream states utilisation as a fraction (0.16 = 16 %), per window under
    ``unifiedWindows``, and sometimes once more at the top level for the window
    the event is about. A window without a utilisation is skipped: a status of
    "allowed" alone is no number.
    """
    if not isinstance(info, dict):
        return ()
    blocks: dict[str, dict[str, Any]] = {}
    unified = info.get("unifiedWindows")
    if isinstance(unified, dict):
        for name, block in unified.items():
            if isinstance(name, str) and isinstance(block, dict):
                blocks[name] = block
    top = info.get("rateLimitType")
    if isinstance(top, str) and top not in blocks and info.get("utilization") is not None:
        blocks[top] = {"utilization": info.get("utilization"), "resetsAt": info.get("resetsAt")}
    windows: list[UsageWindow] = []
    for name, block in blocks.items():
        if name in _CLAUDE_STREAM_SKIPPED:
            continue
        fraction = block.get("utilization")
        if isinstance(fraction, bool) or not isinstance(fraction, (int, float)):
            continue
        percent = _clamp_percent(float(fraction) * 100.0)
        if percent is None:
            continue
        kind, scope = _CLAUDE_STREAM_WINDOWS.get(name, ("other", None))
        windows.append(
            UsageWindow(
                kind=kind,
                percent=round(percent, 1),
                severity=usage_severity(percent),
                resets_at=_iso_from_epoch(block.get("resetsAt")),
                window_minutes=_CLAUDE_WINDOW_MINUTES.get(kind),
                scope_label=scope,
                raw_label=name if kind == "other" else None,
            )
        )
    return tuple(windows)


def note_claude_rate_limit(config_dir: str, info: Any) -> None:
    """Remember what a Claude turn's stream said about its seat's limits.

    *config_dir* is the turn's ``CLAUDE_CONFIG_DIR`` ("" = the CLI's own
    directory, the built-in seat). Never raises: this runs inside a turn.
    """
    try:
        windows = _claude_stream_windows(info)
        if not windows:
            return
        from dodaios import agent_accounts

        native = agent_accounts.native_dir("claude")
        wanted = Path(config_dir).expanduser() if config_dir else native
        wanted_key = os.path.normcase(os.path.abspath(wanted))
        for account in agent_accounts.list_accounts("claude"):
            if os.path.normcase(os.path.abspath(account.config_dir)) == wanted_key:
                _remember(account.id, windows, time.time())
                _CACHE.drop(account.id)
                return
    except Exception as exc:  # noqa: BLE001 - a meter must never break a turn
        logger.debug("Agent usage: stream limits not remembered ({})", type(exc).__name__)


def _claude_keychain_bearer(config_dir: Path) -> str | None:
    """Seam for tests: the seat's bearer from the macOS Keychain."""
    from dodaios.claude_credentials import keychain_bearer

    return keychain_bearer(config_dir)


def _claude_account_file(config_dir: Path) -> Path:
    """The seat's account file: for ``~/.claude`` the fresher of the two candidates."""
    from dodaios.claude_auth import claude_account_file

    return claude_account_file(config_dir)


def claude_extra_enabled(home: Path) -> bool:
    """Only live, affirmative credit eligibility permits an extra usage offer."""
    from dodaios.claude_credentials import claude_login_in

    login = claude_login_in(home)
    if login.status != "valid":
        return False
    bearer = login.access_token or _claude_keychain_bearer(home)
    if not bearer:
        return False
    payload = _http_get_json(
        _CLAUDE_PLAIN_USAGE_URL,
        {
            "Authorization": f"Bearer {bearer}",
            "anthropic-beta": _CLAUDE_OAUTH_BETA,
            "Accept": "application/json",
        },
    )
    extra = payload.get("extra_usage") if isinstance(payload, dict) else None
    if not isinstance(extra, dict) or extra.get("is_enabled") is not True:
        return False
    limit, used = extra.get("monthly_limit"), extra.get("used_credits")
    return limit is None or (isinstance(used, (int, float)) and used < limit)


def _claude_usage(account: AgentAccount) -> AccountUsage:
    """Usage for ONE Claude seat: the live endpoint, else its own disk cache."""
    from dodaios.claude_credentials import claude_login_in

    claude_json = _read_json_file(_claude_account_file(account.config_dir))
    plan = _claude_plan_name(claude_json)
    login = claude_login_in(account.config_dir)
    bearer = login.access_token
    if login.status == "valid" and not bearer:
        # macOS keeps the login only in the Keychain (no .credentials.json).
        bearer = _claude_keychain_bearer(account.config_dir)

    if login.status == "valid" and bearer:
        headers = {
            "Authorization": f"Bearer {bearer}",
            "anthropic-beta": _CLAUDE_OAUTH_BETA,
            "Accept": "application/json",
        }
        payload = _http_get_json(_CLAUDE_USAGE_URL, headers)
        resets = _claude_resets(payload)
        if resets is not None:
            _remember_resets(account.id, resets, time.time())
        windows = _claude_windows(payload)
        if not windows and isinstance(payload, dict):
            # An answer without usage numbers: the plain read, once, so the
            # reset flag can never cost the meter.
            windows = _claude_windows(_http_get_json(_CLAUDE_PLAIN_USAGE_URL, headers))
        if windows:
            _remember(account.id, windows, time.time(), complete=True)
            return AccountUsage(
                account_id=account.id,
                platform=account.platform,
                status="ok",
                windows=windows,
                source="live",
                as_of=time.time(),
                plan=plan,
            )

    # Claude Code writes its last reading here, so an expired bearer, a
    # firewalled host or a changed endpoint still produces the numbers the CLI
    # itself last saw — labelled with the provider's own timestamp so nobody
    # mistakes a four-day-old weekly figure for a live one.
    # The newer of what this module remembers and what the CLI last wrote.
    remembered = _remembered_usage(account, plan)
    cached = claude_json.get("cachedUsageUtilization") if isinstance(claude_json, dict) else None
    disk_ms = cached.get("fetchedAtMs") if isinstance(cached, dict) else None
    disk_at = (
        float(disk_ms) / 1000.0
        if isinstance(disk_ms, (int, float)) and not isinstance(disk_ms, bool)
        else 0.0
    )
    if remembered is not None and (remembered.as_of or 0.0) >= disk_at:
        return remembered
    if isinstance(cached, dict):
        windows = _claude_windows(cached.get("utilization"))
        fetched_ms = cached.get("fetchedAtMs")
        if windows:
            return AccountUsage(
                account_id=account.id,
                platform=account.platform,
                status="ok",
                windows=windows,
                source="cached",
                as_of=(
                    float(fetched_ms) / 1000.0
                    if isinstance(fetched_ms, (int, float)) and not isinstance(fetched_ms, bool)
                    else None
                ),
                plan=plan,
            )

    if login.status == "absent":
        return AccountUsage(
            account_id=account.id,
            platform=account.platform,
            status="signed_out",
            message="Sign in to this seat to see how much of its plan is left.",
            plan=plan,
        )
    return AccountUsage(
        account_id=account.id,
        platform=account.platform,
        status="unavailable",
        message=(
            "Usage could not be read for this seat. It appears again by itself "
            "once a terminal has run on this account, or when the connection is back."
        ),
        plan=plan,
    )


# -------------------------------------------------------------------- codex


#: Where a ChatGPT-backed Codex seat publishes its remaining budget. Tried
#: first and allowed to fail: the transcript fallback below is the path this
#: build has actually measured, so a 404 here costs freshness, never the
#: feature.
_CODEX_USAGE_URLS: tuple[str, ...] = ("https://chatgpt.com/backend-api/codex/usage",)


def _codex_rate_limit_windows(rate_limits: Any) -> tuple[UsageWindow, ...]:
    """Normalise Codex's ``primary``/``secondary`` pair into windows.

    Which of the two is the short window and which is the weekly one is NOT
    fixed — it depends on the plan, and hardcoding "primary is weekly" was
    tempting because it is true for the account this was written against. The
    window length decides instead, so a plan whose windows are the other way
    round labels them correctly.
    """
    if not isinstance(rate_limits, dict):
        return ()
    # Spark and other separately metered models are not the account's Codex
    # allowance. Their often-empty windows must never replace its weekly bar.
    if rate_limits.get("limit_id") not in (None, "codex"):
        return ()
    windows: list[UsageWindow] = []
    for slot in ("primary", "secondary"):
        block = rate_limits.get(slot)
        if not isinstance(block, dict):
            continue
        percent = _clamp_percent(block.get("used_percent"))
        if percent is None:
            continue
        raw_minutes = block.get("window_minutes")
        window_minutes = (
            int(raw_minutes)
            if isinstance(raw_minutes, (int, float)) and not isinstance(raw_minutes, bool)
            else None
        )
        resets = _iso_from_epoch(block.get("resets_at"))
        if resets is None:
            # Older Codex builds state a countdown instead of a timestamp.
            seconds = block.get("resets_in_seconds")
            if isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
                resets = _iso_from_epoch(time.time() + float(seconds))
        windows.append(
            UsageWindow(
                kind=_kind_for_window(window_minutes),
                percent=percent,
                severity=usage_severity(percent),
                resets_at=resets,
                window_minutes=window_minutes,
            )
        )
    windows.sort(key=lambda w: w.window_minutes or 0)
    return tuple(windows)


def _codex_block_to_limits(block: dict[str, Any]) -> dict[str, Any]:
    """Convert a live-endpoint ``rate_limit`` object into ``primary``/``secondary`` shape."""
    limits: dict[str, Any] = {}
    for slot in ("primary", "secondary"):
        window = block.get(f"{slot}_window")
        if not isinstance(window, dict):
            continue
        seconds = window.get("limit_window_seconds")
        minutes = (
            seconds / 60
            if isinstance(seconds, (int, float)) and not isinstance(seconds, bool)
            else None
        )
        limits[slot] = {
            "used_percent": window.get("used_percent"),
            "window_minutes": minutes,
            "resets_at": window.get("reset_at"),
            "resets_in_seconds": window.get("reset_after_seconds"),
        }
    return limits


def _codex_answer_limits(payload: Any) -> Any:
    """The limits in the usage endpoint's answer, in the shape a transcript has them.

    Seen on 2026-12-01: ``rate_limit`` with ``primary_window`` and
    ``secondary_window``, each with ``limit_window_seconds``, ``reset_at`` and
    ``reset_after_seconds``. An answer in a transcript's own shape, directly or
    under ``rate_limits``, is taken as it is.
    """
    if not isinstance(payload, dict):
        return None
    if payload.get("rate_limits") is not None:
        return payload["rate_limits"]
    block = payload.get("rate_limit")
    if not isinstance(block, dict):
        return payload
    limits: dict[str, Any] = {"plan_type": payload.get("plan_type")}
    limits.update(_codex_block_to_limits(block))
    return limits


def _codex_additional_windows(payload: Any) -> tuple[UsageWindow, ...]:
    """Model-scoped Codex budgets (``additional_rate_limits``) as ``weekly_scoped`` rows.

    Shown in the expanded usage popover beside the main Codex bar without
    replacing the compact weekly chip or moving unrelated models off the seat.
    """
    if not isinstance(payload, dict):
        return ()
    entries = payload.get("additional_rate_limits")
    if not isinstance(entries, list):
        return ()
    scoped: list[UsageWindow] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("limit_name") or entry.get("metered_feature") or "").strip()
        if not label:
            continue
        block = entry.get("rate_limit")
        raw = _codex_block_to_limits(block) if isinstance(block, dict) else entry.get("rate_limits")
        windows = _codex_rate_limit_windows(raw)
        if not windows:
            continue
        # Prefer the longest (weekly) window when a scoped bucket reports both
        # a short and a weekly window; otherwise keep its tightest window.
        chosen = max(windows, key=lambda w: (w.window_minutes or 0, w.percent))
        scoped.append(
            UsageWindow(
                kind="weekly_scoped",
                percent=chosen.percent,
                severity=chosen.severity,
                resets_at=chosen.resets_at,
                window_minutes=chosen.window_minutes,
                scope_label=label,
            )
        )
    return tuple(scoped)


def _codex_rollout_files(codex_home: Path) -> list[Path]:
    """The newest session transcripts, newest first, bounded by count.

    ``os.scandir`` rather than ``rglob`` because a long-lived CODEX_HOME holds
    one file per session in a date tree, and stat-ing every one of thousands to
    sort them is the expensive part of this whole module.
    """
    sessions = codex_home / "sessions"
    found: list[tuple[float, Path]] = []
    stack: list[Path] = [sessions]
    while stack:
        directory = stack.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir():
                            stack.append(Path(entry.path))
                        elif entry.name.startswith("rollout-") and entry.name.endswith(".jsonl"):
                            found.append((entry.stat().st_mtime, Path(entry.path)))
                    except OSError:  # noqa: PERF203 - one unreadable entry is simply skipped
                        continue
        except OSError:
            # An absent sessions tree means this seat has never run. Not a fault.
            continue
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [path for _mtime, path in found[:MAX_ROLLOUT_FILES]]


def _codex_last_rate_limits(path: Path) -> tuple[dict[str, Any], float] | None:
    """The final rate-limit record in one transcript, plus its timestamp."""
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > ROLLOUT_TAIL_BYTES:
                handle.seek(size - ROLLOUT_TAIL_BYTES)
                handle.readline()  # Drop the partial line the seek landed in.
            tail = handle.read().decode("utf-8", "replace")
    except OSError as exc:
        logger.debug("Agent usage: {} could not be read ({})", path.name, exc)
        return None
    for line in reversed(tail.splitlines()):
        if '"rate_limits"' not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:  # noqa: PERF203 - a truncated line is simply not the answer
            continue
        payload = record.get("payload") if isinstance(record, dict) else None
        limits = payload.get("rate_limits") if isinstance(payload, dict) else None
        if not isinstance(limits, dict):
            continue
        if limits.get("limit_id") not in (None, "codex"):
            continue
        if not _codex_rate_limit_windows(limits):
            continue
        stamp = record.get("timestamp") if isinstance(record, dict) else None
        as_of = path.stat().st_mtime
        if isinstance(stamp, str):
            try:
                as_of = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
            except ValueError:
                # Keep the file's mtime — it is a worse answer, not a wrong one.
                pass
        return limits, as_of
    return None


def _codex_plan_name(rate_limits: Any) -> str | None:
    if not isinstance(rate_limits, dict):
        return None
    for field in ("plan_type", "limit_name"):
        value = rate_limits.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip().replace("_", " ").title()
    return None


def _codex_usage(account: AgentAccount) -> AccountUsage:
    """Usage for ONE Codex seat: the live endpoint, else its own transcripts."""
    from dodaios.codex_auth import codex_login_in

    connected, mode, _email = codex_login_in(account.config_dir)
    if not connected:
        return AccountUsage(
            account_id=account.id,
            platform=account.platform,
            status="signed_out",
            message="Sign in to this seat to see how much of its plan is left.",
        )
    if mode == "api_key":
        # An API key is billed per call and has no plan window to spend down.
        # Drawing an empty 0% bar next to it would invent a limit that does not
        # exist; saying so is the honest answer.
        return AccountUsage(
            account_id=account.id,
            platform=account.platform,
            status="unsupported",
            message="This seat bills per request through an API key — it has no plan limit.",
        )

    auth = _read_json_file(account.config_dir / "auth.json")
    tokens = auth.get("tokens") if isinstance(auth, dict) else None
    token = tokens.get("access_token") if isinstance(tokens, dict) else None
    account_ref = None
    if isinstance(tokens, dict):
        account_ref = tokens.get("account_id")
    if not account_ref and isinstance(auth, dict):
        account_ref = auth.get("account_id")

    if isinstance(token, str) and token:
        for url in _CODEX_USAGE_URLS:
            payload = _http_get_json(
                url,
                {
                    "Authorization": f"Bearer {token}",
                    "chatgpt-account-id": str(account_ref or ""),
                    "Accept": "application/json",
                },
            )
            limits = _codex_answer_limits(payload)
            windows = _codex_rate_limit_windows(limits)
            if windows:
                scoped = _codex_additional_windows(payload)
                return AccountUsage(
                    account_id=account.id,
                    platform=account.platform,
                    status="ok",
                    windows=(*windows, *scoped),
                    source="live",
                    as_of=time.time(),
                    plan=_codex_plan_name(limits),
                )

    # Codex writes the limits the server returned into its session transcript on
    # every turn, so the newest transcript holds the freshest reading this
    # machine has ever seen — which for a seat used today is minutes old.
    readings: list[tuple[dict[str, Any], float]] = []
    for path in _codex_rollout_files(account.config_dir):
        found = _codex_last_rate_limits(path)
        if found is not None:
            readings.append(found)
    # A transcript can be touched long after its last usage event (titles,
    # resumes, sync). Compare the event timestamps, not file modification order.
    for rate_limits, as_of in sorted(readings, key=lambda item: item[1], reverse=True):
        windows = _codex_rate_limit_windows(rate_limits)
        if windows:
            return AccountUsage(
                account_id=account.id,
                platform=account.platform,
                status="ok",
                windows=windows,
                source="cached",
                as_of=as_of,
                plan=_codex_plan_name(rate_limits),
            )

    return AccountUsage(
        account_id=account.id,
        platform=account.platform,
        status="unavailable",
        message=(
            "No usage recorded for this seat yet — it appears once a terminal "
            "has run on this account."
        ),
    )


# ------------------------------------------------------------------ generic


_GROK_USAGE_TIMEOUT_S: float = 20.0
_GROK_UNAVAILABLE_MSG: str = "Grok Build usage could not be read. Reconnect if the login expired."


def _grok_period_minutes(period: Any) -> int | None:
    raw = (period.get("type") or period.get("kind")) if isinstance(period, dict) else period
    if not isinstance(raw, str):
        return None
    norm = raw.strip().lower()
    if norm in {"weekly", "week", "usage_period_type_weekly"}:
        return WEEKLY_WINDOW_MINUTES
    if norm in {"monthly", "month", "usage_period_type_monthly"}:
        return MONTHLY_WINDOW_MINUTES
    return None


def _parse_grok_cli_usage(account: AgentAccount, stdout: str) -> AccountUsage | None:
    try:
        payload = json.loads(stdout)
    except (ValueError, json.JSONDecodeError) as exc:
        logger.warning("Agent usage: invalid grok usage JSON for {}: {}", account.id, exc)
        return None
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        return None
    percent = _clamp_percent(payload.get("usedPercent"))
    if percent is None:
        logger.warning("Agent usage: grok usage missing usedPercent for {}", account.id)
        return None
    minutes = _grok_period_minutes(payload.get("period"))
    plan_raw = payload.get("plan")
    plan = plan_raw.strip() if isinstance(plan_raw, str) and plan_raw.strip() else None
    return AccountUsage(
        account.id,
        account.platform,
        "ok",
        windows=(
            UsageWindow(
                kind=_kind_for_window(minutes),
                percent=percent,
                severity=usage_severity(percent),
                resets_at=_iso_or_none(payload.get("resetsAt")),
                window_minutes=minutes,
            ),
        ),
        source="live",
        as_of=time.time(),
        plan=plan,
    )


def _grok_cli_usage(account: AgentAccount) -> AccountUsage:
    from dodaios.grok_build_auth import resolve_grok_binary

    binary = resolve_grok_binary()
    if not binary:
        return AccountUsage(
            account.id, account.platform, "unavailable", message="Grok Build CLI not found."
        )
    env = {**os.environ, "GROK_HOME": str(account.config_dir)}
    env.pop("GROK_AUTH_PATH", None)
    try:
        proc = subprocess.run(
            [binary, "usage", "--json"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            text=True,
            timeout=_GROK_USAGE_TIMEOUT_S,
            env=env,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Agent usage: grok usage failed for {}: {}", account.id, exc)
    else:
        if proc.returncode != 0:
            err = (proc.stderr or "").strip()[:200]
            logger.warning(
                "Agent usage: grok usage exited {} for {}: {}", proc.returncode, account.id, err
            )
        elif (parsed := _parse_grok_cli_usage(account, proc.stdout or "")) is not None:
            return parsed
    return AccountUsage(account.id, account.platform, "unavailable", message=_GROK_UNAVAILABLE_MSG)


def _grok_build_usage(account: AgentAccount) -> AccountUsage:
    """Read the same included-credit snapshot as Grok Build's /usage view.

    Wire source: xai-grok-shell/src/extensions/billing.rs and
    agent/remote_config/endpoint.rs in xai-org/grok-build.
    """
    from dodaios.grok_build_auth import (
        _auth_record,
        _derive_auth,
        installed_grok_major,
        uses_unified_login,
    )

    auth = _read_json_file(account.config_dir / "auth.json") or {}
    major = installed_grok_major()
    connected, mode = _derive_auth(auth, major)
    if not connected or mode != "subscription":
        return AccountUsage(account.id, account.platform, "signed_out")
    if uses_unified_login(auth, major):
        # The unified login is a token for another service. It must never be
        # sent to the xAI proxy below, which is the 1.x login's own host.
        return _grok_cli_usage(account)
    token = _auth_record(auth, major).get("key")
    payload = None
    if isinstance(token, str) and token:
        payload = _http_get_json(
            "https://cli-chat-proxy.grok.com/v1/billing?format=credits",
            {"Authorization": f"Bearer {token}", "X-XAI-Token-Auth": "xai-grok-cli"},
        )
    config = payload.get("config") if isinstance(payload, dict) else None
    if isinstance(config, dict):
        percent = _clamp_percent(config.get("creditUsagePercent"))
        period = config.get("currentPeriod")
        period = period if isinstance(period, dict) else {}
        minutes = {
            "USAGE_PERIOD_TYPE_WEEKLY": WEEKLY_WINDOW_MINUTES,
            "USAGE_PERIOD_TYPE_MONTHLY": MONTHLY_WINDOW_MINUTES,
        }.get(period.get("type"))  # type: ignore[arg-type]
        if percent is not None:
            return AccountUsage(
                account.id,
                account.platform,
                "ok",
                windows=(
                    UsageWindow(
                        kind=_kind_for_window(minutes),
                        percent=percent,
                        severity=usage_severity(percent),
                        resets_at=_iso_or_none(period.get("end") or config.get("billingPeriodEnd")),
                        window_minutes=minutes,
                    ),
                ),
                source="live",
                as_of=time.time(),
            )
    return AccountUsage(
        account.id,
        account.platform,
        "unavailable",
        message=_GROK_UNAVAILABLE_MSG,
    )


# ------------------------------------------------------------------- devin


#: The seat-management RPC the CLI itself asks for plan status — a Connect
#: unary call over protobuf, the same one ``devin`` makes for its own usage
#: surfaces. The request is three nested fields, so it is hand-encoded rather
#: than pulling a protobuf dependency in for it; the response is walked with
#: the same tiny reader.
_DEVIN_USER_STATUS_RPC = "/exa.seat_management_pb.SeatManagementService/GetUserStatus"


def _pb_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _pb_len_field(number: int, payload: bytes) -> bytes:
    """One length-delimited protobuf field (wire type 2)."""
    return _pb_varint(number << 3 | 2) + _pb_varint(len(payload)) + payload


def _pb_fields(data: bytes) -> list[tuple[int, int, Any]]:
    """``(field number, wire type, value)`` rows of one protobuf message.

    Varints decode to ``int``, length-delimited fields to ``bytes``; the fixed
    widths decode to ``bytes`` too. Anything else — groups, which none of
    these messages use — stops the walk rather than guessing.
    """
    fields: list[tuple[int, int, Any]] = []
    pos = 0
    while pos < len(data):
        tag, pos = _pb_read_varint(data, pos)
        number, wire = tag >> 3, tag & 7
        value: Any
        if wire == 0:
            value, pos = _pb_read_varint(data, pos)
        elif wire == 2:
            length, pos = _pb_read_varint(data, pos)
            value = data[pos : pos + length]
            pos += length
        elif wire == 1:
            value = data[pos : pos + 8]
            pos += 8
        elif wire == 5:
            value = data[pos : pos + 4]
            pos += 4
        else:
            break
        fields.append((number, wire, value))
    return fields


def _pb_read_varint(data: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while pos < len(data) and shift <= 63:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    raise ValueError("truncated protobuf varint")


def _pb_field(fields: list[tuple[int, int, Any]], number: int) -> Any:
    for field_no, _wire, value in fields:
        if field_no == number:
            return value
    return None


def _pb_signed(value: int) -> int:
    """Decode a 64-bit two's-complement protobuf varint into a signed int."""
    return value - (1 << 64) if value >= (1 << 63) else value


def _pb_double(value: Any) -> float | None:
    """Decode a wire-type-1 64-bit IEEE-754 double, returning None if invalid."""
    import math
    import struct

    if not isinstance(value, bytes) or len(value) != 8:
        return None
    num = struct.unpack("<d", value)[0]
    return float(num) if math.isfinite(num) else None


def _devin_timestamp(raw: Any) -> str | None:
    """Decode a nested ``google.protobuf.Timestamp`` (field 1 = seconds)."""
    if not isinstance(raw, bytes):
        return None
    try:
        seconds = _pb_field(_pb_fields(raw), 1)
    except ValueError as exc:
        logger.debug("Agent usage: malformed Devin protobuf timestamp ({})", exc)
        return None
    return _iso_from_epoch(seconds if isinstance(seconds, int) else None)


#: ``WindsurfBillingStrategy.Quota`` in ``PlanInfo.billing_strategy`` (field 35).
_DEVIN_BILLING_QUOTA = 2


def _devin_credentials(account: AgentAccount) -> tuple[str, str] | None:
    """``(api key, api server)`` from the CLI's own credentials file, or ``None``.

    The file is the CLI's sign-in store — the same one ``devin auth status``
    consults — so its presence IS the signed-in state, and its absence is the
    honest ``signed_out``. The key is used for the one request and never
    returned, logged or written anywhere, exactly like the other readers'
    bearers.
    """
    import tomllib

    try:
        raw = (account.config_dir / "credentials.toml").read_text(encoding="utf-8-sig")
        data = tomllib.loads(raw)
    except (OSError, ValueError):
        return None
    key = data.get("windsurf_api_key")
    server = data.get("api_server_url")
    if not isinstance(key, str) or not key.strip():
        return None
    if not isinstance(server, str) or not server.strip():
        return None
    return key.strip(), server.strip().rstrip("/")


def _devin_user_status_request(api_key: str) -> bytes:
    """The ``GetUserStatus`` body: ``metadata`` carrying the seat's identity.

    The server insists on the IDE fields being present together with the key —
    a bare ``api_key`` answers 400 — so all five go every time. The version is
    the installed CLI's own, asked once an hour, never a made-up string.
    """
    from dodaios.workspace import devin_cli

    version = devin_cli.cli_version().encode()
    metadata = b"".join(
        (
            _pb_len_field(1, b"devin-cli"),  # ide_name
            _pb_len_field(2, version),  # extension_version
            _pb_len_field(3, api_key.encode()),  # api_key
            _pb_len_field(7, version),  # ide_version
            _pb_len_field(12, b"devin-cli"),  # extension_name
        )
    )
    return _pb_len_field(1, metadata)


def _devin_plan_status(payload: bytes) -> dict[int, Any] | None:
    """The ``plan_status`` message out of a ``GetUserStatus`` response."""
    try:
        top = _pb_fields(payload)
        user_status = _pb_field(top, 1)
        if not isinstance(user_status, bytes):
            return None
        status = _pb_field(_pb_fields(user_status), 13)
        if not isinstance(status, bytes):
            return None
        return {no: value for no, _wire, value in _pb_fields(status)}
    except ValueError:
        return None


def _devin_plan_info(plan_status: dict[int, Any]) -> dict[int, Any]:
    raw = plan_status.get(1)
    if not isinstance(raw, bytes):
        return {}
    try:
        return {no: value for no, _wire, value in _pb_fields(raw)}
    except ValueError:
        return {}


def _devin_quota_window(
    plan_status: dict[int, Any],
    plan_info: dict[int, Any],
    *,
    remaining_field: int,
    reset_field: int,
    hide_field: int,
    kind: str,
    window_minutes: int,
) -> UsageWindow | None:
    """One quota as a window, or ``None`` when the plan does not meter it.

    In proto3, a zero ``int32`` remaining percent is omitted on the wire — right
    when the seat runs out of quota. When the plan does not hide the quota and
    either a positive reset timestamp is present or ``billing_strategy`` is
    ``Quota`` (2), an omitted remaining field means 0% remaining (100% used).
    """
    if plan_info.get(hide_field):
        return None
    reset = plan_status.get(reset_field)
    has_reset = isinstance(reset, int) and not isinstance(reset, bool) and reset > 0
    raw_remaining = plan_status.get(remaining_field)
    if isinstance(raw_remaining, int) and not isinstance(raw_remaining, bool):
        remaining = _pb_signed(raw_remaining)
    elif has_reset or plan_info.get(35) == _DEVIN_BILLING_QUOTA:
        remaining = 0
    else:
        return None
    percent = _clamp_percent(100.0 - remaining)
    if percent is None:
        return None
    return UsageWindow(
        kind=kind,
        percent=percent,
        severity=usage_severity(percent),
        resets_at=_iso_from_epoch(reset if has_reset else None),
        window_minutes=window_minutes,
    )


def _devin_total_window(
    plan_status: dict[int, Any],
    *,
    consumed_field: int,
    limit_field: int,
    unit: str,
    prefix: str = "",
) -> UsageWindow | None:
    """Optional ACU or dollar cycle limit with its accumulated total."""
    limit = _pb_double(plan_status.get(limit_field))
    if limit is None or limit <= 0:
        return None
    consumed = _pb_double(plan_status.get(consumed_field))
    used = max(0.0, consumed if consumed is not None else 0.0)
    percent = _clamp_percent((used / limit) * 100.0)
    if percent is None:
        return None
    if prefix:
        label = f"{prefix}{used:.2f} / {prefix}{limit:g}"
    else:
        label = f"{used:g} / {limit:g} {unit}"
    return UsageWindow(
        kind="other",
        percent=percent,
        severity=usage_severity(percent),
        resets_at=_devin_timestamp(plan_status.get(3)),
        raw_label=label,
    )


def _devin_usage(account: AgentAccount) -> AccountUsage:
    """The Devin plan's daily, weekly, and optional total quotas from ``GetUserStatus``.

    The seat-management service states daily/weekly quotas as a percentage
    REMAINING (omitted on the wire when 0 in proto3), so the meter's "used" is
    its complement; hidden quotas (``hide_daily_quota`` / ``hide_weekly_quota``)
    are not drawn. Optional ACU and dollar limits are included with their
    accumulated totals when reported.
    """
    credentials = _devin_credentials(account)
    if credentials is None:
        return AccountUsage(account.id, account.platform, "signed_out")
    api_key, api_server = credentials
    payload = _http_post_bytes(
        api_server + _DEVIN_USER_STATUS_RPC,
        _devin_user_status_request(api_key),
        headers={},
        content_type="application/proto",
    )
    plan_status = _devin_plan_status(payload) if payload else None
    if plan_status is None:
        return AccountUsage(
            account.id,
            account.platform,
            "unavailable",
            message=(
                "Devin did not report plan usage. "
                "Open the CLI once and sign in if the login expired."
            ),
        )
    plan_info = _devin_plan_info(plan_status)
    plan_name = plan_info.get(2)
    windows = tuple(
        window
        for window in (
            _devin_quota_window(
                plan_status,
                plan_info,
                remaining_field=14,
                reset_field=17,
                hide_field=36,
                kind="session",
                window_minutes=24 * 60,
            ),
            _devin_quota_window(
                plan_status,
                plan_info,
                remaining_field=15,
                reset_field=18,
                hide_field=37,
                kind="weekly",
                window_minutes=WEEKLY_WINDOW_MINUTES,
            ),
            _devin_total_window(
                plan_status,
                consumed_field=19,
                limit_field=20,
                unit="ACU",
            ),
            _devin_total_window(
                plan_status,
                consumed_field=21,
                limit_field=22,
                unit="",
                prefix="$",
            ),
        )
        if window is not None
    )
    if not windows:
        return AccountUsage(
            account.id,
            account.platform,
            "unavailable",
            message="Devin reported no plan quota for this seat.",
        )
    return AccountUsage(
        account.id,
        account.platform,
        "ok",
        windows=windows,
        source="live",
        as_of=time.time(),
        plan=plan_name.decode() if isinstance(plan_name, bytes) else None,
    )


def _antigravity_usage(account: AgentAccount) -> AccountUsage:
    """Read Google Antigravity plan limits via ``google_cli.usage``.

    ``google_cli.usage`` runs ``agy -p /usage`` on its own background thread
    with an isolated home, so this call never blocks or spawns synchronously.
    """
    from dodaios.google_cli import usage as google_usage

    if google_usage.seat() is None:
        return AccountUsage(
            account_id=account.id,
            platform=account.platform,
            status="signed_out",
            message="Antigravity is not signed in.",
        )
    found = google_usage.reading()
    if found is None:
        return AccountUsage(
            account_id=account.id,
            platform=account.platform,
            status="unavailable",
            message="Reading Antigravity's limits.",
        )
    return AccountUsage(
        account_id=account.id,
        platform=account.platform,
        status=found.status,
        windows=found.windows,
        source=found.source,
        as_of=found.as_of,
        message=found.message,
        plan=found.plan,
    )


def _generic_usage(account: AgentAccount) -> AccountUsage:
    """The answer for a CLI this build has no usage reader for.

    Falling through to another provider's reader is what an ``if claude / else
    codex`` pair quietly does to every third CLI, and here it would be worse
    than a wrong dot: it would draw a plausible progress bar from a file that
    belongs to a different product. An honest "not available" is the only safe
    answer, and switching seats is unaffected by it.
    """
    from dodaios.workspace.agents import get_agent

    entry = get_agent(account.platform)
    name = entry.display_name if entry is not None else account.platform
    return AccountUsage(
        account_id=account.id,
        platform=account.platform,
        status="unsupported",
        message=f"{name} does not publish plan usage that Dodaios can read.",
    )


#: Which reader answers for which CLI. A mapping rather than a chain of ``if``s
#: so that adding a provider is one entry, and so that the absence of an entry
#: is a visible fact rather than an accidental fallthrough into a neighbour.
_READERS: dict[str, Any] = {
    "claude": _claude_usage,
    "codex": _codex_usage,
    "grok-build": _grok_build_usage,
    "devin": _devin_usage,
    "antigravity": _antigravity_usage,
}


def supports_usage(platform: str) -> bool:
    """Whether this build can read plan usage for *platform* at all."""
    return platform in _READERS


def read_usage(account: AgentAccount) -> AccountUsage:
    """Usage for one account, reading the provider directly. Never raises.

    Uncached: callers that render a list want :func:`collect`, which adds the
    TTL and reads several seats at once.
    """
    reader = _READERS.get(account.platform, _generic_usage)
    try:
        return reader(account)
    except Exception as exc:  # noqa: BLE001 - a status read must never break the panel
        logger.warning(
            "Agent usage: {} could not be read for {!r}: {}: {}",
            account.platform,
            account.label,
            type(exc).__name__,
            exc,
        )
        return AccountUsage(
            account_id=account.id,
            platform=account.platform,
            status="unavailable",
            message="Usage could not be read for this seat.",
        )


_USAGE_OBSERVERS_LOCK = threading.Lock()
_USAGE_OBSERVERS: list[Callable[[AgentAccount, AccountUsage], None]] = []


def add_usage_observer(observer: Callable[[AgentAccount, AccountUsage], None]) -> None:
    """Register a passive observer called after fresh usage readings in ``collect``."""
    with _USAGE_OBSERVERS_LOCK:
        if observer not in _USAGE_OBSERVERS:
            _USAGE_OBSERVERS.append(observer)


def remove_usage_observer(observer: Callable[[AgentAccount, AccountUsage], None]) -> None:
    with _USAGE_OBSERVERS_LOCK:
        if observer in _USAGE_OBSERVERS:
            _USAGE_OBSERVERS.remove(observer)


def _notify_usage_observers(account: AgentAccount, usage: AccountUsage) -> None:
    with _USAGE_OBSERVERS_LOCK:
        observers = list(_USAGE_OBSERVERS)
    for observer in observers:
        try:
            observer(account, usage)
        except Exception as exc:  # noqa: BLE001  # broad-except: observers never break usage reads
            logger.debug("Agent usage: observer raised ({})", exc)


def cached_usage(
    account: AgentAccount, *, ttl: float = USAGE_TTL_S * 5.0
) -> AccountUsage | None:
    """Return the most recent in-memory or remembered usage reading with zero network IO.

    Used by hot paths (default coding-agent selection, live lead context) that
    must never stall on an HTTP round-trip or scan large transcript directories.
    """
    hit = _CACHE.get(account, ttl)
    if hit is not None:
        return hit
    if account.platform == "claude":
        try:
            return _remembered_usage(account, None)
        except Exception as exc:  # broad-except: a corrupt cache never breaks selection
            logger.debug("Agent usage: remembered cache read failed ({})", type(exc).__name__)
    return None


def collect(
    accounts: list[AgentAccount],
    *,
    refresh: bool = False,
    ttl: float = USAGE_TTL_S,
) -> dict[str, AccountUsage]:
    """Usage for many accounts at once, keyed by account id.

    Read in PARALLEL, which is the difference between a panel that updates and
    one that stalls: each seat costs one network round trip, and four seats read
    one after another is four timeouts stacked end to end on a host with no
    connection. Cached seats never reach the pool at all.
    """
    results: dict[str, AccountUsage] = {}
    pending: list[AgentAccount] = []
    for account in accounts:
        hit = None if refresh else _CACHE.get(account, ttl)
        if hit is None:
            pending.append(account)
        else:
            results[account.id] = hit

    if pending:
        with ThreadPoolExecutor(
            max_workers=min(8, len(pending)), thread_name_prefix="agent-usage"
        ) as pool:
            fresh = list(pool.map(read_usage, pending))
        for account, usage in zip(pending, fresh, strict=True):
            # Antigravity owns its own background refresh; avoid caching transient
            # warm-up or signed-out states for the full TTL.
            if account.platform != "antigravity" or usage.status == "ok":
                _CACHE.put(account, usage)
            results[account.id] = usage
            _notify_usage_observers(account, usage)
    return results


__all__ = [
    "CRITICAL_PERCENT",
    "HTTP_TIMEOUT_S",
    "MAX_ROLLOUT_FILES",
    "USAGE_TTL_S",
    "WARNING_PERCENT",
    "AccountUsage",
    "UsageWindow",
    "add_usage_observer",
    "cached_usage",
    "claude_resets",
    "clear_cache",
    "collect",
    "note_claude_rate_limit",
    "read_usage",
    "remove_usage_observer",
    "supports_usage",
    "usage_severity",
]
