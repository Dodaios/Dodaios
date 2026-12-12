"""Live WebSocket telemetry stream for the 3D Factory.

    WS /api/agent-chat/factory/stream?limit=

Streams real-time coding-thread activity from every supported runner (all CLI
runners and ACP runtimes) onto one multiplexed socket so the 3D Factory can
physically print every generated token/word, dispatch archive scout drones on
reads, animate 6-axis assembly arms on file edits, deploy sub-agent robots on
``subagent_started``, run compiler/QA sweeps on verification commands, and
operate human-in-the-loop approval gates with sub-50 ms latency.

Initial frame::

    {"type": "snapshot", "generated_ms": <ms>, "orders": [<FactoryOrder>, ...]}

Subsequent frames::

    {"type": "live", "session_id": ..., "ts_ms": ..., "seq": ..., "kind": ..., ...}
    {"type": "order_update", "generated_ms": <ms>, "order": <FactoryOrder>}
    {"type": "ping"}
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Final

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from dodaios.agent_chat.events import PLAN_TOOL, now_ms
from dodaios.agent_chat.factory_orders import check_kind, command_of, diff_paths, is_diff_tool
from dodaios.agent_chat.media import is_inspection_tool
from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes import factory as _factory

router = APIRouter()

_QUEUE_MAX: Final[int] = 512
_MAX_DELTA_CHARS: Final[int] = 512
_MAX_EDIT_LINES: Final[int] = 24
_MAX_LINE_CHARS: Final[int] = 120
_DEFAULT_LIMIT: Final[int] = 12
_MAX_LIMIT: Final[int] = 24
_PLAN_TOOLS: Final = re.compile(r"^(update_plan|todo_?write|write_todos)$", re.I)
_READ_PATH_KEYS: Final[tuple[str, ...]] = (
    "file_path",
    "path",
    "filePath",
    "AbsolutePath",
    "TargetFile",
    "DirectoryPath",
    "SearchPath",
    "pattern",
    "query",
)
_ORDER_MILESTONE_KINDS: Final[frozenset[str]] = frozenset(
    {
        "turn_started",
        "turn_finished",
        "tool_result",
        "approval_required",
        "approval_resolved",
        "question_required",
        "question_resolved",
        "plan_ready",
        "plan_resolved",
        "conversation_cleared",
    }
)


def _extract_edit_lines(tool_input: Any) -> list[dict[str, str]]:
    """Extract compact ``+``/``-`` preview lines from an editing tool call."""
    if not isinstance(tool_input, dict):
        return []
    out: list[dict[str, str]] = []
    old_raw = (
        tool_input.get("old_string")
        or tool_input.get("old_str")
        or tool_input.get("old_text")
        or tool_input.get("TargetContent")
    )
    new_raw = (
        tool_input.get("new_string")
        or tool_input.get("new_str")
        or tool_input.get("new_text")
        or tool_input.get("ReplacementContent")
        or tool_input.get("content")
        or tool_input.get("CodeContent")
        or tool_input.get("file_text")
    )
    if isinstance(old_raw, str):
        for line in old_raw.splitlines():
            text = line.strip()
            if text:
                out.append({"op": "del", "text": text[:_MAX_LINE_CHARS]})
                if len(out) >= _MAX_EDIT_LINES // 2:
                    break
    if isinstance(new_raw, str):
        for line in new_raw.splitlines():
            text = line.strip()
            if text:
                out.append({"op": "add", "text": text[:_MAX_LINE_CHARS]})
                if len(out) >= _MAX_EDIT_LINES:
                    break
    return out


def _read_target(tool_input: Any) -> str:
    if not isinstance(tool_input, dict):
        return ""
    for key in _READ_PATH_KEYS:
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()[:240]
    return ""


def _classify_tool_call(name: str, tool_input: Any) -> tuple[str, str, str, str]:
    """Return ``(category, path, command, check_type)`` for any runner's tool call."""
    clean = name.strip()
    if clean == PLAN_TOOL or _PLAN_TOOLS.match(clean):
        return "plan", "", "", ""
    if is_diff_tool(clean):
        paths = diff_paths(clean, tool_input)
        return "edit", paths[0] if paths else "", "", ""
    cmd = command_of(tool_input)
    if cmd:
        ck = check_kind(cmd)
        return ("check" if ck else "shell"), "", cmd[:200], ck
    if is_inspection_tool(clean):
        return "read", _read_target(tool_input), "", ""
    return "tool", _read_target(tool_input), "", ""


def _frame_token(base: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any] | None:
    text = str(payload.get("text") or "")[:_MAX_DELTA_CHARS]
    return {**base, "kind": "token", "text": text} if text else None


def _frame_thought(base: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    return {**base, "kind": "thought", "text": str(payload.get("text") or "")[:_MAX_DELTA_CHARS]}


def _frame_usage(base: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    raw_usage = payload.get("usage")
    usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
    return {
        **base,
        "kind": "usage",
        "input_tokens": int(usage.get("input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
    }


def _frame_tool_call(base: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "")
    tool_input = payload.get("input")
    category, path, cmd, check_type = _classify_tool_call(name, tool_input)
    frame: dict[str, Any] = {
        **base,
        "kind": "tool_start",
        "call_id": str(payload.get("call_id") or ""),
        "tool": name,
        "category": category,
        "path": path,
        "command": cmd,
        "check_type": check_type,
    }
    if category == "edit":
        frame["lines"] = _extract_edit_lines(tool_input)
    return frame


def _frame_tool_result(base: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    return {
        **base,
        "kind": "tool_done",
        "call_id": str(payload.get("call_id") or ""),
        "is_error": bool(payload.get("is_error")),
        "duration_ms": int(payload.get("duration_ms") or 0),
    }


def _frame_subagent(kind: str, base: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    return {
        **base,
        "kind": "subagent",
        "phase": kind.removeprefix("subagent_"),
        "description": str(payload.get("description") or "")[:160],
        "agent_type": str(payload.get("agent_type") or "")[:64],
        "activity": str(payload.get("activity") or payload.get("last_tool") or "")[:120],
        "status": str(payload.get("status") or ""),
    }


def _frame_gate_closed(kind: str, base: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    summary = str(payload.get("summary") or payload.get("name") or kind)[:160]
    return {**base, "kind": "gate", "open": False, "summary": summary}


def _frame_gate_open(base: dict[str, Any]) -> dict[str, Any]:
    return {**base, "kind": "gate", "open": True, "summary": ""}


def _frame_turn(kind: str, base: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    phase = "started" if kind == "turn_started" else "finished"
    return {**base, "kind": "turn", "phase": phase, "status": str(payload.get("status") or "")}


_SIMPLE_BUILDERS: Final = {
    "text_delta": _frame_token,
    "reasoning_started": _frame_thought,
    "reasoning_delta": _frame_thought,
    "usage_delta": _frame_usage,
    "tool_call": _frame_tool_call,
    "tool_result": _frame_tool_result,
}
_SUBAGENT_KINDS: Final = frozenset({"subagent_started", "subagent_progress", "subagent_finished"})
_GATE_CLOSED_KINDS: Final = frozenset({"approval_required", "question_required", "plan_ready"})
_GATE_OPEN_KINDS: Final = frozenset({"approval_resolved", "question_resolved", "plan_resolved"})
_TURN_KINDS: Final = frozenset({"turn_started", "turn_finished"})


def _translate_live_event(session_id: str, event: dict[str, Any]) -> dict[str, Any] | None:
    """Map one raw agent-chat event to a compact Factory live-stream frame."""
    kind = str(event.get("kind") or "")
    raw_payload = event.get("payload")
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
    base = {
        "type": "live",
        "session_id": session_id,
        "ts_ms": int(event.get("ts_ms") or now_ms()),
        "seq": int(event.get("seq") or 0),
        "agent_id": str(payload.get("agent_id") or ""),
    }

    builder = _SIMPLE_BUILDERS.get(kind)
    if builder is not None:
        return builder(base, payload)
    if kind in _SUBAGENT_KINDS:
        return _frame_subagent(kind, base, payload)
    if kind in _GATE_CLOSED_KINDS:
        return _frame_gate_closed(kind, base, payload)
    if kind in _GATE_OPEN_KINDS:
        return _frame_gate_open(base)
    if kind in _TURN_KINDS:
        return _frame_turn(kind, base, payload)
    return None


def _parse_limit(raw: str | None) -> int:
    try:
        val = int(raw or _DEFAULT_LIMIT)
    except ValueError:
        _r.log.debug("invalid factory stream limit %r; using default %d", raw, _DEFAULT_LIMIT)
        return _DEFAULT_LIMIT
    return max(1, min(_MAX_LIMIT, val))


def _enqueue_drop_oldest(
    queue: asyncio.Queue[tuple[str, dict[str, Any]]], item: tuple[str, dict[str, Any]]
) -> None:
    if queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            _r.log.debug("factory stream queue drained concurrently")
    try:
        queue.put_nowait(item)
    except asyncio.QueueFull:
        _r.log.debug("factory stream queue saturated; dropping transient event")


def _is_coding_thread(svc: Any, session_id: str, cache: dict[str, bool]) -> bool:
    cached = cache.get(session_id)
    if cached is not None:
        return cached
    session = svc.store.get_session(session_id)
    ok = session is not None and session.surface == _factory._THREAD_SURFACE  # noqa: SLF001
    if len(cache) > 512:
        cache.clear()
    cache[session_id] = ok
    return ok


async def _build_snapshot(svc: Any, limit: int) -> dict[str, Any]:
    sessions = await asyncio.to_thread(
        svc.store.list_sessions, limit=limit, surface=_factory._THREAD_SURFACE  # noqa: SLF001
    )
    orders = await asyncio.to_thread(lambda: [_factory._digest(svc, s) for s in sessions])  # noqa: SLF001
    return {"type": "snapshot", "generated_ms": now_ms(), "orders": orders}


async def _send_order_update(ws: WebSocket, svc: Any, session_id: str) -> None:
    session = await asyncio.to_thread(svc.store.get_session, session_id)
    if session is None or session.surface != _factory._THREAD_SURFACE:  # noqa: SLF001
        return
    digest = await asyncio.to_thread(_factory._digest, svc, session)  # noqa: SLF001
    await ws.send_json({"type": "order_update", "generated_ms": now_ms(), "order": digest})


@router.websocket("/factory/stream")
async def factory_live_stream(ws: WebSocket) -> None:
    """Multiplexed live event + order snapshot stream for the 3D Factory."""
    await ws.accept()
    svc = await asyncio.to_thread(_r._ws_service, ws)
    if svc is None:
        await ws.close(code=1011, reason="agent chat not ready")
        return

    limit = _parse_limit(ws.query_params.get("limit"))
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(maxsize=_QUEUE_MAX)
    surface_cache: dict[str, bool] = {}

    def on_event(session_id: str, event: dict[str, Any]) -> None:
        # Runs inline on the emitting path: only enqueue, never do I/O here.
        loop.call_soon_threadsafe(_enqueue_drop_oldest, queue, (session_id, event))

    svc.add_event_listener(on_event)
    try:
        await ws.send_json(await _build_snapshot(svc, limit))

        async def _reader() -> None:
            try:
                while True:
                    await ws.receive_text()
            except (WebSocketDisconnect, RuntimeError) as exc:
                _r.log.debug("factory stream reader ended: %s", exc)

        reader = asyncio.create_task(_reader())
        try:
            while not reader.done():
                getter = asyncio.ensure_future(queue.get())
                done, _ = await asyncio.wait(
                    {getter, reader}, timeout=_r._WS_PING_S, return_when=asyncio.FIRST_COMPLETED
                )
                if getter not in done:
                    getter.cancel()
                    if reader in done:
                        break
                    await ws.send_json({"type": "ping"})
                    continue
                session_id, raw_event = getter.result()
                is_coding = await asyncio.to_thread(
                    _is_coding_thread, svc, session_id, surface_cache
                )
                if not is_coding:
                    continue
                frame = _translate_live_event(session_id, raw_event)
                if frame is not None:
                    await ws.send_json(frame)
                if str(raw_event.get("kind") or "") in _ORDER_MILESTONE_KINDS:
                    await _send_order_update(ws, svc, session_id)
        finally:
            reader.cancel()
    except (WebSocketDisconnect, RuntimeError) as exc:
        _r.log.debug("factory stream disconnected: %s", exc)
    finally:
        svc.remove_event_listener(on_event)
