"""Kimi planning and stream translator."""

from __future__ import annotations

import functools
import json
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dodaios.agent_chat import app_tools, dodaios_harness
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.context_window_readers import parse_kimi_wire_usage
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.permissions import (
    normalize_permission,
)
from dodaios.agent_chat.runner_cli.base import (
    _PLAN_PREAMBLE,
    _REMOTE_PLANNING,
    CLI_BINARIES,
    CliPlan,
    CliUnavailable,
    _argv_prompt,
    _behind_shim,
    _cli_tool_summary,
    _identity_message,
    log,
)
from dodaios.agent_chat.runner_cli.claude_stream import _content_text
from dodaios.agent_chat.subagent_events import (
    is_spawn_tool,
    make_subagent_finished,
    make_subagent_started,
    parse_launch_receipt,
)
from dodaios.agent_chat.terminal_activity import TerminalActivity
from dodaios.agent_chat.usage_telemetry import (
    LiveUsageTracker,
    usage_context_tokens,
)


def kimi_argv_prefix() -> list[str]:
    binary = _rc._which(*CLI_BINARIES["kimi-cli"])
    if not binary:
        raise CliUnavailable("Kimi Code (kimi) is not installed or not on PATH.")
    return _behind_shim(binary, "kimi")


def _kimi_session_after(cwd: Path, started_at: float) -> str | None:
    """The session Kimi's print run in ``cwd`` created after ``started_at``.

    Kimi's stream names no session; its store does. The same search a pane
    runs for its own conversation — the newest session under this folder's
    bucket, created after the start, with content — through
    ``agent_sessions.discover``, so the two never disagree about where Kimi
    keeps a conversation.
    """
    try:
        from dodaios.agentic_ide import agent_sessions

        handle = agent_sessions.discover("kimi", str(cwd), started_at)
    except Exception as exc:  # noqa: BLE001 — a lost id costs one resume, not the turn
        log.debug("agent chat: kimi session discovery failed: %s", exc)
        return None
    return handle.id if handle is not None else None


def _own_mcp_config() -> list[str]:
    """The person's own Kimi tool servers as the flag that loads them, if there is a list."""
    from dodaios.workspace import agents

    home = {agents.KIMI_LEGACY: ".kimi", agents.KIMI_CURRENT: ".kimi-code"}.get(
        agents.generation_of("kimi") or ""
    )
    own = Path.home() / home / "mcp.json" if home else None
    return ["--mcp-config-file", str(own)] if own is not None and own.is_file() else []


def plan_kimi(
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    permission_mode: str,
    resume: str | None,
    identity: dodaios_harness.Identity | None = None,
) -> CliPlan:
    mode = normalize_permission("kimi-cli", permission_mode)
    prompt = _identity_message("kimi-cli", prompt, identity, resume)
    argv = [*_rc.kimi_argv_prefix(), "--output-format", "stream-json"]
    if model:
        argv += ["--model", model]
    after_turn = None
    chat = "" if _REMOTE_PLANNING.get() else app_tools.session_for(identity)
    if chat:
        mcp_path = dodaios_harness.write_kimi_mcp_config(chat)
        if mcp_path is not None:
            if identity is None:
                # The flag replaces the person's own list of tool servers, and a
                # coding thread keeps what the CLI has in a terminal.
                argv += _own_mcp_config()
            argv += ["--mcp-config-file", str(mcp_path)]
            after_turn = functools.partial(dodaios_harness.remove_identity_file, mcp_path)
    # Print mode is autonomous by Kimi's own design (a headless run has nobody
    # to ask), and Kimi Code refuses ``--auto``, ``--yolo`` and ``--plan`` next
    # to ``--prompt`` ("Cannot combine --prompt with --auto", 0.29). Plan is
    # therefore an instruction, not a sandbox — the ladder's sentence says so.
    if resume:
        # Long form on purpose: the two Kimi generations disagree on the short
        # flag (``agent_sessions``).
        argv += ["--session", resume]
    is_slash = prompt.lstrip().startswith("/")
    text = _PLAN_PREAMBLE + prompt if mode == "plan" and not is_slash else prompt
    argv += ["--prompt", _argv_prompt(argv, text)]
    env = _rc._registry_env("kimi", _rc._account_env("kimi"))
    if chat and identity is not None:  # a coding thread's config holds the key of its turn
        env = dodaios_harness.apply_env(env)
    return CliPlan(
        argv,
        env,
        None,
        "kimi",
        resume,
        discover=None if resume else _kimi_session_after,
        after_turn=after_turn,
    )


# ---------------------------------------------------------- kimi translation


@dataclass(slots=True)
class _KimiState:
    turn_id: str
    model: str = ""
    shell_calls: dict[str, str] = field(default_factory=dict, init=False)
    terminals: TerminalActivity = field(default_factory=TerminalActivity, init=False)
    vendor_session: str | None = None
    status: str = "done"
    error: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    emitted_text: bool = False
    result_text: str = ""
    #: assistant lines seen — each is one message on the timeline
    messages: int = 0
    started_at: dict[str, float] = field(default_factory=dict)
    spawn_calls: set[str] = field(default_factory=set)
    usage_tracker: LiveUsageTracker | None = None
    usage_steps: int = 0


def _kimi_arguments(raw: Any) -> dict[str, Any]:
    """The call's arguments as a dict — Kimi writes them as a JSON string."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {"arguments": raw}
        return parsed if isinstance(parsed, dict) else {"arguments": parsed}
    return {}


def _kimi_usage_events(obj: dict[str, Any], st: _KimiState) -> list[dict[str, Any]]:
    norm, ratio = parse_kimi_wire_usage(obj)
    if not norm:
        return []
    if st.usage_tracker is None:
        st.usage_tracker = LiveUsageTracker(
            st.turn_id, runner="kimi-cli", context_model=st.model
        )
    st.usage_steps += 1
    used = usage_context_tokens(norm)
    prompt = used - norm.get("output_tokens", 0)
    window = int(round(prompt / ratio)) if ratio and prompt > 0 else None
    ev = st.usage_tracker.note_step_usage(
        f"kimi-usage-{st.usage_steps}", norm, model=st.model,
        context_used=used, context_window=window,
    )
    st.usage.update(st.usage_tracker.real_usage)
    return [ev] if ev is not None else []


def _kimi_task_snapshot(output: str, st: _KimiState) -> list[dict[str, Any]]:
    """TaskList may be partial. Only a task's own status can settle it."""
    header, marker, preview = output.replace("\r\n", "\n").partition("\n[output]\n")
    fields: dict[str, str] = {}
    for line in header[:8192].splitlines():
        key, sep, value = line.partition(": ")
        if not sep or key == "output":
            break
        fields.setdefault(key, value)
    code = fields.get("exit_code", "")
    pid = fields.get("pid", "")
    # A query in a resumed session may be the first record of a running shell.
    label = fields.get("description", "") if fields.get("kind") == "process" else ""
    return st.terminals.receipt(
        st.turn_id,
        "",
        fields.get("task_id"),
        fields.get("status"),
        code=int(code) if re.fullmatch(r"-?\d{1,10}", code) else None,
        pid=int(pid) if re.fullmatch(r"\d{1,15}", pid) else None,
        label=label,
        metadata={
            "output": preview if marker and preview != "[no output available]" else "",
            "truncated": fields.get("output_truncated") == "true",
        },
    )


def _kimi_list_snapshots(output: str, st: _KimiState) -> list[dict[str, Any]]:
    header, _, body = output.replace("\r\n", "\n").partition("\n")
    count = re.fullmatch(r"(?:active_)?background_tasks: ([0-9]{1,3})", header)
    rows = body.split("\n---\n")
    if not count or len(rows) != int(count[1]) or len(rows) > 100:
        return []
    last: dict[str, Any] | None = None
    ended: list[dict[str, Any]] = []
    for row in rows:
        for event in _kimi_task_snapshot(row, st):
            last = event
            ended.extend(event["payload"].get("ended", []))
    if last and ended:
        last["payload"]["ended"] = ended
    return [last] if last else []


def translate_kimi_line(obj: dict[str, Any], st: _KimiState) -> list[dict[str, Any]]:
    """One ``kimi --output-format stream-json`` object -> agent-chat events.

    Shape (kimi-code 0.29.2, ``PromptJsonWriter``): chat messages by
    ``role``. ``assistant`` carries ``content`` (the step's whole text) and
    ``tool_calls`` — OpenAI's function-call shape, ``function.arguments`` a
    JSON string; ``tool`` carries ``tool_call_id`` and ``content``; ``meta``
    lines (``turn.step.retrying``) and a goal's ``goal.summary`` are noise.
    """
    out = _kimi_usage_events(obj, st)
    role = str(obj.get("role") or "")

    if role == "assistant":
        st.messages += 1
        mid = f"kimi-{st.messages}"
        raw_content = obj.get("content")
        content = _content_text(raw_content) if isinstance(raw_content, list) else raw_content
        if isinstance(content, str) and content.strip():
            st.emitted_text = True
            st.result_text = content
            out.append(
                make_event(
                    "assistant_text",
                    {"turn_id": st.turn_id, "message_id": mid, "text": content},
                )
            )
        calls = obj.get("tool_calls") if isinstance(obj.get("tool_calls"), list) else []
        for call in calls:
            if not isinstance(call, dict):
                continue
            fn = call.get("function") if isinstance(call.get("function"), dict) else {}
            name = str(fn.get("name") or "tool")
            args = _kimi_arguments(fn.get("arguments"))
            call_id = str(call.get("id") or uuid.uuid4().hex)
            st.started_at[call_id] = time.perf_counter()
            out.append(
                make_event(
                    "tool_call",
                    {
                        "turn_id": st.turn_id,
                        "call_id": call_id,
                        "name": name,
                        "input": args,
                        "summary": _cli_tool_summary(name, args),
                    },
                )
            )
            if name in {"Bash", "Shell", "TaskOutput", "TaskStop", "TaskList"}:
                st.shell_calls[call_id] = name
            if is_spawn_tool(name):
                st.spawn_calls.add(call_id)
                out.append(make_subagent_started(st.turn_id, call_id, args))
        return out

    if role == "tool":
        return [*out, *_kimi_tool_events(obj, st)]

    return out


def _kimi_tool_events(obj: dict[str, Any], st: _KimiState) -> list[dict[str, Any]]:
    call_id = str(obj.get("tool_call_id") or "")
    content = obj.get("content")
    output = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    started = st.started_at.get(call_id)
    duration_ms = int((time.perf_counter() - started) * 1000) if started else None
    out: list[dict[str, Any]] = [
        make_event(
            "tool_result",
            {
                "turn_id": st.turn_id,
                "call_id": call_id,
                "output": output,
                # Kimi's record does not say; a failure reads in the text.
                "is_error": False,
                "duration_ms": duration_ms,
            },
        )
    ]
    tool = st.shell_calls.pop(call_id, "")
    if tool in {"Bash", "Shell"}:
        # Match the entire launch header, not task-like text inside a command log.
        launch = re.match(
            r"task_id: ([\w.-]+)\r?\npid: (\d{1,15})\r?\ndescription: ([^\r\n]+)\r?\n"
            r"status: running\r?\nautomatic_notification: true(?:\r?\n|$)",
            output,
        )
        if launch:
            task, pid, label = launch.groups()
            out.extend(
                st.terminals.receipt(
                    st.turn_id,
                    call_id,
                    task,
                    "running",
                    label=label,
                    pid=int(pid),
                )
            )
    elif tool in {"TaskOutput", "TaskStop"}:
        out.extend(_kimi_task_snapshot(output, st))
    elif tool == "TaskList":
        out.extend(_kimi_list_snapshots(output, st))
    if call_id in st.spawn_calls:
        is_receipt, child_id = parse_launch_receipt(output)
        if is_receipt:
            out.append(
                make_subagent_started(st.turn_id, call_id, background=True, thread_id=child_id)
            )
        else:
            out.append(
                make_subagent_finished(
                    st.turn_id, call_id, summary=output, duration_ms=duration_ms
                )
            )
    return out
