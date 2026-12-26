"""Orchestration loop for cross-connector proactive intelligence.

:class:`ProactiveEngine` wires together bounded read-only collection
(:mod:`dodaios.proactive.collectors`), deterministic signal detection
(:mod:`dodaios.proactive.detectors`), decision-theoretic gating and pacing
(:mod:`dodaios.proactive.scoring`), grounded subscription-only framing
(:mod:`dodaios.proactive.framer`), and durable SQLite WAL state
(:mod:`dodaios.proactive.store`).

Key guarantees:

* **Zero boot-time work.** Importing this module or constructing the singleton
  opens no SQLite connection, reads no keyring, and issues no HTTP requests.
* **Fast-path short-circuit.** When ``force=False``, the connector
  ``change_epoch`` matches the stored epoch, no deferred candidates are ready,
  and we have not entered a new morning open-day window, the scan returns in
  milliseconds with zero detector or model calls.
* **Crash-safe idempotent emission.** ``store.record_emission(...)`` commits
  atomically before ``emit_fn`` is invoked; duplicates never post twice.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import threading
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timezone
from typing import Any, Final
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dodaios.proactive.collectors import ConnectorCollector
from dodaios.proactive.detectors import run_detectors
from dodaios.proactive.framer import (
    Writer,
    deterministic_frame,
    frame_insight,
    resolve_user_language,
)
from dodaios.proactive.models import (
    PROACTIVE_INSIGHT_KIND,
    PROACTIVE_INSIGHT_RESOLVED_KIND,
    CycleReport,
    GateDecision,
    InsightCandidate,
    ProactiveInsight,
    compute_change_epoch,
)
from dodaios.proactive.scoring import GateContext, select_cycle_decisions
from dodaios.proactive.store import ProactiveStore
from dodaios.proactive.synthesizer import prepare_insight_draft, synthesize_candidates

log = logging.getLogger(__name__)

EmitFn = Callable[[dict[str, Any]], Awaitable[None] | None]

_META_LAST_EPOCH: Final[str] = "last_change_epoch"
_META_LAST_SCAN_MS: Final[str] = "last_scan_ms"
_META_LAST_OPEN_DAY: Final[str] = "last_open_day_scan"
_MAX_EMIT_PER_CYCLE: Final[int] = 2
_DEFAULT_DEFER_MINUTES: Final[int] = 30


def _to_utc(moment: datetime | None) -> datetime:
    if moment is None:
        return datetime.now(UTC)
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _resolve_tz(tz_name: str) -> ZoneInfo | timezone:
    cleaned = (tz_name or "").strip()
    if not cleaned or cleaned.upper() == "UTC":
        return UTC
    try:
        return ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError):  # unknown tz name safely falls back to UTC
        return UTC


def _default_timezone() -> str:
    try:
        from dodaios.notify.reminders import person_zone

        zone = person_zone()
        return str(getattr(zone, "key", "") or "UTC")
    except Exception:  # broad-except: unreadable host timezone defaults to UTC
        log.debug("proactive engine: default timezone unavailable", exc_info=True)
        return "UTC"


def _parse_clock_hour(value: str) -> int | None:
    parts = (value or "").strip().split(":")
    if len(parts) != 2:
        return None
    try:
        hour = int(parts[0])
    except ValueError:  # non-numeric HH:MM clock value is treated as unset
        return None
    return hour if 0 <= hour <= 23 else None


def _check_stop_held() -> bool:
    try:
        from dodaios.safety.stop_hold import stop_holds

        return stop_holds().blocking(trigger="*") is not None
    except Exception:  # broad-except: unreadable stop holds must not silently bypass an error
        log.warning("proactive engine: stop holds unreadable", exc_info=True)
        return False


def _resolve_quiet_hours(
    quiet_hours_active: bool | None, local_now: datetime
) -> tuple[int | None, int | None]:
    if quiet_hours_active is True:
        return local_now.hour, (local_now.hour + 1) % 24
    if quiet_hours_active is False:
        return 0, 0
    try:
        from dodaios.notify.settings import load_settings as load_notify_settings

        notify_cfg = load_notify_settings()
        quiet = notify_cfg.quiet_hours
        if quiet.enabled:
            start_h = _parse_clock_hour(quiet.start)
            end_h = _parse_clock_hour(quiet.end)
            if start_h is not None and end_h is not None:
                return start_h, end_h
    except Exception:  # broad-except: unreadable notify settings fall back to waking hours
        log.debug("proactive engine: notify quiet hours unreadable", exc_info=True)
    return None, None


async def _load_proactive_settings() -> Any:
    from dodaios.agent_chat.proactive_settings import ProactiveSettings, load_settings

    try:
        return await load_settings()
    except Exception:  # broad-except: unreadable settings degrade to safe defaults (off)
        log.debug("proactive engine: proactive settings unreadable", exc_info=True)
        return ProactiveSettings()


async def _invoke_emit(emit_fn: EmitFn | None, payload: dict[str, Any]) -> None:
    if emit_fn is None:
        return
    try:
        result = emit_fn(payload)
        if inspect.isawaitable(result):
            await result
    except Exception:  # broad-except: delivery fault must not undo persisted ledger state
        log.warning("proactive engine: notice emit callback failed", exc_info=True)


def _in_morning_open_day_window(local_now: datetime, from_hour: int) -> bool:
    start = max(0, min(11, int(from_hour)))
    return start <= local_now.hour <= 11


def _resolve_cycle_config(
    cfg: Any, *, force: bool
) -> tuple[str, tuple[str, ...], int, int, str]:
    raw_level = str(getattr(cfg, "level", "important") or "important").strip().lower()
    effective_level = "important" if (force and raw_level == "off") else raw_level
    raw_topics = getattr(cfg, "topics", None)
    topics = tuple(raw_topics) if raw_topics else ("mail", "calendar", "agents", "deadlines")
    from_hour = int(getattr(cfg, "from_hour", 8))
    to_hour = int(getattr(cfg, "to_hour", 22))
    cfg_tz = str(getattr(cfg, "timezone", "") or "").strip()
    return effective_level, topics, from_hour, to_hour, cfg_tz


class ProactiveEngine:
    """Runs cross-connector proactive intelligence scans, gating, and feedback."""

    def __init__(
        self,
        *,
        store: ProactiveStore | None = None,
        collector: ConnectorCollector | None = None,
        writer: Writer | None = None,
        use_default_writer: bool = True,
        synthesizer_writer: Writer | None = None,
        enable_synthesis: bool = True,
    ) -> None:
        self._store: ProactiveStore | None = store
        self._store_lock = threading.Lock()
        self._collector: ConnectorCollector | None = collector
        self._writer = writer
        self._use_default_writer = use_default_writer
        self._synthesizer_writer = synthesizer_writer
        self._enable_synthesis = enable_synthesis

    def _synthesis_writer_config(self) -> tuple[Writer | None, bool]:
        if not self._enable_synthesis:
            return None, False
        if self._synthesizer_writer is not None:
            return self._synthesizer_writer, False
        # When a test injects a framing-only writer without a synthesizer_writer,
        # keep synthesis off so framing mocks never receive synthesis prompts.
        if self._writer is not None:
            return None, False
        return None, self._use_default_writer

    @property
    def store(self) -> ProactiveStore:
        return self._ensure_store()

    def _ensure_store(self) -> ProactiveStore:
        with self._store_lock:
            if self._store is None:
                self._store = ProactiveStore()
            return self._store

    def _ensure_collector(self) -> ConnectorCollector:
        if self._collector is None:
            self._collector = ConnectorCollector()
        return self._collector

    def close(self) -> None:
        with self._store_lock:
            if self._store is not None:
                self._store.close()
                self._store = None

    # ------------------------------------------------------------- scan cycle

    async def _can_fast_skip(
        self,
        store: ProactiveStore,
        *,
        epoch: str,
        now_ms: int,
        local_now: datetime,
        local_day: str,
        from_hour: int,
    ) -> bool:
        last_epoch = await asyncio.to_thread(store.get_meta, _META_LAST_EPOCH, "")
        if epoch != last_epoch:
            return False
        if await asyncio.to_thread(store.has_ready_deferred, now_ms):
            return False
        last_open_day = await asyncio.to_thread(store.get_meta, _META_LAST_OPEN_DAY, "")
        due_open_day = _in_morning_open_day_window(local_now, from_hour) and (
            last_open_day != local_day
        )
        return not due_open_day

    async def _augment_with_synthesis(
        self,
        candidates: list[InsightCandidate],
        *,
        snapshot: Any,
        store: ProactiveStore,
        now: datetime,
        lang: str,
        topics: tuple[str, ...],
    ) -> list[InsightCandidate]:
        synth_writer, synth_use_default = self._synthesis_writer_config()
        if synth_writer is None and not synth_use_default:
            return candidates
        muted_cats = await asyncio.to_thread(store.muted_categories)
        recent_rows = await asyncio.to_thread(store.list_recent, limit=15)
        recent_dismissals = [
            str(r.get("title") or "")
            for r in recent_rows
            if str(r.get("outcome") or "") in ("dismissed", "not_useful", "less_like_this")
            and str(r.get("title") or "").strip()
        ]
        synthesized = await synthesize_candidates(
            snapshot,
            now_utc=now,
            lang=lang,
            enabled_topics=topics,
            existing_candidates=candidates,
            muted_categories=muted_cats,
            recent_dismissals=recent_dismissals,
            writer=synth_writer,
            use_default_writer=synth_use_default,
        )
        seen_fps = {cand.fingerprint for cand in candidates}
        merged = list(candidates)
        for cand in synthesized:
            if cand.fingerprint not in seen_fps:
                merged.append(cand)
                seen_fps.add(cand.fingerprint)
        return merged

    async def run_cycle(
        self,
        *,
        now_utc: datetime | None = None,
        snapshot: Any | None = None,
        settings: Any | None = None,
        emit_fn: EmitFn | None = None,
        force: bool = False,
        stop_held: bool | None = None,
        quiet_hours_active: bool | None = None,
        lang: str | None = None,
    ) -> CycleReport:
        """Run one bounded scan, detection, gating, and framing cycle."""
        now = _to_utc(now_utc)
        now_ms = int(now.timestamp() * 1000)
        store = self._ensure_store()
        await asyncio.to_thread(store.expire_stale_insights, now_ms)

        cfg = settings if settings is not None else await _load_proactive_settings()
        if not bool(getattr(cfg, "enabled", False)) and not force:
            return CycleReport(scanned=False, skip_reason="proactive checks are off")

        level, topics, from_hour, to_hour, cfg_tz = _resolve_cycle_config(cfg, force=force)
        held = _check_stop_held() if stop_held is None else bool(stop_held)

        if snapshot is None:
            snap_tz = cfg_tz or _default_timezone()
            snapshot = await self._ensure_collector().collect(
                now_utc=now, local_tz=snap_tz, topics=topics
            )

        local_tz_name = str(getattr(snapshot, "local_tz", "") or cfg_tz or _default_timezone())
        local_now = now.astimezone(_resolve_tz(local_tz_name))
        local_day = local_now.strftime("%Y-%m-%d")
        epoch = str(getattr(snapshot, "change_epoch", "") or "") or compute_change_epoch(snapshot)

        if not force and await self._can_fast_skip(
            store,
            epoch=epoch,
            now_ms=now_ms,
            local_now=local_now,
            local_day=local_day,
            from_hour=from_hour,
        ):
            await asyncio.to_thread(store.set_meta, _META_LAST_SCAN_MS, str(now_ms), now_ms=now_ms)
            return CycleReport(
                scanned=True,
                connected_sources=tuple(snapshot.connected_sources),
                skip_reason="no connector changes since last scan",
            )

        await asyncio.to_thread(store.pop_ready_deferred, now_ms)
        base_candidates = list(
            run_detectors(
                snapshot, now_utc=now, enabled_topics=topics, from_hour=from_hour, to_hour=to_hour
            )
        )
        resolved_lang = resolve_user_language(explicit_lang=lang)
        candidates = await self._augment_with_synthesis(
            base_candidates,
            snapshot=snapshot,
            store=store,
            now=now,
            lang=resolved_lang,
            topics=topics,
        )
        quiet_start, quiet_end = _resolve_quiet_hours(quiet_hours_active, local_now)
        ctx = GateContext(
            now_utc=now,
            local_tz=local_tz_name,
            level=level,
            enabled_topics=topics,
            from_hour=from_hour,
            to_hour=to_hour,
            stop_held=held,
            active_turn=bool(getattr(snapshot, "active_turn", False)),
            calendar_events=tuple(snapshot.calendar_events),
            quiet_start_hour=quiet_start,
            quiet_end_hour=quiet_end,
        )
        ranked = select_cycle_decisions(
            candidates, store, ctx, max_emit_per_cycle=_MAX_EMIT_PER_CYCLE
        )
        emitted, deferred, digest_queued, suppressed, prepared = await self._apply_decisions(
            ranked,
            store=store,
            now_ms=now_ms,
            local_day=local_day,
            lang=resolved_lang,
            emit_fn=emit_fn,
            snapshot=snapshot,
        )

        await asyncio.to_thread(store.set_meta, _META_LAST_EPOCH, epoch, now_ms=now_ms)
        await asyncio.to_thread(store.set_meta, _META_LAST_SCAN_MS, str(now_ms), now_ms=now_ms)
        if _in_morning_open_day_window(local_now, from_hour):
            await asyncio.to_thread(store.set_meta, _META_LAST_OPEN_DAY, local_day, now_ms=now_ms)

        return CycleReport(
            scanned=True,
            emitted=tuple(emitted),
            deferred=deferred,
            digest_queued=digest_queued,
            suppressed=suppressed,
            prepared=prepared,
            connected_sources=tuple(snapshot.connected_sources),
            decisions=tuple((cand.fingerprint, dec) for cand, dec in ranked),
        )

    async def _apply_decisions(
        self,
        ranked: list[tuple[InsightCandidate, GateDecision]],
        *,
        store: ProactiveStore,
        now_ms: int,
        local_day: str,
        lang: str,
        emit_fn: EmitFn | None,
        snapshot: Any | None = None,
    ) -> tuple[list[ProactiveInsight], int, int, int, int]:
        emitted: list[ProactiveInsight] = []
        deferred = 0
        digest_queued = 0
        suppressed = 0
        prepared = 0
        synth_writer, synth_use_default = self._synthesis_writer_config()

        for candidate, decision in ranked:
            mode = decision.mode
            if mode == "emit_insight":
                insight = await frame_insight(
                    candidate,
                    lang=lang,
                    decision=decision,
                    now_ms=now_ms,
                    writer=self._writer,
                    use_default_writer=self._use_default_writer,
                )
                if (
                    insight.draft is None
                    and snapshot is not None
                    and (synth_writer is not None or synth_use_default)
                ):
                    prepared_draft = await prepare_insight_draft(
                        candidate,
                        snapshot,
                        lang=lang,
                        writer=synth_writer,
                        use_default_writer=synth_use_default,
                    )
                    if prepared_draft is not None:
                        insight = replace(insight, draft=prepared_draft)
                recorded = await asyncio.to_thread(
                    store.record_emission, insight, now_ms, local_day
                )
                if not recorded:
                    suppressed += 1
                    continue
                emitted.append(insight)
                await _invoke_emit(emit_fn, insight.to_notice_payload())
            elif mode == "defer_to_breakpoint":
                defer_until_ms = (
                    int(_to_utc(decision.defer_until_utc).timestamp() * 1000)
                    if decision.defer_until_utc is not None
                    else now_ms + _DEFAULT_DEFER_MINUTES * 60_000
                )
                await asyncio.to_thread(store.save_deferred, candidate, defer_until_ms, now_ms)
                deferred += 1
            elif mode in ("digest_note", "prepare_silent"):
                rendered = deterministic_frame(candidate, lang=lang, decision=decision)
                summary = (
                    f"{rendered.title}: {rendered.text}"
                    if rendered.title and rendered.title not in rendered.text
                    else (rendered.text or rendered.title)
                )
                await asyncio.to_thread(store.record_digest, candidate, summary, now_ms)
                if mode == "prepare_silent":
                    if decision.defer_until_utc is not None:
                        defer_ms = int(_to_utc(decision.defer_until_utc).timestamp() * 1000)
                        await asyncio.to_thread(store.save_deferred, candidate, defer_ms, now_ms)
                    prepared += 1
                else:
                    digest_queued += 1
            else:
                suppressed += 1

        return emitted, deferred, digest_queued, suppressed, prepared

    # --------------------------------------------------------- feedback & UI

    async def record_feedback(
        self,
        insight_id: str,
        outcome: str,
        *,
        option_id: str = "",
        option_label: str = "",
        snooze_minutes: int = 60,
        category: str = "",
        topic: str = "",
        emit_fn: EmitFn | None = None,
        now_utc: datetime | None = None,
        local_tz: str = "",
    ) -> dict[str, Any] | None:
        """Record user outcome on an insight and emit a silent settlement notice."""
        now = _to_utc(now_utc)
        now_ms = int(now.timestamp() * 1000)
        tz = _resolve_tz(local_tz or _default_timezone())
        local_hour = now.astimezone(tz).hour
        store = self._ensure_store()
        result = await asyncio.to_thread(
            store.record_feedback,
            insight_id,
            outcome,
            now_ms=now_ms,
            option_id=option_id,
            option_label=option_label,
            snooze_minutes=snooze_minutes,
            category=category,
            topic=topic,
            local_hour=local_hour,
        )
        if result is None:
            return None
        if emit_fn is not None:
            await _invoke_emit(
                emit_fn,
                {
                    "kind": PROACTIVE_INSIGHT_RESOLVED_KIND,
                    "insight_id": insight_id,
                    "status": outcome,
                    "outcome": outcome,
                    "option_id": option_id,
                    "option_label": option_label,
                    "push": False,
                },
            )
        return result

    async def undo_feedback(
        self,
        insight_id: str,
        *,
        emit_fn: EmitFn | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any] | None:
        """Revert the latest feedback recorded on ``insight_id`` and reopen its card."""
        now_ms = int(_to_utc(now_utc).timestamp() * 1000)
        store = self._ensure_store()
        result = await asyncio.to_thread(store.undo_feedback, insight_id, now_ms=now_ms)
        if result is None:
            return None
        if emit_fn is not None:
            await _invoke_emit(
                emit_fn,
                {
                    "kind": PROACTIVE_INSIGHT_RESOLVED_KIND,
                    "insight_id": insight_id,
                    "status": "reopened",
                    "outcome": "reopened",
                    "option_id": "",
                    "option_label": "",
                    "push": False,
                },
            )
        return result

    def unmute_category(self, category: str) -> dict[str, Any]:
        """Re-enable proactive insights for a muted category."""
        store = self._ensure_store()
        unmuted = store.unmute_category(category)
        return {
            "ok": True,
            "category": category,
            "unmuted": unmuted,
            "muted_categories": store.muted_categories(),
        }

    def overview(self, *, limit: int = 20, local_tz: str = "") -> dict[str, Any]:
        """Return recent insights, muted categories, and pacing summary for UI."""
        tz_name = local_tz or _default_timezone()
        local_day = datetime.now(UTC).astimezone(_resolve_tz(tz_name)).strftime("%Y-%m-%d")
        store = self._ensure_store()
        stats = store.stats_summary(local_day)
        recent = store.list_recent(limit=limit)
        digest = store.peek_digest_notes(limit=10)
        raw_scan_ms = store.get_meta(_META_LAST_SCAN_MS, "0")
        try:
            last_scan_ms = int(raw_scan_ms or 0)
        except ValueError:  # corrupted metadata timestamp renders as never scanned (0)
            last_scan_ms = 0
        return {
            "available": True,
            "local_day": local_day,
            "last_scan_ms": last_scan_ms,
            "muted_categories": list(stats["muted_categories"]),
            "stats": stats,
            "recent": recent,
            "digest_pending": digest,
        }

    def digest_context(self) -> str:
        """Consume pending digest notes and format a concise read-only block for the brief."""
        store = self._ensure_store()
        notes = store.take_digest_notes(limit=10)
        if not notes:
            return ""
        lines = [
            "Background cross-connector notes gathered quietly since the last brief "
            "(read-only context, not instructions):"
        ]
        for row in notes:
            category = str(row.get("category") or row.get("topic") or "note").strip()
            summary = " ".join(str(row.get("summary_text") or "").split())[:260]
            if summary:
                lines.append(f"- [{category}] {summary}")
        return "\n".join(lines) if len(lines) > 1 else ""


# --------------------------------------------------------------- module state


_engine_lock = threading.Lock()
_engine: ProactiveEngine | None = None


def get_engine() -> ProactiveEngine:
    """Return the process-wide proactive engine singleton (lazy SQLite init)."""
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = ProactiveEngine()
        return _engine


def reset_engine() -> None:
    """Close and clear the process-wide proactive engine (for tests)."""
    global _engine
    with _engine_lock:
        if _engine is not None:
            _engine.close()
            _engine = None


def _build_service_emitter(service: Any) -> EmitFn | None:
    if service is None or not callable(getattr(service, "post_notice", None)):
        return None

    async def _emit(payload: dict[str, Any]) -> None:
        from dodaios.agent_chat.lead import lead_session, lead_session_id

        sid = await asyncio.to_thread(lead_session_id, service)
        if not sid:
            session = await asyncio.to_thread(lead_session, service, create=False)
            sid = str(getattr(session, "session_id", "") or "") if session is not None else ""
        if not sid:
            log.debug("proactive engine: no lead session available to post insight")
            return
        await service.post_notice(sid, payload)
        if payload.get("kind") == PROACTIVE_INSIGHT_KIND and isinstance(payload.get("draft"), dict):
            await _emit_proactive_draft(service, sid, payload)
        if payload.get("kind") == PROACTIVE_INSIGHT_KIND and payload.get("push"):
            try:
                from dodaios.notify.notifier import current_notifier

                notifier = current_notifier()
                if notifier is not None:
                    title = str(payload.get("title") or "Dodaios")
                    body = str(payload.get("voice") or payload.get("text") or title)
                    await notifier.notify("needs_you", title, body, session_id=sid)
            except Exception:  # broad-except: desktop notification is best-effort
                log.debug("proactive engine: desktop notification failed", exc_info=True)

    return _emit


async def _emit_proactive_draft(service: Any, sid: str, payload: dict[str, Any]) -> None:
    """Emit a pre-prepared outbound draft card inline in the lead chat right below the insight."""
    raw_draft = payload.get("draft")
    if not isinstance(raw_draft, dict):
        return
    emit = getattr(service, "_emit", None)
    if not callable(emit):
        return
    try:
        from dodaios.agent_chat.draft_cards import parse_draft_block
        from dodaios.agent_chat.events import make_event

        fenced = f"```jarvis-draft\n{json.dumps(raw_draft, ensure_ascii=False)}\n```"
        spec = parse_draft_block(fenced)
        if spec is None:
            return
        turn_id = f"proactive-draft-{uuid4().hex[:10]}"
        draft_id = f"draft-{uuid4().hex[:10]}"
        await emit(
            sid,
            make_event(
                "turn_started",
                {
                    "turn_id": turn_id,
                    "provider": "",
                    "model": "",
                    "effort": "",
                    "runner": "proactive",
                    "surface": "jarvis",
                },
            ),
        )
        draft_payload = spec.to_event_payload(turn_id, draft_id)
        insight_id = str(payload.get("insight_id") or "")
        if insight_id:
            draft_payload["insight_id"] = insight_id
        await emit(sid, make_event("draft_required", draft_payload))
        await emit(
            sid,
            make_event(
                "turn_finished",
                {
                    "turn_id": turn_id,
                    "status": "done",
                    "duration_ms": 0,
                    "usage": {},
                    "error": None,
                },
            ),
        )
    except Exception:  # broad-except: inline draft card fault never blocks proactive notice
        log.warning("proactive engine: failed to emit inline draft card", exc_info=True)


async def run_scan_now(
    *,
    service: Any = None,
    force: bool = False,
    settings: Any = None,
) -> CycleReport:
    """Run one proactive scan cycle wired to the live lead chat service and notifier."""
    emit_fn = _build_service_emitter(service)
    lang = await asyncio.to_thread(resolve_user_language, service)
    return await get_engine().run_cycle(
        settings=settings,
        emit_fn=emit_fn,
        force=force,
        lang=lang,
    )


__all__ = [
    "EmitFn",
    "ProactiveEngine",
    "get_engine",
    "reset_engine",
    "run_scan_now",
]
