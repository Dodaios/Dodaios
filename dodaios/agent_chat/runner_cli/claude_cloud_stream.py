"""Live event streaming for Claude Cloud sessions via ``/v1/code/sessions/*``.

``claude --cloud`` creates or queues a turn on ``claude.ai/code`` and exits
immediately with a session ID (``session_...``). To give the user a real
interactive thread (environment setup progress, tool calls, live text deltas,
usage and final assistant replies), this module observes the session over
Anthropic's ``/v1/code/sessions/{cse_id}/events/stream`` SSE endpoint using
the active Claude seat's OAuth credentials, feeding every ``stream-json``
payload directly into :func:`translate_claude_line`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import httpx

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.claude_stream import _ClaudeState, translate_claude_line

log = logging.getLogger("dodaios.agent_chat.runner_cli.claude_cloud_stream")

_API_BASE: Final[str] = "https://api.anthropic.com/v1/code/sessions"
_ANTHROPIC_VERSION: Final[str] = "2023-06-01"
_USER_AGENT: Final[str] = "claude-code/2.1.322"
_HTTP_TIMEOUT_S: Final[float] = 15.0
_SSE_READ_TIMEOUT_S: Final[float] = 45.0
#: How long a turn may go without a single event before the session itself is
#: asked whether it still works. A cloud turn has no wall-clock limit, like a
#: local one: a long build or test run keeps the thread open while the cloud
#: worker still reports it is running.
_IDLE_LIMIT_S: Final[float] = 1800.0
_POLL_INITIAL_S: Final[float] = 2.0
_POLL_MAX_S: Final[float] = 6.0
_RECONNECT_MAX_S: Final[float] = 30.0
_MAX_SSE_RETRIES: Final[int] = 4
_MAX_CATCHUP_PAGES: Final[int] = 200


@dataclass(frozen=True)
class ClaudeCloudAuth:
    """OAuth credentials for calling ``/v1/code/sessions/*``."""

    access_token: str
    org_uuid: str = ""
    trusted_device_token: str = ""

    def headers(
        self, *, accept: str = "application/json", client_platform: bool = False
    ) -> dict[str, str]:
        hdrs = {
            "Authorization": f"Bearer {self.access_token}",
            "anthropic-version": _ANTHROPIC_VERSION,
            "User-Agent": _USER_AGENT,
            "Accept": accept,
        }
        if accept == "application/json":
            hdrs["Content-Type"] = "application/json"
        if self.org_uuid:
            hdrs["x-organization-uuid"] = self.org_uuid
        if self.trusted_device_token:
            hdrs["X-Trusted-Device-Token"] = self.trusted_device_token
        if client_platform:
            hdrs["anthropic-client-platform"] = "web_claude_ai"
        return hdrs


@dataclass
class ClaudeStreamOutcome:
    """Result of observing a Claude Cloud turn."""

    streamed: bool
    status: str = "done"
    error: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    cost_usd: float | None = None


def to_cse_id(sid: str) -> str:
    """Normalize ``session_<suffix>`` to the ``cse_<suffix>`` API identifier."""
    clean = (sid or "").strip()
    if clean.startswith("session_"):
        return f"cse_{clean[len('session_'):]}"
    return clean


def _read_json_dict(path: Path) -> dict[str, Any]:
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as exc:
        log.debug("claude cloud: could not read %s: %s", path, exc)
        return {}


def load_claude_cloud_auth(env: dict[str, str] | None = None) -> ClaudeCloudAuth | None:
    """Load the active Claude seat's OAuth bearer, org UUID and device token."""
    src = env if env is not None else os.environ
    raw_dir = (src.get("CLAUDE_CONFIG_DIR") or "").strip()
    config_dir = Path(raw_dir) if raw_dir else Path.home() / ".claude"

    bearer = (src.get("CLAUDE_CODE_OAUTH_TOKEN") or "").strip()
    if not bearer:
        try:
            from dodaios.claude_credentials import claude_login_in, keychain_bearer

            login = claude_login_in(config_dir)
            bearer = (login.access_token or "").strip()
            if login.status == "valid" and not bearer:
                bearer = (keychain_bearer(config_dir) or "").strip()
        except (OSError, ImportError, RuntimeError) as exc:
            log.debug("claude cloud auth probe failed: %s", exc)
    if not bearer:
        return None

    creds_data = _read_json_dict(config_dir / ".credentials.json")
    org_uuid = str(creds_data.get("organizationUuid") or "").strip()
    if not org_uuid:
        try:
            from dodaios.claude_auth import claude_account_file

            acct = _read_json_dict(claude_account_file(config_dir))
            oauth_acct = acct.get("oauthAccount")
            if isinstance(oauth_acct, dict):
                org_uuid = str(oauth_acct.get("organizationUuid") or "").strip()
        except (OSError, ImportError) as exc:
            log.debug("claude cloud org_uuid lookup skipped: %s", exc)

    device_token = (
        (src.get("CLAUDE_TRUSTED_DEVICE_TOKEN") or "").strip()
        or str(creds_data.get("trustedDeviceToken") or "").strip()
    )
    return ClaudeCloudAuth(
        access_token=bearer,
        org_uuid=org_uuid,
        trusted_device_token=device_token,
    )


async def fetch_latest_sequence_num(sid: str, auth: ClaudeCloudAuth | None) -> int | None:
    """Snapshot the newest ``sequence_num`` before sending a follow-up turn."""
    cse = to_cse_id(sid)
    if not cse or auth is None:
        return None
    url = f"{_API_BASE}/{urllib.parse.quote(cse, safe='')}/events?limit=1&sort_order=desc"
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
            resp = await client.get(url, headers=auth.headers())
            if resp.status_code != 200:
                log.debug("claude cloud high-water HTTP %s for %s", resp.status_code, cse)
                return None
            data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        log.debug("claude cloud high-water fetch failed for %s: %s", cse, exc)
        return None
    items = data.get("data") if isinstance(data, dict) else None
    if isinstance(items, list) and items and isinstance(items[0], dict):
        return _parse_seq(items[0].get("sequence_num")) or None
    return 0 if items == [] else None


async def send_claude_cloud_interrupt(sid: str, auth: ClaudeCloudAuth) -> None:
    """Best-effort interrupt of an active Claude Cloud turn on cancel."""
    cse = to_cse_id(sid)
    if not cse:
        return
    url = f"{_API_BASE}/{urllib.parse.quote(cse, safe='')}/events"
    body = {
        "session_id": cse,
        "events": [
            {
                "payload": {
                    "type": "control_request",
                    "request_id": str(uuid.uuid4()),
                    "request": {"subtype": "interrupt"},
                }
            }
        ],
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            await client.post(url, headers=auth.headers(client_platform=True), json=body)
    except httpx.HTTPError as exc:
        log.debug("claude cloud interrupt skipped for %s: %s", cse, exc)


def fetch_claude_cloud_status(
    sid: str, env: dict[str, str] | None = None
) -> tuple[str, str] | None:
    """Synchronously read ``(status, summary)`` from ``GET /v1/code/sessions/{cse_id}``."""
    auth = load_claude_cloud_auth(env)
    cse = to_cse_id(sid)
    if auth is None or not cse:
        return None
    url = f"{_API_BASE}/{urllib.parse.quote(cse, safe='')}"
    req = urllib.request.Request(url, headers=auth.headers(), method="GET")  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:  # noqa: S310
            raw = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        log.debug("claude cloud status fetch failed for %s: %s", cse, exc)
        return None
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        log.debug("claude cloud status JSON invalid for %s: %s", cse, exc)
        return None
    return _extract_session_status(parsed)


def _extract_session_status(parsed: Any) -> tuple[str, str]:
    if not isinstance(parsed, dict):
        return "active", ""
    raw_shape = parsed.get("response_shape")
    body = raw_shape if isinstance(raw_shape, dict) else parsed
    status = str(body.get("status") or "").lower()
    worker = str(body.get("worker_status") or "").lower()
    bucket = str(body.get("status_bucket") or "").lower()
    summary = ""
    meta = body.get("external_metadata")
    if isinstance(meta, dict):
        pts = meta.get("post_turn_summary")
        if isinstance(pts, dict):
            summary = str(pts.get("status_detail") or pts.get("status_category") or "").strip()
    if status == "archived":
        return "archived", summary
    if worker == "requires_action" or bucket == "blocked":
        return "requires_action", summary
    if worker == "running" or bucket == "working":
        return "running", summary
    if worker == "idle" or bucket == "completed":
        return "idle", summary
    return "active", summary


def _parse_seq(raw: Any) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        log.debug("claude cloud: non-integer sequence_num %r", raw)
        return 0


def _envelope_ts_ms(envelope: dict[str, Any]) -> int | None:
    """Parse an envelope's ``created_at`` / ``timestamp`` into epoch milliseconds."""
    for key in ("created_at", "timestamp"):
        raw = envelope.get(key)
        if isinstance(raw, int | float) and raw > 0:
            return int(raw * 1000) if raw < 10_000_000_000 else int(raw)
        if isinstance(raw, str) and raw.strip():
            try:
                dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
                return int(dt.timestamp() * 1000)
            except ValueError as exc:
                log.debug("claude cloud: unreadable timestamp %r: %s", raw, exc)
    return None


def _event_dedup_key(event: dict[str, Any]) -> tuple[Any, ...] | None:
    """Stable identity for one persisted agent-chat event of a single turn."""
    kind = str(event.get("kind") or "")
    p = event.get("payload")
    if not isinstance(p, dict):
        return None
    agent = str(p.get("agent_id") or "")
    if kind in {"tool_call", "tool_result"}:
        cid = p.get("call_id")
        return (kind, agent, str(cid)) if cid else None
    if kind in {"subagent_started", "subagent_finished"}:
        return (kind, agent) if agent else None
    if kind in {"assistant_text", "reasoning"}:
        mid = p.get("message_id")
        return (kind, agent, str(mid), str(p.get("text") or "")) if mid else None
    return _aux_dedup_key(kind, p)


def _aux_dedup_key(kind: str, p: dict[str, Any]) -> tuple[Any, ...] | None:
    if kind == "tool_summary":
        ids = tuple(str(i) for i in (p.get("call_ids") or []) if i)
        return (kind, str(p.get("summary") or ""), ids)
    if kind == "setup_step" and p.get("step"):
        return (kind, str(p["step"]))
    if kind == "compaction" and p.get("call_id"):
        return (kind, str(p["call_id"]), str(p.get("phase") or ""))
    if kind == "context_usage":
        return (kind, p.get("used"), p.get("window"), str(p.get("model") or ""))
    return None


class _EventDedup:
    """Prevents duplicate persisted events when reattaching after an abrupt shutdown."""

    def __init__(self, turn_id: str, history: list[dict[str, Any]] | None = None) -> None:
        self._seen: set[tuple[Any, ...]] = set()
        for event in history or ():
            payload = event.get("payload")
            if not isinstance(payload, dict):
                continue
            if str(payload.get("turn_id") or "") != turn_id:
                continue
            key = _event_dedup_key(event)
            if key is not None:
                self._seen.add(key)

    def should_skip(self, event: dict[str, Any]) -> bool:
        key = _event_dedup_key(event)
        if key is None:
            return False
        if key in self._seen:
            return True
        self._seen.add(key)
        return False


class _CloudStreamSession:
    """Mutable state while observing one Claude Cloud turn."""

    def __init__(
        self,
        handle: Any,
        sid: str,
        auth: ClaudeCloudAuth,
        env: dict[str, str],
        start_seq: int,
        session_url: str,
        new_session: bool,
        *,
        replay_upto: int = 0,
        on_seq: Callable[[int], None] | None = None,
        existing_history: list[dict[str, Any]] | None = None,
    ) -> None:
        self.handle = handle
        self.sid = sid
        self.cse_id = to_cse_id(sid)
        self.auth = auth
        self.env = env
        self.start_seq = start_seq
        self.last_seq = start_seq
        self.replay_upto = max(start_seq, replay_upto)
        self.on_seq = on_seq
        self.session_url = session_url
        self.new_session = new_session
        self.seen_seqs: set[int] = set()
        self.emitted_steps: set[str] = set()
        self.notified_action = False
        self.saw_any_event = False
        self.refreshed_auth = False
        self.last_activity = asyncio.get_running_loop().time()
        self.prev_envelope_ms: int | None = None
        self.dedup = _EventDedup(handle.turn_id, existing_history)
        self.st = _ClaudeState(turn_id=handle.turn_id, vendor_session=sid)

    async def emit_setup(self, step: str, **extra: str) -> None:
        if not self.new_session or step in self.emitted_steps or self.st.saw_result:
            return
        self.emitted_steps.add(step)
        payload: dict[str, Any] = {"turn_id": self.handle.turn_id, "step": step, **extra}
        ev = make_event("setup_step", payload)
        if not self.dedup.should_skip(ev):
            await self.handle.emit(ev)

    def _note_seq(self, seq: int) -> None:
        if seq <= 0 or self.on_seq is None:
            return
        try:
            self.on_seq(seq)
        except (OSError, RuntimeError, ValueError) as exc:
            log.debug("claude cloud on_seq hook failed for %s: %s", self.cse_id, exc)

    def _fill_reasoning_duration(self, ev: dict[str, Any], elapsed_ms: int | None) -> None:
        if ev.get("kind") != "reasoning" or elapsed_ms is None or elapsed_ms <= 0:
            return
        payload = ev.get("payload")
        if isinstance(payload, dict) and payload.get("duration_ms") is None:
            payload["duration_ms"] = elapsed_ms

    def _accept_seq(self, envelope: dict[str, Any], ephemeral: bool) -> tuple[bool, int, bool]:
        if ephemeral:
            return True, 0, False
        seq = _parse_seq(envelope.get("sequence_num"))
        if seq <= 0:
            return True, 0, False
        if seq <= self.start_seq or seq in self.seen_seqs:
            return False, seq, False
        self.seen_seqs.add(seq)
        self.last_seq = max(self.last_seq, seq)
        return True, seq, seq <= self.replay_upto

    def _advance_elapsed_ms(self, envelope: dict[str, Any]) -> int | None:
        ts_ms = _envelope_ts_ms(envelope)
        if ts_ms is None:
            return None
        prev = self.prev_envelope_ms
        self.prev_envelope_ms = ts_ms
        return max(0, ts_ms - prev) if prev is not None else None

    async def handle_envelope(self, envelope: dict[str, Any], *, ephemeral: bool = False) -> None:
        accepted, seq, replaying = self._accept_seq(envelope, ephemeral)
        if not accepted:
            return
        elapsed_ms = self._advance_elapsed_ms(envelope)
        payload = envelope.get("payload")
        if not isinstance(payload, dict):
            return
        self.saw_any_event = True
        self.last_activity = asyncio.get_running_loop().time()
        ptype = str(payload.get("type") or "")
        if ptype == "env_manager_log":
            if not replaying:
                await self._handle_env_log(payload)
            return
        if ptype == "control_request" and envelope.get("source") == "worker":
            if not replaying:
                await self._handle_worker_control_request()
            return
        if ptype == "system" and payload.get("subtype") == "init" and not replaying:
            await self.emit_setup("start", cli="Claude")
        events = translate_claude_line(payload, self.st)
        if replaying:
            return
        for ev in events:
            self._fill_reasoning_duration(ev, elapsed_ms)
            if not self.dedup.should_skip(ev):
                await self.handle.emit(ev)
        if seq > 0:
            self._note_seq(self.last_seq)

    async def _handle_env_log(self, payload: dict[str, Any]) -> None:
        raw_text = payload.get("message") or payload.get("text") or payload.get("data") or ""
        text = str(raw_text).lower()
        if any(tok in text for tok in ("clone", "cloning", "git", "repo", "fetch", "checkout")):
            await self.emit_setup("fetch", host="github.com")
        elif any(tok in text for tok in ("setup", "install", "prepare", "unpack", "env")):
            await self.emit_setup("unpack")
        else:
            await self.emit_setup("fetch", host="github.com")

    async def _handle_worker_control_request(self) -> None:
        if self.notified_action:
            return
        self.notified_action = True
        link = f" ({self.session_url})" if self.session_url else ""
        mid = f"cloud-action-{uuid.uuid4().hex[:8]}"
        msg = f"Claude Cloud is waiting for approval or input in the web session{link}."
        await self.handle.emit(
            make_event(
                "assistant_text",
                {"turn_id": self.handle.turn_id, "message_id": mid, "text": msg},
            )
        )

    async def handle_session_update(self, data: dict[str, Any]) -> None:
        conn = str(data.get("connection_status") or "").lower()
        worker = str(data.get("worker_status") or "").lower()
        if conn == "connecting":
            await self.emit_setup("fetch", host="github.com")
        elif conn == "connected" or worker == "running":
            await self.emit_setup("start", cli="Claude")

    def try_refresh_auth(self) -> bool:
        if self.refreshed_auth:
            return False
        self.refreshed_auth = True
        fresh = load_claude_cloud_auth(self.env)
        if fresh is None:
            return False
        self.auth = fresh
        return True

    def is_turn_done(self) -> bool:
        return self.st.saw_result and self.st.answered and not self.st.open_tasks

    def idle_for(self) -> float:
        return asyncio.get_running_loop().time() - self.last_activity


async def _fetch_paged_events(
    client: httpx.AsyncClient,
    ctx: _CloudStreamSession,
    *,
    cancel: asyncio.Event | None = None,
) -> int:
    """Catch up across all unread pages via ``GET .../events?sort_order=asc``."""
    base = f"{_API_BASE}/{urllib.parse.quote(ctx.cse_id, safe='')}/events"
    for _ in range(_MAX_CATCHUP_PAGES):
        if cancel is not None and cancel.is_set():
            return 200
        before_seq = ctx.last_seq
        params = "limit=100&sort_order=asc"
        if before_seq > 0:
            params = f"{params}&cursor={before_seq}"
        resp = await client.get(f"{base}?{params}", headers=ctx.auth.headers())
        if resp.status_code != 200:
            return resp.status_code
        body = resp.json()
        items = body.get("data") if isinstance(body, dict) else None
        if not isinstance(items, list) or not items:
            return 200
        for item in items:
            if isinstance(item, dict):
                await ctx.handle_envelope(item, ephemeral=False)
                if ctx.is_turn_done():
                    return 200
        has_more = bool(isinstance(body, dict) and body.get("has_more"))
        if ctx.last_seq <= before_seq or (not has_more and len(items) < 100):
            return 200
    return 200


def _collect_page_envelopes(items: list[Any], cursor: int, out: list[dict[str, Any]]) -> int:
    page_max = cursor
    for item in items:
        if not isinstance(item, dict):
            continue
        seq = _parse_seq(item.get("sequence_num"))
        if seq > cursor:
            out.append(item)
            page_max = max(page_max, seq)
    return page_max


async def fetch_all_claude_events(
    sid: str,
    auth: ClaudeCloudAuth | None,
    *,
    max_pages: int = 50,
    cancel: asyncio.Event | None = None,
) -> list[dict[str, Any]] | None:
    """Read ascending event envelopes for ``sid`` (used to recover legacy restarted turns)."""
    cse = to_cse_id(sid)
    if not cse or auth is None:
        return None
    base = f"{_API_BASE}/{urllib.parse.quote(cse, safe='')}/events"
    out: list[dict[str, Any]] = []
    cursor = 0
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
            for _ in range(max_pages):
                if cancel is not None and cancel.is_set():
                    break
                suffix = f"&cursor={cursor}" if cursor > 0 else ""
                resp = await client.get(
                    f"{base}?limit=100&sort_order=asc{suffix}", headers=auth.headers()
                )
                if resp.status_code != 200:
                    return out or None
                body = resp.json()
                items = body.get("data") if isinstance(body, dict) else None
                if not isinstance(items, list) or not items:
                    break
                page_max = _collect_page_envelopes(items, cursor, out)
                has_more = bool(isinstance(body, dict) and body.get("has_more"))
                if page_max <= cursor or (not has_more and len(items) < 100):
                    break
                cursor = page_max
    except (httpx.HTTPError, ValueError, OSError) as exc:
        log.debug("claude cloud event scan failed for %s: %s", cse, exc)
        return out or None
    return out


def _envelope_ids(envelope: dict[str, Any]) -> tuple[str, set[str]]:
    """Return ``(message_id, tool_use_ids)`` carried by one Claude envelope."""
    payload = envelope.get("payload")
    if not isinstance(payload, dict) or payload.get("type") != "assistant":
        return "", set()
    msg = payload.get("message")
    if not isinstance(msg, dict):
        return "", set()
    mid = str(msg.get("id") or "")
    calls: set[str] = set()
    content = msg.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("id"):
                calls.add(str(block["id"]))
    return mid, calls


def _history_turn_markers(
    history: list[dict[str, Any]], turn_id: str
) -> tuple[int, set[str], set[str]]:
    mids: set[str] = set()
    calls: set[str] = set()
    prior_turns = 0
    seen_target = False
    for ev in history:
        p = ev.get("payload") or {}
        tid = str(p.get("turn_id") or "")
        kind = ev.get("kind")
        if kind == "turn_started":
            if tid == turn_id:
                seen_target = True
            elif not seen_target:
                prior_turns += 1
            continue
        if tid != turn_id:
            continue
        if kind in {"assistant_text", "reasoning"} and p.get("message_id"):
            mids.add(str(p["message_id"]))
        elif kind == "tool_call" and p.get("call_id"):
            calls.add(str(p["call_id"]))
    return prior_turns, mids, calls


def _match_envelopes_by_markers(
    envelopes: list[dict[str, Any]], mids: set[str], calls: set[str]
) -> tuple[int, int] | None:
    first_idx = -1
    last_matched_seq = 0
    for idx, env in enumerate(envelopes):
        mid, env_calls = _envelope_ids(env)
        if (mid and mid in mids) or (env_calls & calls):
            if first_idx < 0:
                first_idx = idx
            last_matched_seq = max(last_matched_seq, _parse_seq(env.get("sequence_num")))
    if first_idx < 0:
        return None
    start_seq = 0
    for prev in reversed(envelopes[:first_idx]):
        payload = prev.get("payload")
        if isinstance(payload, dict) and payload.get("type") == "result":
            start_seq = _parse_seq(prev.get("sequence_num"))
            break
    return start_seq, last_matched_seq


def locate_claude_turn_window(
    envelopes: list[dict[str, Any]],
    history: list[dict[str, Any]],
    turn_id: str,
) -> tuple[int, int] | None:
    """Locate ``(start_seq, replay_upto)`` for ``turn_id`` from fetched cloud envelopes."""
    prior_turns, turn_mids, turn_calls = _history_turn_markers(history, turn_id)
    if turn_mids or turn_calls:
        matched = _match_envelopes_by_markers(envelopes, turn_mids, turn_calls)
        if matched is not None:
            return matched
    if prior_turns == 0:
        return 0, 0
    results_seen = 0
    for env in envelopes:
        payload = env.get("payload")
        if isinstance(payload, dict) and payload.get("type") == "result":
            results_seen += 1
            if results_seen == prior_turns:
                seq = _parse_seq(env.get("sequence_num"))
                return seq, seq
    return None


async def _fetch_session_status(
    client: httpx.AsyncClient, ctx: _CloudStreamSession
) -> tuple[str, str] | None:
    url = f"{_API_BASE}/{urllib.parse.quote(ctx.cse_id, safe='')}"
    try:
        resp = await client.get(url, headers=ctx.auth.headers())
        if resp.status_code == 401 and ctx.try_refresh_auth():
            resp = await client.get(url, headers=ctx.auth.headers())
        if resp.status_code != 200:
            return None
        return _extract_session_status(resp.json())
    except (httpx.HTTPError, ValueError, OSError) as exc:
        log.debug("claude cloud session status skipped for %s: %s", ctx.cse_id, exc)
        return None


async def _session_status(client: httpx.AsyncClient, ctx: _CloudStreamSession) -> str:
    """The session's status (``running``, ``idle``, ``archived`` ...), ``""`` when unknown."""
    info = await _fetch_session_status(client, ctx)
    return info[0] if info is not None else ""


async def _check_session_archived(client: httpx.AsyncClient, ctx: _CloudStreamSession) -> bool:
    return await _session_status(client, ctx) == "archived"


async def _still_working(client: httpx.AsyncClient, ctx: _CloudStreamSession) -> bool:
    """Whether to keep watching: events came lately, or the cloud says it works.

    A quiet stream alone ends nothing: the worker may run a long command. Only
    a turn that has been silent past :data:`_IDLE_LIMIT_S` and whose session
    no longer reports work is let go, so the thread never says "done" while
    the cloud still writes its answer.
    """
    if ctx.idle_for() < _IDLE_LIMIT_S:
        return True
    if await _session_status(client, ctx) in ("running", "requires_action"):
        ctx.last_activity = asyncio.get_running_loop().time()
        return True
    log.info("claude cloud: %s silent for %.0fs and not running", ctx.cse_id, ctx.idle_for())
    return False


async def _next_sse_line(lines_iter: Any, cancel: asyncio.Event | None) -> tuple[str | None, bool]:
    """Read one SSE line, returning immediately when ``cancel`` fires."""
    if cancel is None:
        try:
            return await lines_iter.__anext__(), False
        except StopAsyncIteration:  # normal end-of-stream from SSE async iterator
            return None, False
    if cancel.is_set():
        return None, True
    read_task = asyncio.create_task(lines_iter.__anext__())
    cancel_task = asyncio.create_task(cancel.wait())
    try:
        done, pending = await asyncio.wait(
            {read_task, cancel_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        if cancel_task in done:
            await asyncio.gather(read_task, return_exceptions=True)
            return None, True
        try:
            return read_task.result(), False
        except StopAsyncIteration:  # normal end-of-stream from SSE async iterator
            return None, False
    finally:
        for task in (read_task, cancel_task):
            if not task.done():
                task.cancel()


async def _consume_sse_once(
    client: httpx.AsyncClient,
    ctx: _CloudStreamSession,
    cancel: asyncio.Event | None,
) -> tuple[int, bool]:
    """Read one SSE connection until turn ends, cancel, or stream closes."""
    url = (
        f"{_API_BASE}/{urllib.parse.quote(ctx.cse_id, safe='')}"
        f"/events/stream?from_sequence_num={ctx.last_seq}"
    )
    headers = ctx.auth.headers(accept="text/event-stream")
    if ctx.last_seq > 0:
        headers["Last-Event-ID"] = str(ctx.last_seq)
    async with client.stream("GET", url, headers=headers) as resp:
        if resp.status_code != 200:
            return resp.status_code, False
        event_name = ""
        data_lines: list[str] = []
        lines_iter = resp.aiter_lines()
        while True:
            line, cancelled = await _next_sse_line(lines_iter, cancel)
            if cancelled:
                return 200, True
            if line is None:
                break
            if line == "":
                if data_lines:
                    await _dispatch_sse_frame(
                        client, ctx, event_name, "\n".join(data_lines), cancel=cancel
                    )
                    event_name = ""
                    data_lines = []
                    if ctx.is_turn_done():
                        return 200, False
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip(" "))
    return 200, False


async def _dispatch_sse_frame(
    client: httpx.AsyncClient,
    ctx: _CloudStreamSession,
    event_name: str,
    raw_data: str,
    *,
    cancel: asyncio.Event | None = None,
) -> None:
    if event_name == "catch_up_truncated":
        await _fetch_paged_events(client, ctx, cancel=cancel)
        return
    try:
        parsed = json.loads(raw_data)
    except ValueError:
        log.debug("claude cloud SSE skipped non-JSON frame (%s)", event_name)
        return
    if not isinstance(parsed, dict):
        return
    if event_name == "session_update":
        await ctx.handle_session_update(parsed)
    elif event_name == "ephemeral_event":
        await ctx.handle_envelope(parsed, ephemeral=True)
    elif event_name in ("client_event", ""):
        await ctx.handle_envelope(parsed, ephemeral=False)


async def _sleep_wait(
    delay: float,
    cancel: asyncio.Event | None,
    wake: asyncio.Event | None = None,
) -> str:
    """Sleep up to ``delay`` seconds; returns ``'cancel' | 'wake' | 'timeout'``."""
    if cancel is not None and cancel.is_set():
        return "cancel"
    if wake is not None and wake.is_set():
        wake.clear()
        return "wake"
    if cancel is None and wake is None:
        await asyncio.sleep(delay)
        return "timeout"
    tasks: dict[str, asyncio.Task[bool]] = {}
    if cancel is not None:
        tasks["cancel"] = asyncio.create_task(cancel.wait())
    if wake is not None:
        tasks["wake"] = asyncio.create_task(wake.wait())
    try:
        done, pending = await asyncio.wait(
            tasks.values(), timeout=delay, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        if "cancel" in tasks and tasks["cancel"] in done:
            return "cancel"
        if "wake" in tasks and tasks["wake"] in done:
            if wake is not None:
                wake.clear()
            return "wake"
        return "timeout"
    finally:
        for task in tasks.values():
            if not task.done():
                task.cancel()


async def _sleep_cancel(delay: float, cancel: asyncio.Event | None) -> bool:
    return (await _sleep_wait(delay, cancel)) == "cancel"


async def _wait_backoff(
    delay: float,
    cancel: asyncio.Event | None,
    wake: asyncio.Event | None = None,
) -> bool:
    if wake is None:
        return await _sleep_cancel(delay, cancel)
    return (await _sleep_wait(delay, cancel, wake)) == "cancel"


async def _poll_until_done(
    client: httpx.AsyncClient,
    ctx: _CloudStreamSession,
    cancel: asyncio.Event | None,
    *,
    wake: asyncio.Event | None = None,
) -> tuple[bool, bool]:
    """Fallback polling loop when SSE is unavailable. Returns ``(ok, cancelled)``."""
    delay = _POLL_INITIAL_S
    idle_polls = 0
    while await _still_working(client, ctx):
        if cancel is not None and cancel.is_set():
            return True, True
        before_seq = ctx.last_seq
        try:
            code = await _fetch_paged_events(client, ctx, cancel=cancel)
        except (httpx.HTTPError, ValueError, OSError) as exc:
            log.debug("claude cloud poll error: %s", exc)
            code = 500
        if code == 401 and ctx.try_refresh_auth():
            continue
        if code in (401, 403, 404) and not ctx.saw_any_event:
            return False, False
        if ctx.is_turn_done():
            return True, False
        if ctx.last_seq > before_seq:
            idle_polls = 0
            delay = _POLL_INITIAL_S
        status_info = await _fetch_session_status(client, ctx)
        if status_info is not None:
            status = status_info[0]
            if status == "archived":
                return True, False
            if status == "requires_action":
                await ctx._handle_worker_control_request()
            if status == "idle":
                idle_polls += 1
                if idle_polls >= 2 and (ctx.st.saw_result or ctx.saw_any_event):
                    return True, False
        if await _wait_backoff(delay, cancel, wake):
            return True, True
        delay = min(delay * 1.3, _POLL_MAX_S)
    return True, False


async def _run_poll_fallback(
    client: httpx.AsyncClient,
    ctx: _CloudStreamSession,
    sid: str,
    cancel: asyncio.Event | None,
    *,
    wake: asyncio.Event | None = None,
) -> ClaudeStreamOutcome | None:
    ok, poll_cancel = await _poll_until_done(client, ctx, cancel, wake=wake)
    if poll_cancel:
        await send_claude_cloud_interrupt(sid, ctx.auth)
        return ClaudeStreamOutcome(streamed=True, status="cancelled")
    if not ok:
        return ClaudeStreamOutcome(streamed=False)
    return None


async def _cancel_and_interrupt(sid: str, auth: ClaudeCloudAuth) -> ClaudeStreamOutcome:
    await send_claude_cloud_interrupt(sid, auth)
    return ClaudeStreamOutcome(streamed=True, status="cancelled")


def _build_stream_outcome(ctx: _CloudStreamSession) -> ClaudeStreamOutcome:
    return ClaudeStreamOutcome(
        streamed=True,
        status=ctx.st.status if ctx.st.saw_result else "done",
        error=ctx.st.error,
        usage=dict(ctx.st.usage),
        cost_usd=ctx.st.cost_usd,
    )


async def _reattach_status_is_done(
    client: httpx.AsyncClient,
    ctx: _CloudStreamSession,
    cancel: asyncio.Event | None,
) -> bool:
    status_info = await _fetch_session_status(client, ctx)
    if status_info is None:
        return False
    status = status_info[0]
    if status == "archived":
        return True
    if status == "requires_action":
        await ctx._handle_worker_control_request()
        return False
    if status != "idle":
        return False
    before = ctx.last_seq
    await _fetch_paged_events(client, ctx, cancel=cancel)
    return ctx.is_turn_done() or (
        ctx.last_seq == before
        and (ctx.st.saw_result or ctx.saw_any_event or ctx.replay_upto > 0)
    )


async def _catch_up_on_reattach(
    client: httpx.AsyncClient,
    ctx: _CloudStreamSession,
    sid: str,
    cancel: asyncio.Event | None,
    wake: asyncio.Event | None,
) -> tuple[bool, ClaudeStreamOutcome | None]:
    """Catch up missed cloud events on reattach; retries while offline until reachable.

    Returns ``(done, early_outcome)`` where ``done=True`` means no SSE loop is needed.
    """
    delay = _POLL_INITIAL_S
    while ctx.idle_for() < _IDLE_LIMIT_S:
        if cancel is not None and cancel.is_set():
            return True, await _cancel_and_interrupt(sid, ctx.auth)
        try:
            code = await _fetch_paged_events(client, ctx, cancel=cancel)
        except (httpx.HTTPError, OSError, ValueError) as exc:
            log.debug("claude cloud reattach waiting for network on %s: %s", ctx.cse_id, exc)
            code = 503
        if code == 401 and ctx.try_refresh_auth():
            continue
        if code in (401, 403, 404):
            return True, ClaudeStreamOutcome(streamed=False)
        if code >= 500:
            if await _wait_backoff(delay, cancel, wake):
                return True, await _cancel_and_interrupt(sid, ctx.auth)
            delay = min(delay * 1.6, _RECONNECT_MAX_S)
            continue
        if ctx.is_turn_done() or await _reattach_status_is_done(client, ctx, cancel):
            return True, None
        return False, None
    return True, None


async def _stream_sse_loop(
    client: httpx.AsyncClient,
    ctx: _CloudStreamSession,
    sid: str,
    cancel: asyncio.Event | None,
    wake: asyncio.Event | None,
) -> ClaudeStreamOutcome | None:
    sse_failures = 0
    while not ctx.is_turn_done() and await _still_working(client, ctx):
        if cancel is not None and cancel.is_set():
            return await _cancel_and_interrupt(sid, ctx.auth)
        try:
            code, cancelled = await _consume_sse_once(client, ctx, cancel)
        except (httpx.HTTPError, OSError) as exc:
            log.debug("claude cloud SSE reconnect for %s: %s", ctx.cse_id, exc)
            sse_failures += 1
            if sse_failures >= _MAX_SSE_RETRIES:
                return await _run_poll_fallback(client, ctx, sid, cancel, wake=wake)
            if await _wait_backoff(2.0, cancel, wake):
                return await _cancel_and_interrupt(sid, ctx.auth)
            continue
        if cancelled:
            return await _cancel_and_interrupt(sid, ctx.auth)
        if code == 401 and ctx.try_refresh_auth():
            continue
        if code in (401, 403, 404, 405, 501):
            return await _run_poll_fallback(client, ctx, sid, cancel, wake=wake)
        if not ctx.is_turn_done():
            if await _check_session_archived(client, ctx):
                break
            if await _wait_backoff(1.5, cancel, wake):
                return await _cancel_and_interrupt(sid, ctx.auth)
    return None


async def stream_claude_cloud_turn(
    handle: Any,
    *,
    sid: str,
    auth: ClaudeCloudAuth,
    env: dict[str, str],
    start_seq: int,
    session_url: str,
    cancel: asyncio.Event | None,
    new_session: bool,
    replay_upto: int = 0,
    on_seq: Callable[[int], None] | None = None,
    existing_history: list[dict[str, Any]] | None = None,
    reattach: bool = False,
    wake: asyncio.Event | None = None,
) -> ClaudeStreamOutcome:
    """Observe a Claude Cloud session until the current turn finishes."""
    ctx = _CloudStreamSession(
        handle,
        sid,
        auth,
        env,
        start_seq,
        session_url,
        new_session,
        replay_upto=replay_upto,
        on_seq=on_seq,
        existing_history=existing_history,
    )
    if not reattach:
        await ctx.emit_setup("connect", where="Claude Cloud")
    timeout = httpx.Timeout(connect=15.0, read=_SSE_READ_TIMEOUT_S, write=15.0, pool=15.0)

    async with httpx.AsyncClient(timeout=timeout) as client:
        if reattach:
            finished, early = await _catch_up_on_reattach(client, ctx, sid, cancel, wake)
            if early is not None:
                return early
            if finished:
                return _build_stream_outcome(ctx)
        early = await _stream_sse_loop(client, ctx, sid, cancel, wake)
        if early is not None:
            return early

    if not ctx.saw_any_event and not ctx.st.saw_result and not reattach:
        return ClaudeStreamOutcome(streamed=False)
    return _build_stream_outcome(ctx)
