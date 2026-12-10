"""Live token-usage and context-window watcher for CLIs that write local records.

Some coding CLIs (Antigravity ``agy acp``, Codex ``codex exec --json``, Kimi
``kimi --output-format stream-json``) write exact per-step token and context
telemetry to their local session store during the turn while emitting either no
live stream usage or only a single final summary at turn end.

Modeled on :class:`dodaios.agent_chat.thread_model.ModelWatch`: polls the CLI's
local session record cheaply off the event loop (stat-gated, WAL-aware for
SQLite), computes the **turn delta** relative to the pre-turn baseline so
resumed threads never show prior turns' totals, emits live ``usage_delta``
events (with ``context``), and performs one final read at turn end so
``state.usage`` and persisted ``context_usage`` are accurate even when the CLI
stream omitted them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat.context_window_readers import (
    agy_conversation_db,
    codex_model_window,
    find_codex_rollout,
    find_kimi_wire,
    kimi_model_window,
    parse_agy_gen_metadata,
    parse_kimi_wire_usage,
)
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.usage_telemetry import (
    LiveUsageTracker,
    has_meaningful_usage,
    normalize_usage,
    usage_context_tokens,
)

log = logging.getLogger(__name__)

#: Runners whose local session store carries live per-step usage/context.
WATCHED_RUNNERS: Final[frozenset[str]] = frozenset({"agy-cli", "codex-cli", "kimi-cli"})

_POLL_S: Final[float] = 1.0
_DB_TIMEOUT_S: Final[float] = 1.0


def _sqlite_stat(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
    except OSError:  # database not yet created or deleted; next poll retries
        return 0, 0
    size, mtime = st.st_size, st.st_mtime_ns
    try:
        wal = path.with_name(path.name + "-wal").stat()
        return size + wal.st_size, max(mtime, wal.st_mtime_ns)
    except OSError:  # WAL file absent when SQLite is checkpointed
        return size, mtime


def _file_stat(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return st.st_size, st.st_mtime_ns
    except OSError:  # transcript missing or rotating; next poll retries
        return 0, 0


def _read_since_offset(
    path: Path | None, baseline_offset: int, last_stamp: tuple[int, int]
) -> tuple[tuple[int, int], bytes] | None:
    """Stat-gated read of bytes appended since ``baseline_offset``."""
    if path is None:
        return None
    stamp = _file_stat(path)
    if stamp == (0, 0) or stamp == last_stamp:
        return None
    try:
        with path.open("rb") as handle:
            if 0 < baseline_offset <= stamp[0]:
                handle.seek(baseline_offset)
            data = handle.read()
    except OSError:  # transient read error while CLI writes; next poll retries
        return None
    return stamp, data


def _sqlite_uri(path: Path) -> str:
    from urllib.parse import quote

    return f"file:{quote(path.as_posix(), safe='/:')}?mode=ro"


# ----------------------------------------------------------- per-runner readers


def _agy_baseline(
    vendor_session: str, env: Mapping[str, str], account_id: str = ""
) -> int:
    db = agy_conversation_db(vendor_session, env, account_id=account_id)
    if db is None:
        return -1
    try:
        con = sqlite3.connect(_sqlite_uri(db), uri=True, timeout=_DB_TIMEOUT_S)
    except sqlite3.Error:  # locked or not ready yet; baseline defaults to -1
        return -1
    try:
        row = con.execute("SELECT MAX(idx) FROM gen_metadata").fetchone()
        return int(row[0]) if row and row[0] is not None else -1
    except sqlite3.Error:  # table not created yet on fresh conversation DB
        return -1
    finally:
        con.close()


def _agy_read(
    vendor_session: str,
    env: Mapping[str, str],
    baseline_idx: int,
    last_stamp: tuple[int, int],
    *,
    account_id: str = "",
) -> tuple[tuple[int, int], dict[str, int], dict[str, Any] | None] | None:
    db = agy_conversation_db(vendor_session, env, account_id=account_id)
    if db is None:
        return None
    stamp = _sqlite_stat(db)
    if stamp == (0, 0) or stamp == last_stamp:
        return None
    try:
        con = sqlite3.connect(_sqlite_uri(db), uri=True, timeout=_DB_TIMEOUT_S)
    except sqlite3.Error:  # busy SQLite lock; next poll retries
        return None
    try:
        rows = con.execute(
            "SELECT idx, data FROM gen_metadata WHERE idx > ? ORDER BY idx",
            (baseline_idx,),
        ).fetchall()
    except sqlite3.Error:  # table not yet present; next poll retries
        return None
    finally:
        con.close()
    if not rows:
        return stamp, {}, None
    turn_usage: dict[str, int] = {}
    ctx: dict[str, Any] | None = None
    for _idx, blob in rows:
        if not blob:
            continue
        usage, parsed_ctx, model = parse_agy_gen_metadata(bytes(blob))
        if usage:
            for k, v in usage.items():
                turn_usage[k] = turn_usage.get(k, 0) + v
        if parsed_ctx is not None and parsed_ctx[0] > 0:
            ctx = {"used": parsed_ctx[0], "window": parsed_ctx[1], "model": model}
    return stamp, turn_usage, ctx


def _codex_baseline(
    vendor_session: str, account_id: str, env: Mapping[str, str]
) -> tuple[int, dict[str, int]]:
    path = find_codex_rollout(vendor_session, account_id=account_id, env=env, sweep=True)
    if path is None:
        return 0, {}
    try:
        size = path.stat().st_size
    except OSError:  # rollout vanished before turn started; start from offset 0
        return 0, {}
    return size, {}


def _codex_token_row(
    payload: dict[str, Any],
    seen_totals: set[tuple[int, int, int]],
    model: str,
    env: Mapping[str, str],
) -> tuple[dict[str, int], dict[str, Any] | None] | None:
    info = payload.get("info")
    last = info.get("last_token_usage") if isinstance(info, dict) else None
    if not isinstance(info, dict) or not isinstance(last, dict):
        return None
    total = info.get("total_token_usage")
    if isinstance(total, dict):
        sig = (
            int(total.get("input_tokens") or 0),
            int(total.get("cached_input_tokens") or 0),
            int(total.get("output_tokens") or 0),
        )
        if sig in seen_totals:
            return None
        seen_totals.add(sig)
    norm = normalize_usage(last, input_includes_cache=True)
    used = usage_context_tokens(norm, explicit_total=last.get("total_tokens"))
    raw_win = info.get("model_context_window")
    window = int(raw_win) if isinstance(raw_win, int | float) and raw_win > 0 else None
    if window is None and model:
        window = codex_model_window(model, env)
    ctx = {"used": used, "window": window, "model": model} if used > 0 else None
    return norm, ctx


def _codex_read(
    vendor_session: str,
    account_id: str,
    env: Mapping[str, str],
    baseline_offset: int,
    last_stamp: tuple[int, int],
    *,
    sweep: bool,
    fallback_model: str,
) -> tuple[tuple[int, int], dict[str, int], dict[str, Any] | None] | None:
    path = find_codex_rollout(vendor_session, account_id=account_id, env=env, sweep=sweep)
    chunk = _read_since_offset(path, baseline_offset, last_stamp)
    if chunk is None:
        return None
    stamp, data = chunk
    turn_usage: dict[str, int] = {}
    ctx: dict[str, Any] | None = None
    seen_totals: set[tuple[int, int, int]] = set()
    model = fallback_model
    for raw in data.splitlines():
        if b'"turn_context"' not in raw and b'"token_count"' not in raw:
            continue
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeDecodeError):  # ignore half-written JSONL tail line
            continue
        if not isinstance(row, dict) or not isinstance(row.get("payload"), dict):
            continue
        kind, payload = row.get("type"), row["payload"]
        if kind == "turn_context" and isinstance(payload.get("model"), str) and payload["model"]:
            model = payload["model"]
            continue
        if kind != "event_msg" or payload.get("type") != "token_count":
            continue
        parsed = _codex_token_row(payload, seen_totals, model, env)
        if parsed is None:
            continue
        norm, row_ctx = parsed
        for k, v in norm.items():
            turn_usage[k] = turn_usage.get(k, 0) + v
        if row_ctx is not None:
            ctx = row_ctx
    return stamp, turn_usage, ctx


def _kimi_baseline(vendor_session: str) -> int:
    path = find_kimi_wire(vendor_session)
    if path is None:
        return 0
    try:
        return path.stat().st_size
    except OSError:  # wire.jsonl not yet readable; start from offset 0
        return 0


def _kimi_read(
    vendor_session: str,
    env: Mapping[str, str],
    baseline_offset: int,
    last_stamp: tuple[int, int],
    fallback_model: str,
) -> tuple[tuple[int, int], dict[str, int], dict[str, Any] | None] | None:
    chunk = _read_since_offset(find_kimi_wire(vendor_session), baseline_offset, last_stamp)
    if chunk is None:
        return None
    stamp, data = chunk
    turn_usage: dict[str, int] = {}
    ctx: dict[str, Any] | None = None
    window = kimi_model_window(fallback_model, env)
    for raw in data.splitlines():
        if b"token_usage" not in raw and b"usage" not in raw:
            continue
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeDecodeError):  # ignore partial line mid-write
            continue
        if not isinstance(row, dict):
            continue
        norm, ratio = parse_kimi_wire_usage(row)
        if not norm:
            continue
        for k, v in norm.items():
            turn_usage[k] = turn_usage.get(k, 0) + v
        used = usage_context_tokens(norm)
        derived_win = window
        if derived_win is None and ratio and ratio > 0:
            prompt_only = used - norm.get("output_tokens", 0)
            if prompt_only > 0:
                derived_win = int(round(prompt_only / ratio))
        if used > 0:
            ctx = {"used": used, "window": derived_win, "model": fallback_model}
    return stamp, turn_usage, ctx


# --------------------------------------------------------------- UsageWatch


class UsageWatch:
    """Follows a local CLI session record during one turn for live tokens & context."""

    def __init__(
        self,
        handle: Any,
        runner: str,
        env: Mapping[str, str] | None,
        state: Any,
        *,
        resume: str | None,
        local: bool,
    ) -> None:
        self._handle = handle
        self._runner = runner
        self._env: Mapping[str, str] = env or {}
        self._state = state
        self._resume = resume
        self._local = local
        self._enabled = local and runner in WATCHED_RUNNERS
        self._task: asyncio.Task[None] | None = None
        self._baseline_idx: int = -1
        self._baseline_offset: int = 0
        self._baseline_ready: bool = False
        self._last_stamp: tuple[int, int] = (0, 0)
        self._last_usage: dict[str, int] = {}
        self._last_ctx: dict[str, Any] | None = None
        self._emitted_ctx_final: bool = False
        if self._enabled and hasattr(state, "usage_tracker"):
            tracker = getattr(state, "usage_tracker", None)
            if tracker is None:
                model = str(getattr(handle.session, "model", "") or "")
                tracker = LiveUsageTracker(
                    turn_id=handle.turn_id,
                    runner=runner,
                    context_model=model,
                    prefer_watcher_context=True,
                )
                state.usage_tracker = tracker
            else:
                tracker.prefer_watcher_context = True

    async def prepare(self) -> None:
        """Capture the pre-turn baseline for a resumed conversation before spawn."""
        if not self._enabled or not self._resume:
            self._baseline_ready = True
            return
        account_id = str(getattr(self._handle.session, "account_id", "") or "")
        try:
            if self._runner == "agy-cli":
                self._baseline_idx = await asyncio.to_thread(
                    _agy_baseline, self._resume, self._env, account_id
                )
            elif self._runner == "codex-cli":
                self._baseline_offset, _ = await asyncio.to_thread(
                    _codex_baseline, self._resume, account_id, self._env
                )
            elif self._runner == "kimi-cli":
                self._baseline_offset = await asyncio.to_thread(_kimi_baseline, self._resume)
        except Exception as exc:  # broad-except: telemetry baseline never blocks a turn
            log.debug("usage watch baseline failed (%s): %s", self._runner, exc)
        self._baseline_ready = True

    def start(self) -> None:
        if self._enabled:
            self._task = asyncio.create_task(self._follow())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        for outcome in await asyncio.gather(task, return_exceptions=True):
            if isinstance(outcome, Exception):
                log.debug("usage watch %s stopped with %r", self._handle.turn_id, outcome)

    async def finish(self, vendor_session: str | None = None) -> None:
        """One last read after process exit, then persist ``context_usage``."""
        if not self._enabled:
            return
        await self._poll_once(sweep=True, vendor_override=vendor_session)
        # Fill state.usage when the CLI stream omitted real usage (e.g. agy acp, kimi).
        if self._last_usage and not has_meaningful_usage(getattr(self._state, "usage", {})):
            state_usage = getattr(self._state, "usage", None)
            if isinstance(state_usage, dict):
                state_usage.update(self._last_usage)
        tracker = getattr(self._state, "usage_tracker", None)
        already_emitted = bool(getattr(tracker, "emitted_context_event", False))
        if self._last_ctx and not self._emitted_ctx_final and not already_emitted:
            self._emitted_ctx_final = True
            if tracker is not None:
                tracker.emitted_context_event = True
            await self._handle.emit(
                make_event(
                    "context_usage",
                    {"turn_id": self._handle.turn_id, **self._last_ctx},
                )
            )
        elif tracker is not None and not already_emitted:
            fallback_ev = tracker.finish_context_event()
            if fallback_ev is not None:
                self._emitted_ctx_final = True
                await self._handle.emit(fallback_ev)

    async def _follow(self) -> None:
        while True:
            await asyncio.sleep(_POLL_S)
            await self._poll_once(sweep=False)

    async def _read_source(
        self, sid: str, *, sweep: bool
    ) -> tuple[tuple[int, int], dict[str, int], dict[str, Any] | None] | None:
        session = self._handle.session
        account_id = str(getattr(session, "account_id", "") or "")
        model = str(getattr(session, "model", "") or "")
        try:
            if self._runner == "agy-cli":
                return await asyncio.to_thread(
                    _agy_read,
                    sid,
                    self._env,
                    self._baseline_idx,
                    self._last_stamp,
                    account_id=account_id,
                )
            if self._runner == "codex-cli":
                return await asyncio.to_thread(
                    _codex_read,
                    sid,
                    account_id,
                    self._env,
                    self._baseline_offset,
                    self._last_stamp,
                    sweep=sweep,
                    fallback_model=model,
                )
            if self._runner == "kimi-cli":
                return await asyncio.to_thread(
                    _kimi_read, sid, self._env, self._baseline_offset, self._last_stamp, model
                )
        except Exception as exc:  # broad-except: telemetry poll never aborts a turn
            log.debug("usage watch poll failed (%s): %s", self._runner, exc)
        return None

    def _merge_snapshot(
        self, usage: dict[str, int], ctx: dict[str, Any] | None
    ) -> bool:
        changed = False
        if has_meaningful_usage(usage):
            merged = {
                k: max(usage.get(k, 0), self._last_usage.get(k, 0))
                for k in (*usage, *self._last_usage)
            }
            if merged != self._last_usage:
                self._last_usage = merged
                changed = True
        if ctx is not None and ctx != self._last_ctx:
            self._last_ctx = ctx
            changed = True
        return changed

    async def _poll_once(
        self, *, sweep: bool, vendor_override: str | None = None
    ) -> None:
        if not self._baseline_ready:
            return
        sid = str(
            vendor_override
            or getattr(self._state, "vendor_session", None)
            or self._resume
            or ""
        ).strip()
        if not sid:
            return
        result = await self._read_source(sid, sweep=sweep)
        if result is None:
            return
        stamp, usage, ctx = result
        self._last_stamp = stamp
        if not self._merge_snapshot(usage, ctx):
            return
        # Keep the translator's LiveUsageTracker in sync so streamed estimates
        # never walk real counters back down.
        tracker = getattr(self._state, "usage_tracker", None)
        if tracker is not None:
            ev = tracker.note_cumulative_usage(
                self._last_usage,
                model=str((self._last_ctx or {}).get("model") or ""),
                context_used=int((self._last_ctx or {}).get("used") or 0) or None,
                context_window=(self._last_ctx or {}).get("window"),
                authoritative=True,
            )
            if ev is not None:
                await self._handle.emit(ev)
            return
        payload: dict[str, Any] = {
            "turn_id": self._handle.turn_id,
            "usage": dict(self._last_usage),
        }
        if self._last_ctx is not None:
            payload["context"] = dict(self._last_ctx)
        await self._handle.emit(make_event("usage_delta", payload))


def configure_state_telemetry(state: Any, runner: str, model: str, turn_id: str) -> None:
    """Stamp runner/model metadata on any CLI or ACP translator state."""
    if hasattr(state, "runner") and not getattr(state, "runner", ""):
        state.runner = runner
    elif hasattr(state, "runner") and runner:
        state.runner = runner
    if model and hasattr(state, "model") and not getattr(state, "model", ""):
        state.model = model
    if model and hasattr(state, "context_model") and not getattr(state, "context_model", ""):
        state.context_model = model
    tracker = getattr(state, "usage_tracker", None)
    if tracker is not None:
        tracker.turn_id = turn_id
        if runner:
            tracker.runner = runner
        if model and not tracker.context_model:
            tracker.context_model = model


class TurnTelemetry:
    """Combines :class:`ModelWatch`, :class:`UsageWatch`, and plain-text live output."""

    def __init__(
        self,
        handle: Any,
        runner: str,
        env: Mapping[str, str] | None,
        state: Any,
        *,
        resume: str | None,
        local: bool,
    ) -> None:
        from dodaios.agent_chat.thread_model import ModelWatch

        self._handle = handle
        self._state = state
        self._model = ModelWatch(handle, runner, env, state, local=local)
        self._usage = UsageWatch(handle, runner, env, state, resume=resume, local=local)
        self._plain = LiveUsageTracker(
            turn_id=handle.turn_id,
            runner=runner,
            context_model=str(getattr(handle.session, "model", "") or ""),
        )

    async def start(self) -> None:
        await self._usage.prepare()
        self._model.start()
        self._usage.start()

    async def note_plain(self, text: str) -> None:
        ev = self._plain.note_stream_text(text)
        if ev is not None:
            await self._handle.emit(ev)

    async def stop(self) -> None:
        await self._model.stop()
        await self._usage.stop()

    async def finish(self, vendor_session: str | None = None) -> None:
        await self._model.finish()
        await self._usage.finish(vendor_session)
        tracker = getattr(self._state, "usage_tracker", None)
        if tracker is not None:
            ctx_ev = tracker.finish_context_event()
            if ctx_ev is not None:
                await self._handle.emit(ctx_ev)
