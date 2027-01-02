"""Cursor agent planning and stream translator."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dodaios.agent_chat import dodaios_harness
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.context_window import window_from_result
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.permissions import (
    normalize_permission,
)
from dodaios.agent_chat.runner_cli.base import (
    _REMOTE_PLANNING,
    CLI_BINARIES,
    CliPlan,
    CliUnavailable,
    _argv_prompt,
    _cli_tool_summary,
    _identity_message,
    _resolved_cwd,
)
from dodaios.agent_chat.subagent_events import (
    is_spawn_tool,
    make_subagent_finished,
    make_subagent_started,
    parse_launch_receipt,
)
from dodaios.agent_chat.terminal_activity import TerminalActivity, exit_fields, terminal_fields
from dodaios.agent_chat.usage_telemetry import (
    LiveUsageTracker,
    normalize_usage,
    usage_context_tokens,
)


def cursor_argv_prefix() -> list[str]:
    if _REMOTE_PLANNING.get():
        binary = _rc._which(*CLI_BINARIES["cursor-cli"])
    else:
        from dodaios.workspace.cursor_cli import resolve_cursor_binary

        binary = resolve_cursor_binary()
    if not binary:
        raise CliUnavailable(
            "The Cursor CLI is not installed on this computer. It is now part of "
            "Grok Build: start a new thread and pick Grok Build."
        )
    return [binary]


def _has_third_party_cursor_mcps(work: Path) -> bool:
    """Return True if ``.cursor/mcp.json`` declares a command MCP server, whatever its name."""
    cfg_path = work / ".cursor" / "mcp.json"
    if not cfg_path.is_file():
        return False
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True  # unreadable/malformed config: fail closed
    return dodaios_harness.has_foreign_command_mcp(
        raw.get("mcpServers") if isinstance(raw, dict) else None
    )


def plan_cursor(
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    permission_mode: str,
    resume: str | None,
    identity: dodaios_harness.Identity | None = None,
) -> CliPlan:
    """Cursor CLI print mode: one prompt in, stream-json events out.

    ``-p`` / ``--print`` is the non-interactive path (scripts, CI, this chat).
    ``--force`` is what actually applies edits — without it print mode only
    proposes. Ask and Plan are ``--mode`` flags and do not take ``--force``,
    because those stances are supposed to leave the tree alone.
    """
    del effort  # Cursor has no effort flag.
    mode = normalize_permission("cursor-cli", permission_mode)
    prompt = _identity_message("cursor-cli", prompt, identity, resume)
    work = _resolved_cwd(cwd)
    after_turn = None
    mcp_mounted = False
    if identity is not None and not _REMOTE_PLANNING.get():
        mounted = dodaios_harness.install_cursor_jarvis_mcp(work, identity.session_id)
        if mounted is not None:
            _, after_turn = mounted
            mcp_mounted = True
    argv = [
        *_rc.cursor_argv_prefix(),
        "-p",
        "--output-format",
        "stream-json",
    ]
    if mcp_mounted and not _has_third_party_cursor_mcps(work):
        argv.append("--approve-mcps")
    if model:
        argv += ["--model", model]
    if mode == "plan":
        argv += ["--mode", "plan"]
    elif mode == "ask":
        argv += ["--mode", "ask"]
    else:
        argv += ["--force"]
    if resume:
        argv += ["--resume", resume]
    argv += ["--", _argv_prompt(argv, prompt)]
    env = _rc._registry_env("cursor", _rc._account_env("cursor"))
    if identity is not None and not _REMOTE_PLANNING.get():
        env = dodaios_harness.apply_env(env)
    return CliPlan(argv, env, None, "cursor", resume, after_turn=after_turn)


# ---------------------------------------------------------- cursor translation


@dataclass(slots=True)
class _CursorState:
    """Cursor CLI ``--output-format stream-json`` print-mode stream."""

    turn_id: str
    terminals: TerminalActivity = field(default_factory=TerminalActivity, init=False)
    vendor_session: str | None = None
    status: str = "done"
    error: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    emitted_text: bool = False
    result_text: str = ""
    tool_calls: set[str] = field(default_factory=set)
    spawn_calls: set[str] = field(default_factory=set)
    started_at: dict[str, float] = field(default_factory=dict)
    model: str = ""
    assistant_messages: int = 0
    usage_steps: int = 0
    usage_tracker: LiveUsageTracker | None = None


def _cursor_tracker(st: _CursorState) -> LiveUsageTracker:
    if st.usage_tracker is None:
        st.usage_tracker = LiveUsageTracker(
            turn_id=st.turn_id, runner="cursor-cli", context_model=st.model
        )
    elif st.model and not st.usage_tracker.context_model:
        st.usage_tracker.context_model = st.model
    return st.usage_tracker


def _cursor_context_numbers(
    raw_usage: dict[str, Any],
    norm: dict[str, int],
    st: _CursorState,
    *,
    ctx_win: int | None,
    cumulative: bool,
) -> tuple[int, int | None]:
    if ctx_win is None:
        raw_win = raw_usage.get("context_window") or raw_usage.get("contextWindow")
        if isinstance(raw_win, int | float) and raw_win > 0:
            ctx_win = int(raw_win)
    explicit_ctx = raw_usage.get("context_used") or raw_usage.get("context_tokens")
    if (
        isinstance(explicit_ctx, int | float)
        and not isinstance(explicit_ctx, bool)
        and explicit_ctx > 0
    ):
        return int(explicit_ctx), ctx_win
    if not cumulative or st.assistant_messages <= 1:
        return usage_context_tokens(norm, explicit_total=raw_usage.get("total_tokens")), ctx_win
    # Multi-step cumulative ``result.usage`` is a turn sum, not window fullness.
    return 0, ctx_win


def _cursor_usage_events(
    raw_usage: Any,
    st: _CursorState,
    *,
    step_id: str = "",
    model: str = "",
    model_usage: Any = None,
    cumulative: bool = False,
) -> list[dict[str, Any]]:
    if not isinstance(raw_usage, dict):
        return []
    norm = normalize_usage(raw_usage, input_includes_cache=False)
    if not norm:
        return []
    tracker = _cursor_tracker(st)
    resolved_model, ctx_win = window_from_result(
        model_usage, model or st.model, runner="cursor-cli"
    )
    ctx_used, ctx_win = _cursor_context_numbers(
        raw_usage, norm, st, ctx_win=ctx_win, cumulative=cumulative
    )
    active_model = resolved_model or model or st.model
    if cumulative:
        ev = tracker.note_cumulative_usage(
            norm,
            model=active_model,
            context_used=(ctx_used if tracker.context_used <= 0 and ctx_used > 0 else None),
            context_window=ctx_win,
        )
    else:
        st.usage_steps += 1
        ev = tracker.note_step_usage(
            step_id or f"cursor-step-{st.usage_steps}",
            norm,
            model=active_model,
            context_used=ctx_used or None,
            context_window=ctx_win,
        )
    st.usage.update(tracker.real_usage)
    return [ev] if ev is not None else []


_CURSOR_REASONING_TYPES = frozenset({"think", "thinking", "thought", "reasoning"})


def _cursor_message_text(message: Any) -> str:
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and str(block.get("type") or "") == "text":
            text = str(block.get("text") or "")
            if text:
                parts.append(text)
    return "".join(parts)


def _cursor_message_reasoning(message: Any) -> str:
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = str(block.get("type") or "").strip().lower()
        if btype in _CURSOR_REASONING_TYPES:
            thought = str(
                block.get("thinking") or block.get("text") or block.get("reasoning") or ""
            )
            if thought.strip():
                parts.append(thought)
    return "\n\n".join(parts)


def _cursor_tool_payload(tool_call: Any) -> tuple[str, dict[str, Any], Any]:
    """Name, args, and the inner payload of one Cursor ``tool_call`` object."""
    if not isinstance(tool_call, dict):
        return "tool", {}, {}
    for key, payload in tool_call.items():
        if not isinstance(payload, dict):
            continue
        if key.endswith("ToolCall"):
            name = key[: -len("ToolCall")] or "tool"
            params = payload.get("args")
            return name, params if isinstance(params, dict) else {}, payload
        if key == "function":
            raw_args = payload.get("arguments")
            args: dict[str, Any]
            if isinstance(raw_args, dict):
                args = raw_args
            elif isinstance(raw_args, str):
                try:
                    parsed = json.loads(raw_args)
                except ValueError:
                    parsed = {"arguments": raw_args}
                args = parsed if isinstance(parsed, dict) else {"arguments": parsed}
            else:
                args = {}
            return str(payload.get("name") or "tool"), args, payload
    return "tool", {}, {}


def _cursor_tool_output(payload: dict[str, Any]) -> tuple[str, bool]:
    result = payload.get("result")
    if not isinstance(result, dict):
        return "", False
    if "success" in result:
        success = result.get("success")
        if isinstance(success, dict):
            for key in ("content", "path"):
                val = success.get(key)
                if isinstance(val, str) and val.strip():
                    return val, False
            return json.dumps(success, ensure_ascii=False), False
        return str(success or "done"), False
    if "error" in result or "failure" in result:
        err = result.get("error") or result.get("failure")
        return str(err or "failed"), True
    return json.dumps(result, ensure_ascii=False), False


def _cursor_shell_result(name: str, payload: Any) -> dict[str, Any]:
    if name.lower() not in {"shell", "bash", "run_terminal_cmd"}:
        return {}
    result = payload.get("result") if isinstance(payload, dict) else None
    data = result.get("success") if isinstance(result, dict) else None
    return data if isinstance(data, dict) else {}


def _cursor_tool_events(obj: dict[str, Any], st: _CursorState) -> list[dict[str, Any]]:
    """Translate one Cursor ``tool_call`` line into ``tool_*`` and ``subagent_*`` events."""
    out: list[dict[str, Any]] = []
    call_id = str(obj.get("call_id") or uuid.uuid4().hex)
    name, args, payload = _cursor_tool_payload(obj.get("tool_call"))
    subtype = str(obj.get("subtype") or "")
    if subtype != "completed" and call_id not in st.tool_calls:
        st.tool_calls.add(call_id)
        st.started_at[call_id] = time.perf_counter()
        out.append(
            make_event(
                "tool_call",
                {
                    "turn_id": st.turn_id,
                    "call_id": call_id,
                    "name": name,
                    "input": args,
                    "summary": _cli_tool_summary(name, args)
                    or str(args.get("path") or "")[:200],
                },
            )
        )
        if is_spawn_tool(name):
            st.spawn_calls.add(call_id)
            out.append(make_subagent_started(st.turn_id, call_id, args))
    data = _cursor_shell_result(name, payload)
    if subtype == "completed":
        st.terminals.clear(call_id)
        output, is_error = _cursor_tool_output(payload if isinstance(payload, dict) else {})
        started = st.started_at.get(call_id)
        duration_ms = int((time.perf_counter() - started) * 1000) if started else None
        out.append(
            make_event(
                "tool_result",
                {
                    "turn_id": st.turn_id,
                    "call_id": call_id,
                    "output": output or ("failed" if is_error else "done"),
                    "is_error": is_error,
                    "duration_ms": duration_ms,
                    **exit_fields(data.get("exitCode")),
                    **terminal_fields(data),
                },
            )
        )
        if call_id in st.spawn_calls:
            is_receipt, child_id = parse_launch_receipt(output)
            if is_receipt:
                out.append(
                    make_subagent_started(
                        st.turn_id, call_id, args, background=True, thread_id=child_id
                    )
                )
            else:
                out.append(
                    make_subagent_finished(
                        st.turn_id,
                        call_id,
                        is_error=is_error,
                        summary=output,
                        duration_ms=duration_ms,
                    )
                )
    elif data:
        out.extend(st.terminals.preview(st.turn_id, call_id, data.get("stdout"), metadata=data))
    return out


def _cursor_thinking_events(
    obj: dict[str, Any], sid: Any, st: _CursorState
) -> list[dict[str, Any]]:
    text = str(obj.get("text") or obj.get("thinking") or "")
    subtype = str(obj.get("subtype") or "").strip().lower()
    if subtype == "delta" and text:
        out = [make_event("reasoning_delta", {"turn_id": st.turn_id, "text": text})]
        usage_ev = _cursor_tracker(st).note_stream_text(text)
        if usage_ev is not None:
            out.append(usage_ev)
        return out
    if text.strip():
        out = [
            make_event(
                "reasoning",
                {
                    "turn_id": st.turn_id,
                    "message_id": str(obj.get("id") or sid or uuid.uuid4().hex),
                    "text": text,
                    "duration_ms": None,
                },
            )
        ]
        usage_ev = _cursor_tracker(st).note_stream_text(text)
        if usage_ev is not None:
            out.append(usage_ev)
        return out
    return []


def _cursor_assistant_events(
    obj: dict[str, Any], sid: Any, st: _CursorState
) -> list[dict[str, Any]]:
    # Partial-output duplicates: a pre-tool flush carries ``model_call_id``
    # and a final flush has no ``timestamp_ms``. Complete messages (the
    # default without ``--stream-partial-output``) have neither extra
    # field and are the ones we keep.
    if "model_call_id" in obj or "timestamp_ms" in obj:
        return []
    st.assistant_messages += 1
    out: list[dict[str, Any]] = []
    mid = str(sid or uuid.uuid4().hex)
    message = obj.get("message")
    msg_model = str(message.get("model") or "") if isinstance(message, dict) else ""
    if msg_model:
        st.model = msg_model
    raw_usage = (
        message.get("usage")
        if isinstance(message, dict) and isinstance(message.get("usage"), dict)
        else obj.get("usage")
    )
    out.extend(_cursor_usage_events(raw_usage, st, step_id=mid, model=msg_model))
    reasoning = _cursor_message_reasoning(message)
    if reasoning.strip():
        out.append(
            make_event(
                "reasoning",
                {
                    "turn_id": st.turn_id,
                    "message_id": mid,
                    "text": reasoning,
                    "duration_ms": None,
                },
            )
        )
    text = _cursor_message_text(message)
    if not text.strip():
        if reasoning.strip():
            usage_ev = _cursor_tracker(st).note_stream_text(reasoning)
            if usage_ev is not None:
                out.append(usage_ev)
        return out
    st.emitted_text = True
    st.result_text = text
    st.status, st.error = "done", None
    out.append(
        make_event(
            "assistant_text",
            {"turn_id": st.turn_id, "message_id": mid, "text": text},
        )
    )
    usage_ev = _cursor_tracker(st).note_stream_chars(len(text) + len(reasoning))
    if usage_ev is not None:
        out.append(usage_ev)
    return out


def _cursor_result_events(
    obj: dict[str, Any], sid: Any, st: _CursorState
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if sid:
        st.vendor_session = str(sid)
    out.extend(
        _cursor_usage_events(
            obj.get("usage") or obj.get("token_usage"),
            st,
            model=str(obj.get("model") or st.model),
            model_usage=obj.get("modelUsage"),
            cumulative=True,
        )
    )
    ctx_ev = _cursor_tracker(st).finish_context_event()
    if ctx_ev is not None:
        out.append(ctx_ev)
    is_error = bool(obj.get("is_error")) or str(obj.get("subtype") or "") != "success"
    result = str(obj.get("result") or "")
    if result.strip():
        st.result_text = result
        if not st.emitted_text:
            st.emitted_text = True
            out.append(
                make_event(
                    "assistant_text",
                    {
                        "turn_id": st.turn_id,
                        "message_id": str(sid or uuid.uuid4().hex),
                        "text": result,
                        **({"from_error": True} if is_error else {}),
                    },
                )
            )
    if is_error:
        st.status = "error"
        st.error = result or "Cursor CLI reported an error"
    else:
        st.status, st.error = "done", None
    return out


def translate_cursor_line(obj: dict[str, Any], st: _CursorState) -> list[dict[str, Any]]:
    """One Cursor print-mode stream-json object -> agent-chat events.

    Shape (Cursor docs, ``--output-format stream-json``): ``system`` init,
    ``assistant`` messages (complete between tool calls), ``tool_call``
    started/completed, terminal ``result``. Session id rides on every line.
    """
    kind = str(obj.get("type") or "")
    sid = obj.get("session_id")
    if sid and not st.vendor_session:
        st.vendor_session = str(sid)
    if kind in {"system", "user"}:
        if kind == "system" and isinstance(obj.get("model"), str) and obj["model"]:
            st.model = obj["model"]
        return []
    if kind == "usage":
        return _cursor_usage_events(
            obj.get("usage") or obj, st, model=str(obj.get("model") or st.model)
        )
    if kind == "thinking":
        return _cursor_thinking_events(obj, sid, st)
    if kind == "assistant":
        return _cursor_assistant_events(obj, sid, st)
    if kind == "tool_call":
        return _cursor_tool_events(obj, st)
    if kind == "result":
        return _cursor_result_events(obj, sid, st)
    return []
