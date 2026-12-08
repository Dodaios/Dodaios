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
from dataclasses import dataclass, field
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
_MAX_SSE_RETRIES: Final[int] = 4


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
    ) -> None:
        self.handle = handle
        self.sid = sid
        self.cse_id = to_cse_id(sid)
        self.auth = auth
        self.env = env
        self.start_seq = start_seq
        self.last_seq = start_seq
        self.session_url = session_url
        self.new_session = new_session
        self.seen_seqs: set[int] = set()
        self.emitted_steps: set[str] = set()
        self.notified_action = False
        self.saw_any_event = False
        self.refreshed_auth = False
        self.last_activity = asyncio.get_running_loop().time()
        self.st = _ClaudeState(turn_id=handle.turn_id, vendor_session=sid)

    async def emit_setup(self, step: str, **extra: str) -> None:
        if not self.new_session or step in self.emitted_steps or self.st.saw_result:
            return
        self.emitted_steps.add(step)
        payload: dict[str, Any] = {"turn_id": self.handle.turn_id, "step": step, **extra}
        await self.handle.emit(make_event("setup_step", payload))

    async def handle_envelope(self, envelope: dict[str, Any], *, ephemeral: bool = False) -> None:
        if not ephemeral:
            seq = _parse_seq(envelope.get("sequence_num"))
            if seq > 0:
                if seq <= self.start_seq or seq in self.seen_seqs:
                    return
                self.seen_seqs.add(seq)
                self.last_seq = max(self.last_seq, seq)
        payload = envelope.get("payload")
        if not isinstance(payload, dict):
            return
        self.saw_any_event = True
        self.last_activity = asyncio.get_running_loop().time()
        ptype = str(payload.get("type") or "")
        if ptype == "env_manager_log":
            await self._handle_env_log(payload)
            return
        if ptype == "control_request" and envelope.get("source") == "worker":
            await self._handle_worker_control_request()
            return
        if ptype == "system" and payload.get("subtype") == "init":
            await self.emit_setup("start", cli="Claude")
        for ev in translate_claude_line(payload, self.st):
            await self.handle.emit(ev)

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


async def _fetch_paged_events(client: httpx.AsyncClient, ctx: _CloudStreamSession) -> int:
    """Catch up via ``GET .../events?sort_order=asc&cursor={last_seq}``."""
    base = f"{_API_BASE}/{urllib.parse.quote(ctx.cse_id, safe='')}/events"
    params = "limit=100&sort_order=asc"
    if ctx.last_seq > 0:
        params = f"{params}&cursor={ctx.last_seq}"
    resp = await client.get(f"{base}?{params}", headers=ctx.auth.headers())
    if resp.status_code != 200:
        return resp.status_code
    body = resp.json()
    items = body.get("data") if isinstance(body, dict) else None
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                await ctx.handle_envelope(item, ephemeral=False)
    return 200


async def _session_status(client: httpx.AsyncClient, ctx: _CloudStreamSession) -> str:
    """The session's status (``running``, ``idle``, ``archived`` ...), "" when unknown."""
    url = f"{_API_BASE}/{urllib.parse.quote(ctx.cse_id, safe='')}"
    try:
        resp = await client.get(url, headers=ctx.auth.headers())
        if resp.status_code != 200:
            return ""
        status, _ = _extract_session_status(resp.json())
        return status
    except (httpx.HTTPError, ValueError) as exc:
        log.debug("claude cloud session check skipped: %s", exc)
        return ""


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
        async for line in resp.aiter_lines():
            if cancel is not None and cancel.is_set():
                return 200, True
            if line == "":
                if data_lines:
                    await _dispatch_sse_frame(client, ctx, event_name, "\n".join(data_lines))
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
) -> None:
    if event_name == "catch_up_truncated":
        await _fetch_paged_events(client, ctx)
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


async def _poll_until_done(
    client: httpx.AsyncClient,
    ctx: _CloudStreamSession,
    cancel: asyncio.Event | None,
) -> tuple[bool, bool]:
    """Fallback polling loop when SSE is unavailable. Returns ``(ok, cancelled)``."""
    delay = _POLL_INITIAL_S
    while await _still_working(client, ctx):
        if cancel is not None and cancel.is_set():
            return True, True
        try:
            code = await _fetch_paged_events(client, ctx)
        except (httpx.HTTPError, ValueError) as exc:
            log.debug("claude cloud poll error: %s", exc)
            code = 500
        if code == 401 and ctx.try_refresh_auth():
            continue
        if code in (401, 403, 404) and not ctx.saw_any_event:
            return False, False
        if ctx.is_turn_done():
            return True, False
        if await _check_session_archived(client, ctx):
            return True, False
        if await _sleep_cancel(delay, cancel):
            return True, True
        delay = min(delay * 1.3, _POLL_MAX_S)
    return True, False


async def _sleep_cancel(delay: float, cancel: asyncio.Event | None) -> bool:
    if cancel is None:
        await asyncio.sleep(delay)
        return False
    if cancel.is_set():
        return True
    try:
        await asyncio.wait_for(cancel.wait(), timeout=delay)
        return True
    except TimeoutError:
        log.debug("claude cloud wait interval elapsed (%.1fs)", delay)
        return False


async def _run_poll_fallback(
    client: httpx.AsyncClient,
    ctx: _CloudStreamSession,
    sid: str,
    cancel: asyncio.Event | None,
) -> ClaudeStreamOutcome | None:
    ok, poll_cancel = await _poll_until_done(client, ctx, cancel)
    if poll_cancel:
        await send_claude_cloud_interrupt(sid, ctx.auth)
        return ClaudeStreamOutcome(streamed=True, status="cancelled")
    if not ok:
        return ClaudeStreamOutcome(streamed=False)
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
) -> ClaudeStreamOutcome:
    """Observe a Claude Cloud session until the current turn finishes."""
    ctx = _CloudStreamSession(handle, sid, auth, env, start_seq, session_url, new_session)
    await ctx.emit_setup("connect", where="Claude Cloud")
    timeout = httpx.Timeout(connect=15.0, read=_SSE_READ_TIMEOUT_S, write=15.0, pool=15.0)
    sse_failures = 0

    async with httpx.AsyncClient(timeout=timeout) as client:
        while not ctx.is_turn_done() and await _still_working(client, ctx):
            if cancel is not None and cancel.is_set():
                await send_claude_cloud_interrupt(sid, ctx.auth)
                return ClaudeStreamOutcome(streamed=True, status="cancelled")
            try:
                code, cancelled = await _consume_sse_once(client, ctx, cancel)
            except (httpx.HTTPError, OSError) as exc:
                log.debug("claude cloud SSE reconnect for %s: %s", ctx.cse_id, exc)
                sse_failures += 1
                if sse_failures >= _MAX_SSE_RETRIES:
                    early = await _run_poll_fallback(client, ctx, sid, cancel)
                    if early is not None:
                        return early
                    break
                if await _sleep_cancel(2.0, cancel):
                    await send_claude_cloud_interrupt(sid, ctx.auth)
                    return ClaudeStreamOutcome(streamed=True, status="cancelled")
                continue

            if cancelled:
                await send_claude_cloud_interrupt(sid, ctx.auth)
                return ClaudeStreamOutcome(streamed=True, status="cancelled")
            if code == 401 and ctx.try_refresh_auth():
                continue
            if code in (401, 403, 404, 405, 501):
                early = await _run_poll_fallback(client, ctx, sid, cancel)
                if early is not None:
                    return early
                break
            if not ctx.is_turn_done():
                if await _check_session_archived(client, ctx):
                    break
                if await _sleep_cancel(1.5, cancel):
                    await send_claude_cloud_interrupt(sid, ctx.auth)
                    return ClaudeStreamOutcome(streamed=True, status="cancelled")

    if not ctx.saw_any_event and not ctx.st.saw_result:
        return ClaudeStreamOutcome(streamed=False)
    return ClaudeStreamOutcome(
        streamed=True,
        status=ctx.st.status if ctx.st.saw_result else "done",
        error=ctx.st.error,
        usage=dict(ctx.st.usage),
        cost_usd=ctx.st.cost_usd,
    )
