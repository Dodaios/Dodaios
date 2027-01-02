"""Per-company token / quota recovery notifications and ``/tokens`` status report.

Watches only seats that genuinely transitioned into an exhausted state (0%
remaining on a short or weekly window via ``agent_usage``, or a ``CLASS_QUOTA``
verdict recorded in ``SeatHealth``). Persists watches to
``DATA_DIR/state/quota_recovery.json`` so restarts across a 5-hour or weekly
reset still notify once tokens return.

Zero paid probes:
* For subscription platforms supported by ``agent_usage.supports_usage``
  (Anthropic/Claude, OpenAI/Codex, Google/Antigravity, Cognition/Devin,
  xAI/Grok), wakes once at ``expected_reset_at + 15 s`` for one read-only
  ``agent_usage.collect(..., refresh=True)`` call (bounded backoff on delay).
* For providers without a usage endpoint, notifies honestly when the expected
  reset window expires without fabricating a live percentage.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from dodaios.notify.reminders import notification_language, phrase
from dodaios.notify.settings import NotifySettings, load_settings

if TYPE_CHECKING:
    from dodaios import agent_usage

log = logging.getLogger(__name__)

FILE_NAME: Final[str] = "quota_recovery.json"
_FILE_VERSION: Final[int] = 1
RESET_BUFFER_S: Final[float] = 15.0
COALESCE_S: Final[float] = 60.0
BACKOFF_STEPS_S: Final[tuple[float, ...]] = (120.0, 300.0, 900.0, 900.0, 900.0, 900.0)
_QUIET_POLL_S: Final[float] = 60.0
_FALLBACK_RESET_S: Final[float] = 30 * 60.0

COMPANY_LABELS: Final[dict[str, str]] = {
    "claude": "Anthropic (Claude)",
    "claude-api": "Anthropic (Claude)",
    "codex": "OpenAI (Codex)",
    "openai-codex": "OpenAI (Codex)",
    "openai": "OpenAI",
    "antigravity": "Google (Antigravity)",
    "gemini": "Google (Gemini)",
    "vertex": "Google (Vertex)",
    "devin": "Cognition (Devin)",
    "devin-cloud": "Cognition (Devin)",
    "grok-build": "xAI (Grok)",
    "grok": "xAI (Grok)",
    "cursor": "Cursor",
    "kimi": "Moonshot (Kimi)",
    "glm": "Zhipu (GLM)",
    "deepseek": "DeepSeek",
    "deepseek-harness": "DeepSeek",
    "openrouter": "OpenRouter",
    "opencode": "OpenCode",
    "nvidia": "NVIDIA NIM",
}

PROVIDER_TO_PLATFORM: Final[dict[str, str]] = {
    "claude-api": "claude",
    "claude": "claude",
    "openai-codex": "codex",
    "codex": "codex",
    "antigravity": "antigravity",
    "devin": "devin",
    "devin-cloud": "devin",
    "grok-build": "grok-build",
}


def company_name(provider_or_platform: str) -> str:
    key = (provider_or_platform or "").strip().lower()
    if key in COMPANY_LABELS:
        return COMPANY_LABELS[key]
    try:
        from dodaios.agent_chat import catalog

        row = catalog.provider_row(key)
        if row is not None and row.label:
            return row.label
    except Exception:  # noqa: BLE001
        log.debug("quota recovery: catalog lookup failed for %s", key, exc_info=True)
    return provider_or_platform or "Provider"


def _parse_iso_epoch(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        log.debug("quota recovery: unparseable ISO timestamp %r", value)
        return None


def _fmt_clock(ts: float | None) -> str:
    if not ts:
        return ""
    dt = datetime.fromtimestamp(ts)
    if dt.date() == datetime.now().date():
        return dt.strftime("%H:%M")
    return dt.strftime("%d/%m %H:%M")


def _watch_key(provider_or_platform: str, account_id: str, window_kind: str) -> str:
    plat = PROVIDER_TO_PLATFORM.get(provider_or_platform.lower(), provider_or_platform.lower())
    return f"{plat}:{account_id or 'default'}:{window_kind}"


@dataclass
class QuotaWatch:
    key: str
    company: str
    provider: str
    platform: str
    account_id: str
    account_label: str
    window_kind: str  # "short" | "weekly" | "quota"
    exhausted_at: float
    expected_reset_at: float
    verified_capable: bool
    attempts: int = 0

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, raw: Any) -> QuotaWatch | None:
        if not isinstance(raw, dict) or not raw.get("key") or not raw.get("company"):
            return None
        try:
            return cls(
                key=str(raw["key"]),
                company=str(raw["company"]),
                provider=str(raw.get("provider") or ""),
                platform=str(raw.get("platform") or ""),
                account_id=str(raw.get("account_id") or ""),
                account_label=str(raw.get("account_label") or ""),
                window_kind=str(raw.get("window_kind") or "short"),
                exhausted_at=float(raw.get("exhausted_at") or 0.0),
                expected_reset_at=float(raw.get("expected_reset_at") or 0.0),
                verified_capable=bool(raw.get("verified_capable", False)),
                attempts=int(raw.get("attempts") or 0),
            )
        except (TypeError, ValueError):
            log.debug("quota recovery: malformed persisted watch entry skipped")
            return None


@dataclass(slots=True)
class _RecoveredEntry:
    company: str
    account_label: str
    window_kind: str
    verified: bool
    short_pct: int | None = None
    weekly_pct: int | None = None


def default_state_path() -> Path:
    from dodaios.core import config as cfg_mod

    return Path(cfg_mod.DATA_DIR) / "state" / FILE_NAME


class QuotaRecoveryMonitor:
    """Watches exhausted seats and notifies Telegram once per company on recovery."""

    def __init__(
        self,
        *,
        channel: Callable[[], Any | None],
        config: Callable[[], Any],
        path: Path | None = None,
        settings: Callable[[], NotifySettings] = load_settings,
        clock: Callable[[], float] = time.time,
        now_dt: Callable[[], datetime] = datetime.now,
        coalesce_s: float = COALESCE_S,
        reset_buffer_s: float = RESET_BUFFER_S,
        backoff_steps_s: tuple[float, ...] = BACKOFF_STEPS_S,
        read_usage_fn: Callable[[str, str], agent_usage.AccountUsage | None] | None = None,
    ) -> None:
        self._channel = channel
        self._config = config
        self._path = path
        self._settings = settings
        self._clock = clock
        self._now_dt = now_dt
        self._coalesce_s = coalesce_s
        self._reset_buffer_s = reset_buffer_s
        self._backoff_steps_s = backoff_steps_s
        self._read_usage_fn = read_usage_fn or self._default_read_usage
        self._lock = threading.RLock()
        self._watches: dict[str, QuotaWatch] = {}
        self._timers: dict[str, asyncio.Task[None]] = {}
        self._pending_batch: dict[str, list[_RecoveredEntry]] = {}
        self._flush_tasks: dict[str, asyncio.Task[None]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("quota recovery: started outside a running event loop")
            self._loop = None
        self._load()
        from dodaios import agent_usage
        from dodaios.brain import seat_health as sh

        sh.get_seat_health().add_failure_listener(self._on_seat_failure)
        agent_usage.add_usage_observer(self.on_usage_observed)
        with self._lock:
            keys = list(self._watches)
        for key in keys:
            self._arm_timer(key)

    async def stop(self) -> None:
        from dodaios import agent_usage
        from dodaios.brain import seat_health as sh

        self._started = False
        sh.get_seat_health().remove_failure_listener(self._on_seat_failure)
        agent_usage.remove_usage_observer(self.on_usage_observed)
        for task in list(self._timers.values()) + list(self._flush_tasks.values()):
            task.cancel()
        self._timers.clear()
        self._flush_tasks.clear()

    # ------------------------------------------------------------ hooks

    def _on_seat_failure(self, provider: str, account: str, failure: Any) -> None:
        from dodaios.brain import seat_health as sh

        if failure.cls != sh.CLASS_QUOTA:
            return
        platform = PROVIDER_TO_PLATFORM.get(provider.lower(), "")
        self.record_exhausted(
            provider=provider,
            platform=platform,
            account_id=account,
            account_label="",
            window_kind="quota",
            expected_reset_at=failure.until or (self._clock() + _FALLBACK_RESET_S),
        )

    def on_usage_observed(self, account: Any, usage: agent_usage.AccountUsage) -> None:
        """React to a fresh ``agent_usage.collect`` reading (exhaustion or recovery)."""
        from dodaios.agent_chat import limit_resume_picker as picker

        if usage.status != "ok":
            return
        platform = str(getattr(account, "platform", "") or usage.platform or "")
        account_id = str(getattr(account, "id", "") or usage.account_id or "")
        account_label = str(getattr(account, "label", "") or "")
        state = picker.reading_state(usage, now=self._clock())
        for kind in ("short", "weekly"):
            win = picker.window_left(usage, kind)
            if win is None:
                continue
            key = _watch_key(platform, account_id, kind)
            if win.left_pct <= 0:
                reset_ts = _parse_iso_epoch(win.resets_at) or (self._clock() + _FALLBACK_RESET_S)
                self.record_exhausted(
                    provider=platform,
                    platform=platform,
                    account_id=account_id,
                    account_label=account_label,
                    window_kind=kind,
                    expected_reset_at=reset_ts,
                )
            elif state == "live" and self._has_watch(key):
                self._mark_recovered_from_usage(key, usage)

    def record_exhausted(
        self,
        *,
        provider: str,
        platform: str,
        account_id: str,
        account_label: str,
        window_kind: str,
        expected_reset_at: float,
    ) -> QuotaWatch:
        """Persist a recovery watch for an exhausted seat and arm its timer."""
        from dodaios import agent_usage

        key = _watch_key(platform or provider, account_id, window_kind)
        verified_capable = bool(platform and agent_usage.supports_usage(platform))
        watch = QuotaWatch(
            key=key,
            company=company_name(platform or provider),
            provider=provider,
            platform=platform,
            account_id=account_id,
            account_label=account_label,
            window_kind=window_kind,
            exhausted_at=self._clock(),
            expected_reset_at=float(expected_reset_at),
            verified_capable=verified_capable,
            attempts=0,
        )
        with self._lock:
            self._watches[key] = watch
            self._save_locked()
        self._arm_timer(key)
        return watch

    def _has_watch(self, key: str) -> bool:
        with self._lock:
            return key in self._watches

    def _mark_recovered_from_usage(self, key: str, usage: agent_usage.AccountUsage) -> None:
        with self._lock:
            watch = self._watches.pop(key, None)
            if watch is not None:
                self._save_locked()
        if watch is None:
            return
        self._cancel_timer(key)
        from dodaios.agent_chat import limit_resume_picker as picker

        short = picker.window_left(usage, "short")
        weekly = picker.window_left(usage, "weekly")
        entry = _RecoveredEntry(
            company=watch.company,
            account_label=watch.account_label,
            window_kind=watch.window_kind,
            verified=True,
            short_pct=short.left_pct if short else None,
            weekly_pct=weekly.left_pct if weekly else None,
        )
        self._enqueue_recovery(entry)

    # ------------------------------------------------------------ timers & verification

    def _arm_timer(self, key: str) -> None:
        loop = self._loop
        if loop is None:
            try:
                loop = asyncio.get_running_loop()
                self._loop = loop
            except RuntimeError:
                log.debug("quota recovery: no running event loop to arm watch %s", key)
                return

        def _spawn() -> None:
            existing = self._timers.pop(key, None)
            if existing is not None and not existing.done():
                existing.cancel()
            task = loop.create_task(self._watch_runner(key), name=f"quota-watch:{key[:16]}")
            self._timers[key] = task
            task.add_done_callback(lambda _t: self._timers.pop(key, None))

        try:
            loop.call_soon_threadsafe(_spawn)
        except RuntimeError:
            log.debug("quota recovery: event loop closed before arming %s", key)

    def _cancel_timer(self, key: str) -> None:
        loop = self._loop
        if loop is None:
            return

        def _cancel() -> None:
            task = self._timers.pop(key, None)
            if task is not None and not task.done():
                task.cancel()

        try:
            loop.call_soon_threadsafe(_cancel)
        except RuntimeError:
            log.debug("quota recovery: event loop closed while cancelling %s", key)

    async def _watch_runner(self, key: str) -> None:
        try:
            while True:
                with self._lock:
                    watch = self._watches.get(key)
                if watch is None:
                    return
                wait_s = (watch.expected_reset_at + self._reset_buffer_s) - self._clock()
                if wait_s > 0:
                    await asyncio.sleep(wait_s)
                if await self._check_watch(key):
                    return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — isolated per watch
            log.warning("quota recovery: watch %s failed", key, exc_info=True)

    async def _check_watch(self, key: str) -> bool:
        """Check whether ``key`` has recovered. Returns True when settled."""
        with self._lock:
            watch = self._watches.get(key)
        if watch is None:
            return True
        if not watch.verified_capable:
            with self._lock:
                self._watches.pop(key, None)
                self._save_locked()
            self._enqueue_recovery(
                _RecoveredEntry(
                    company=watch.company,
                    account_label=watch.account_label,
                    window_kind=watch.window_kind,
                    verified=False,
                )
            )
            return True
        usage = await asyncio.to_thread(self._read_usage_fn, watch.platform, watch.account_id)
        recovered, short_pct, weekly_pct = self._is_usage_recovered(watch, usage)
        if recovered:
            with self._lock:
                self._watches.pop(key, None)
                self._save_locked()
            self._enqueue_recovery(
                _RecoveredEntry(
                    company=watch.company,
                    account_label=watch.account_label,
                    window_kind=watch.window_kind,
                    verified=True,
                    short_pct=short_pct,
                    weekly_pct=weekly_pct,
                )
            )
            return True
        return self._schedule_backoff(key, watch)

    def _is_usage_recovered(
        self, watch: QuotaWatch, usage: agent_usage.AccountUsage | None
    ) -> tuple[bool, int | None, int | None]:
        from dodaios.agent_chat import limit_resume_picker as picker

        if usage is None or usage.status != "ok":
            return False, None, None
        if picker.reading_state(usage, now=self._clock()) != "live":
            return False, None, None
        short = picker.window_left(usage, "short")
        weekly = picker.window_left(usage, "weekly")
        s_pct = short.left_pct if short else None
        w_pct = weekly.left_pct if weekly else None
        if watch.window_kind == "weekly":
            return bool(w_pct is not None and w_pct > 0), s_pct, w_pct
        if watch.window_kind == "short":
            return bool(s_pct is not None and s_pct > 0), s_pct, w_pct
        return not picker.is_spent(usage), s_pct, w_pct

    def _schedule_backoff(self, key: str, watch: QuotaWatch) -> bool:
        if watch.attempts >= len(self._backoff_steps_s):
            log.info("quota recovery: watch %s expired after %d checks", key, watch.attempts)
            with self._lock:
                self._watches.pop(key, None)
                self._save_locked()
            return True
        delay = self._backoff_steps_s[watch.attempts]
        with self._lock:
            live = self._watches.get(key)
            if live is None:
                return True
            live.attempts += 1
            live.expected_reset_at = self._clock() + delay - self._reset_buffer_s
            self._save_locked()
        return False

    # ------------------------------------------------------------ coalescing & delivery

    def _enqueue_recovery(self, entry: _RecoveredEntry) -> None:
        loop = self._loop
        if loop is None:
            try:
                loop = asyncio.get_running_loop()
                self._loop = loop
            except RuntimeError:
                log.debug("quota recovery: no running event loop to enqueue %s", entry.company)
                return

        def _add() -> None:
            bucket = self._pending_batch.setdefault(entry.company, [])
            bucket.append(entry)
            if entry.company not in self._flush_tasks:
                task = loop.create_task(
                    self._flush_company(entry.company), name=f"quota-flush:{entry.company}"
                )
                self._flush_tasks[entry.company] = task
                task.add_done_callback(lambda _t: self._flush_tasks.pop(entry.company, None))

        try:
            loop.call_soon_threadsafe(_add)
        except RuntimeError:
            log.debug("quota recovery: loop closed before enqueueing %s", entry.company)

    async def _flush_company(self, company: str) -> None:
        try:
            if self._coalesce_s > 0:
                await asyncio.sleep(self._coalesce_s)
            if self._settings().quiet_hours.covers(self._now_dt()):
                # Re-schedule after quiet hours check interval (avoids busy-poll loop).
                await asyncio.sleep(_QUIET_POLL_S)
                if self._settings().quiet_hours.covers(self._now_dt()):
                    self._requeue_flush(company)
                    return
            entries = self._pending_batch.pop(company, [])
            if not entries or not self._settings().telegram_quota_recovery:
                return
            await self._send_recovery_message(company, entries)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.warning("quota recovery: flush for %s failed", company, exc_info=True)

    def _requeue_flush(self, company: str) -> None:
        loop = self._loop
        if loop is None or not self._started:
            return
        task = loop.create_task(self._flush_company(company), name=f"quota-flush:{company}")
        self._flush_tasks[company] = task
        task.add_done_callback(lambda _t: self._flush_tasks.pop(company, None))

    async def _send_recovery_message(self, company: str, entries: list[_RecoveredEntry]) -> None:
        from dodaios.channels.telegram_approvals import owner_chat_id

        channel = self._channel()
        chat_id = owner_chat_id(self._config())
        if channel is None or chat_id is None:
            return
        send_fn = getattr(channel, "send_interactive", None)
        if not callable(send_fn):
            return
        lang = self._owner_language(channel)
        lines: list[str] = []
        for entry in entries:
            acct = f" · {entry.account_label}" if entry.account_label else ""
            if entry.verified:
                details: list[str] = []
                if entry.short_pct is not None:
                    details.append(f"{entry.short_pct}% (5h)")
                if entry.weekly_pct is not None:
                    details.append(f"{entry.weekly_pct}% ({phrase('telegram_limit_wk', lang)})")
                avail = " · ".join(details) if details else "100%"
                lines.append(
                    phrase(
                        "telegram_quota_back_live",
                        lang,
                        company=company,
                        account=acct,
                        available=avail,
                    )
                )
            else:
                lines.append(
                    phrase("telegram_quota_back_estimated", lang, company=company, account=acct)
                )
        text = "\n".join(dict.fromkeys(lines))
        await send_fn(chat_id, text, [], html_mode=False)

    # ------------------------------------------------------------ /tokens command

    async def handle_tokens_command(self, _cmd: str, _chat_id: int, lang: str) -> str:
        """Build the on-demand ``/tokens`` status summary across connected companies."""
        return await asyncio.to_thread(format_tokens_status, lang)

    # ------------------------------------------------------------ persistence & helpers

    def _default_read_usage(
        self, platform: str, account_id: str
    ) -> agent_usage.AccountUsage | None:
        from dodaios import agent_usage

        try:
            from dodaios import agent_accounts

            accounts = agent_accounts.list_accounts(platform)
        except Exception:  # noqa: BLE001 — unreadable accounts degrades to no reading
            log.debug("quota recovery: list_accounts failed for %s", platform, exc_info=True)
            return None
        target = next((a for a in accounts if a.id == account_id), None) or (
            accounts[0] if accounts else None
        )
        if target is None:
            return None
        return agent_usage.collect([target], refresh=True).get(target.id)

    def _owner_language(self, channel: Any) -> str:
        told = (
            str(getattr(channel, "owner_language", "") or "")
            .strip()
            .lower()
            .replace("_", "-")
            .split("-", 1)[0]
        )
        if told in ("en", "de", "es", "pt"):
            return told
        code = notification_language("")
        return code if code in ("en", "de", "es", "pt") else "en"

    def _load(self) -> None:
        if self._path is None:
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            log.debug("quota recovery: no persisted state file yet")
            return
        except (OSError, ValueError):
            log.warning("quota recovery: state unreadable, starting clean")
            return
        items = raw.get("watches") if isinstance(raw, dict) else None
        if not isinstance(items, dict):
            return
        with self._lock:
            for item in items.values():
                watch = QuotaWatch.from_json(item)
                if watch is not None:
                    self._watches[watch.key] = watch

    def _save_locked(self) -> None:
        if self._path is None:
            return
        payload = {
            "version": _FILE_VERSION,
            "watches": {k: w.to_json() for k, w in self._watches.items()},
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".quota_recovery.")
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
            os.replace(tmp, self._path)
        except OSError:
            log.warning("quota recovery: could not persist state", exc_info=True)

    def active_watches(self) -> list[QuotaWatch]:
        with self._lock:
            return list(self._watches.values())


def format_tokens_status(lang: str = "en") -> str:
    """Summarize live remaining allowance and reset clocks per connected company."""
    from dodaios.agent_chat import limit_resume_picker as picker
    from dodaios.brain import seat_health as sh

    lines = [phrase("telegram_tokens_title", lang), ""]
    seen_companies: set[str] = set()
    try:
        from dodaios import agent_accounts

        platforms = list(agent_accounts.platforms())
    except Exception:  # noqa: BLE001 — missing accounts registry still reports SeatHealth
        log.debug("quota recovery: platforms lookup failed", exc_info=True)
        platforms = []
    for plat in platforms:
        readings = picker.readings_for(plat, refresh=False)
        if not readings:
            continue
        best, extra = picker.best_account(readings)
        if best is None:
            continue
        company = company_name(plat)
        seen_companies.add(company)
        short = picker.window_left(best.usage, "short")
        weekly = picker.window_left(best.usage, "weekly")
        spent = picker.is_spent(best.usage)
        state = picker.reading_state(best.usage)
        parts: list[str] = []
        if short is not None:
            when = _fmt_clock(_parse_iso_epoch(short.resets_at))
            parts.append(f"{short.left_pct}% (5h" + (f" · {when}" if when else "") + ")")
        if weekly is not None:
            when = _fmt_clock(_parse_iso_epoch(weekly.resets_at))
            wk = phrase("telegram_limit_wk", lang)
            parts.append(f"{weekly.left_pct}% ({wk}" + (f" · {when}" if when else "") + ")")
        icon = "⛔" if spent else ("🟢" if parts else "⚪")
        summary = " · ".join(parts) if parts else phrase("telegram_limit_not_reported", lang)
        if state == "cached" and parts:
            summary += f" ({phrase('telegram_limit_cached', lang)})"
        extra_tag = f" (+{extra})" if extra > 0 else ""
        lines.append(f"{icon} {company}{extra_tag}: {summary}")

    for verdict in sh.get_seat_health().troubled():
        if verdict.cls != sh.CLASS_QUOTA:
            continue
        company = company_name(verdict.provider)
        if company in seen_companies:
            continue
        seen_companies.add(company)
        cool = phrase("telegram_tokens_cooldown", lang, when=_fmt_clock(verdict.until))
        lines.append(f"⛔ {company}: {cool}")

    if len(lines) == 2:
        lines.append(phrase("telegram_tokens_empty", lang))
    return "\n".join(lines).strip()


__all__ = [
    "BACKOFF_STEPS_S",
    "COALESCE_S",
    "COMPANY_LABELS",
    "FILE_NAME",
    "RESET_BUFFER_S",
    "QuotaRecoveryMonitor",
    "QuotaWatch",
    "company_name",
    "default_state_path",
    "format_tokens_status",
]
