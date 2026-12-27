"""Codex planning, model catalog, stream translator and image delivery."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat import dodaios_harness, model_lists
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.cli_catalog import CatalogCache, catalog_key
from dodaios.agent_chat.effort import (
    snap_to_ladder,
)
from dodaios.agent_chat.events import make_event, plan_steps, plan_update_events
from dodaios.agent_chat.model_fallback import (
    LimitSignal,
    limit_from_codex_error,
)
from dodaios.agent_chat.permissions import (
    normalize_permission,
)
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.base import (
    _PLAN_PREAMBLE,
    _PREPARED_MODELS,
    CLI_BINARIES,
    CliPlan,
    CliUnavailable,
    _catalog_cwd,
    _identity_message,
    _remember_models,
    log,
)
from dodaios.agent_chat.runner_cli.claude_stream import subagent_status
from dodaios.agent_chat.subagent_events import (
    extract_spawn_meta,
    is_spawn_tool,
    make_subagent_finished,
    make_subagent_started,
    parse_launch_receipt,
)
from dodaios.agent_chat.terminal_activity import TerminalActivity, exit_fields
from dodaios.agent_chat.usage_telemetry import (
    LiveUsageTracker,
    normalize_usage,
)


def codex_argv_prefix() -> list[str]:
    try:
        from dodaios.missions.workers.codex_direct_worker import _resolve_codex_argv_prefix

        prefix = _resolve_codex_argv_prefix()
    except Exception:  # noqa: BLE001 — the worker helper is a convenience, not a contract
        prefix = []
    if prefix:
        return list(prefix)
    binary = _rc._which(*CLI_BINARIES["codex-cli"])
    if not binary:
        raise CliUnavailable("Codex CLI (codex) is not installed or not on PATH.")
    return [binary]


_CODEX_CATALOG = CatalogCache()


def read_codex_models(*, required_model: str = "") -> list[dict[str, Any]] | None:
    """Ask the installed CLI, never trust another client's models_cache.json.

    Config-isolation flags belong to ``codex exec`` and are not accepted by
    ``codex app-server``. Discovery only reads model/list; it starts no turn.
    """
    env = _rc._account_env("codex")
    argv = _rc.codex_argv_prefix()
    cwd = _catalog_cwd()
    rows = _rc._CODEX_CATALOG.read(
        catalog_key(argv, env, cwd),
        lambda: _rc.discover_codex_models(argv, env, cwd),
        required_model=required_model,
    )
    if rows:
        model_lists.remember("codex-cli", rows)
    _remember_models("codex-cli", rows)
    return rows


def codex_identity_args() -> list[str]:
    """The flags of a Jarvis seat on Codex (the lead's own turns and their replays).

    A Jarvis seat must use the browser and connections visible in Jarvis.
    Inheriting the coding CLI's plugins gives it a second, unrelated
    browser whose actions never appear in the agent's live viewer.
    """
    args = ["--ignore-user-config", "--ignore-rules"]
    for feature in ("browser_use", "plugins", "computer_use", "apps", "web_search_request"):
        args += ["--disable", feature]
    # The vendor's own web search is off too: results come from the Dodaios web tools.
    return [*args, "-c", 'web_search="disabled"']


def codex_effort(model: str, effort: str) -> str:
    """``effort`` as ``model`` takes it.

    The account's catalog says which levels THIS model takes (5.5 stops
    at xhigh, terra goes to ultra); an unsupported level is snapped
    rather than sent for the server to reject.
    """
    prepared = _PREPARED_MODELS.get()
    models = (
        prepared.get("codex-cli")
        if prepared is not None and "codex-cli" in prepared
        else _rc.read_codex_models()
    )
    for row in models or []:
        if row.get("id") == model and "efforts" in row:
            return snap_to_ladder(effort, list(row["efforts"]))
    return effort


def _parse_codex_review(prompt: str) -> tuple[list[str], str] | None:
    """Split ``/review [args]`` into ``codex exec review`` flags and optional prompt."""
    stripped = prompt.lstrip()
    if not stripped.startswith("/"):
        return None
    parts = stripped.split(None, 1)
    if parts[0].lower() != "/review":
        return None
    rest = parts[1].strip() if len(parts) > 1 else ""
    if not rest:
        return ["--uncommitted"], ""
    tokens = rest.split()
    flags: list[str] = []
    prompt_parts: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--uncommitted":
            flags.append(tok)
            i += 1
        elif tok in {"--base", "--commit", "--title"} and i + 1 < len(tokens):
            flags.extend([tok, tokens[i + 1]])
            i += 2
        else:
            prompt_parts.append(tok)
            i += 1
    custom = " ".join(prompt_parts).strip()
    if not flags and not custom:
        flags = ["--uncommitted"]
    return flags, custom


def _codex_title_hooks(
    env: dict[str, str], model: str, identity: Any
) -> tuple[Any, Any]:
    if identity is not None:
        return None, None
    from dodaios.agent_chat.runner_cli.codex_title import (
        record_codex_session_name,
        request_codex_native_title,
    )

    def _native(raw: str) -> str:
        return request_codex_native_title(raw, env, fallback_model=model)

    def _record(sid: str, named: str) -> bool:
        return record_codex_session_name(env, sid, named)

    return _native, _record


def plan_codex(
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    permission_mode: str,
    resume: str | None,
    identity: dodaios_harness.Identity | None = None,
) -> CliPlan:
    mode = normalize_permission("codex-cli", permission_mode)
    review = _parse_codex_review(prompt) if identity is None else None
    if review is not None:
        review_flags, review_prompt = review
        base = _rc.codex_argv_prefix()
        argv = [*base, "exec", "review", "--json", "--skip-git-repo-check"]
        if model:
            effort = codex_effort(model, effort)
        if effort:
            argv += ["-c", f"model_reasoning_effort={effort}"]
        argv += ["-c", "model_reasoning_summary=detailed"]
        if model:
            argv += ["--model", model]
        argv += review_flags
        stdin_text: str | None = None
        if review_prompt:
            argv += ["-"]
            stdin_text = review_prompt
        env = dodaios_harness.apply_env(_rc._account_env("codex"))
        native_title, record_title = _codex_title_hooks(env, model, identity)
        return CliPlan(
            argv,
            env,
            stdin_text,
            "codex",
            resume,
            native_title=native_title,
            record_title=record_title,
        )
    # Codex reads the prompt from stdin, which has no length limit: the
    # identity rides in front of it on a fresh conversation. (Its
    # ``model_instructions_file`` REPLACES the CLI's own instructions rather
    # than adding to them, so it is not used here.)
    prompt = _identity_message("codex-cli", prompt, identity, resume)
    base = _rc.codex_argv_prefix()
    if resume:
        argv = [*base, "exec", "resume", resume, "--json"]
    else:
        argv = [*base, "exec", "--json", "--cd", str(cwd)]
    argv += ["--skip-git-repo-check"]
    # Jarvis' own tools over streamable-HTTP MCP, mounted for this run only —
    # the person's ~/.codex/config.toml is never touched.
    argv += dodaios_harness.codex_config_args(identity.session_id if identity else None)
    if identity is not None:
        argv += codex_identity_args()
    # The TUI's presets, spelled out for ``exec`` (codex 0.149): Read only /
    # Auto (workspace-write) / Full access (``--yolo``), plus "approve for
    # me" — Codex's own reviewer model decides what would have asked you,
    # the one ask-stance a headless run has. ``exec`` never prompts on
    # stdin; the sandbox decides what may happen. Plan is the read-only
    # sandbox plus an instruction to plan instead of act. The sandbox goes
    # through ``-c sandbox_mode`` because ``exec resume`` has no ``-s``.
    society_seat = identity is not None and identity.session_id.startswith("society:")
    if society_seat:
        # The headless CLI cannot relay native approval prompts into Jarvis.
        # Give it only the app-owned MCP hands; all actions then pass through
        # the session grant, ToolExecutor and the visible chat approval card.
        argv += ["-c", 'sandbox_mode="read-only"', "-c", 'approval_policy="never"']
        for feature in (
            "shell_tool",
            "apps",
            "hooks",
            "multi_agent",
            "browser_use",
            "computer_use",
            "plugins",
            "web_search_request",
        ):
            argv += ["--disable", feature]
    elif mode == "full-access":
        argv += ["--dangerously-bypass-approvals-and-sandbox"]
    elif mode == "approve-for-me":
        argv += [
            "-c",
            'sandbox_mode="workspace-write"',
            "-c",
            'approvals_reviewer="auto_review"',
            "-c",
            'approval_policy="on-request"',
        ]
    else:
        sandbox = "workspace-write" if mode == "auto" else "read-only"
        argv += ["-c", f'sandbox_mode="{sandbox}"']
    if model:
        effort = codex_effort(model, effort)
    if effort:
        argv += ["-c", f"model_reasoning_effort={effort}"]
    # Without a summary setting no ``reasoning`` items appear at all.
    argv += ["-c", "model_reasoning_summary=detailed"]
    if model:
        argv += ["--model", model]
    argv += ["-"]  # prompt on stdin
    is_slash = prompt.lstrip().startswith("/")
    text = _PLAN_PREAMBLE + prompt if mode == "plan" and not is_slash else prompt
    env = dodaios_harness.apply_env(_rc._account_env("codex"))
    native_title, record_title = _codex_title_hooks(env, model, identity)
    return CliPlan(
        argv,
        env,
        text,
        "codex",
        resume,
        native_title=native_title,
        record_title=record_title,
    )


@dataclass(slots=True)
class _CodexState:
    turn_id: str
    terminals: TerminalActivity = field(default_factory=TerminalActivity, init=False)
    vendor_session: str | None = None
    status: str = "done"
    saw_result: bool = False
    error: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    emitted_text: bool = False
    delivered_images: set[bytes] = field(default_factory=set)
    #: item id -> (call_id, name) for items that became tool calls
    items: dict[str, tuple[str, str]] = field(default_factory=dict)
    started_at: dict[str, float] = field(default_factory=dict)
    #: The last top-level ``error`` notification (retryable until turn.failed).
    last_error: str | None = None
    #: What the stream said about a usage / rate limit (``model_fallback``).
    limit: LimitSignal = field(default_factory=LimitSignal)
    #: A sub-agent's thread id -> the ``spawn_agent`` call that started it.
    agents: dict[str, str] = field(default_factory=dict)
    # The assignment can arrive at start and its destination only at completion.
    pending_assignments: dict[str, str] = field(default_factory=dict)
    #: Sub-agents whose end was already told, so a later ``close_agent`` that
    #: reports them shut down does not turn a finished agent into a stopped one.
    agents_ended: set[str] = field(default_factory=set)
    #: The agent's to-do list as it was last told, and how often it was told.
    plan: list[dict[str, str]] = field(default_factory=list)
    plan_calls: int = 0
    #: This run's tag (:func:`run_tag`). Codex numbers its items from
    #: ``item_0`` in every process, so a turn it ran twice (after a limit, a
    #: recovery) reused the first run's ids, and the chat kept the first
    #: run's to-do list, messages and tool rows instead of the second's.
    run: str = ""
    #: The output of the last tool call that failed: never the turn's own
    #: words about a limit (``_Outcome.tool_error``).
    last_tool_error: str | None = None
    #: Active model id (from thread session).
    model: str = ""
    #: Shared live usage/context tracker.
    usage_tracker: LiveUsageTracker | None = None


def _codex_tracker(st: _CodexState) -> LiveUsageTracker:
    if st.usage_tracker is None:
        st.usage_tracker = LiveUsageTracker(
            turn_id=st.turn_id, runner="codex-cli", context_model=st.model
        )
    elif st.model and not st.usage_tracker.context_model:
        st.usage_tracker.context_model = st.model
    return st.usage_tracker


def _codex_item_id(st: _CodexState, item: dict[str, Any]) -> str:
    raw = str(item.get("id") or uuid.uuid4().hex)
    return f"{raw}-{st.run}" if st.run else raw


#: Codex's word for a sub-agent that is still working.
_CODEX_AGENT_LIVE: Final = frozenset({"pending_init", "running"})


def _codex_agent_state(raw: Any) -> tuple[str, str]:
    """Extract ``(status, message)`` from one ``agents_states`` entry.

    Supports both flat dicts (``{"status": "completed", "message": "..."}``)
    and Rust-tagged enum shapes (``{"completed": "..."}`` or
    ``{"status": {"completed": "..."}}``).
    """
    if isinstance(raw, str):
        return raw, ""
    if not isinstance(raw, dict):
        return "", ""
    status_raw = raw.get("status")
    message = str(raw.get("message") or "")
    if isinstance(status_raw, str):
        return status_raw, message
    if isinstance(status_raw, dict) and status_raw:
        key, val = next(iter(status_raw.items()))
        return str(key), message or (val if isinstance(val, str) else "")
    for key in ("completed", "errored", "failed", "shutdown", "interrupted", "not_found"):
        if key in raw:
            val = raw[key]
            return key, message or (val if isinstance(val, str) else "")
    return "", message


def _codex_spawn_started(
    item: dict[str, Any], item_id: str, prompt: str, receivers: list[str], st: _CodexState,
    *, completed: bool,
) -> list[dict[str, Any]]:
    """Emit ``subagent_started`` for each newly observed receiver of a ``spawn_agent`` item."""
    out: list[dict[str, Any]] = []
    if prompt:
        st.pending_assignments.setdefault(item_id, prompt)
    prompt = st.pending_assignments.get(item_id, "")
    if completed:
        st.pending_assignments.pop(item_id, None)
    agent_type = str(item.get("agent_role") or item.get("agent_type") or "")
    model = str(item.get("model") or "")
    for thread_id in receivers:
        if thread_id in st.agents:
            continue
        # Keep the original call on the first recipient. Each sibling needs
        # its own lifecycle, even if a later phase repeats earlier recipients.
        agent_id = item_id if item_id not in st.agents.values() else f"{item_id}:{thread_id}"
        st.agents[thread_id] = agent_id
        payload: dict[str, Any] = {
            "turn_id": st.turn_id,
            "agent_id": agent_id,
            "thread_id": thread_id,
            "description": prompt.strip().splitlines()[0][:120] if prompt.strip() else "",
            "agent_type": agent_type,
            "prompt": prompt,
            "background": True,
        }
        if model:
            payload["model"] = model
        out.append(make_event("subagent_started", payload))
    return out


def _codex_mcp_subagent_end(
    turn_id: str, item_id: str, args: Any, output: str, is_error: bool, duration_ms: int | None
) -> dict[str, Any]:
    is_receipt, child_id = parse_launch_receipt(output)
    if is_receipt:
        return make_subagent_started(turn_id, item_id, args, background=True, thread_id=child_id)
    return make_subagent_finished(
        turn_id, item_id, is_error=is_error, summary=output, duration_ms=duration_ms
    )


def _plan_events(item: dict[str, Any], st: _CodexState) -> list[dict[str, Any]]:
    # Codex's plan (its ``update_plan`` tool) is ONE item: started with the
    # first list, updated on every change, completed with the turn. Each
    # change is told as a list call of its own; the closing repeat is not.
    steps = plan_steps(item.get("items"))
    if not steps or steps == st.plan:
        return []
    st.plan = steps
    st.plan_calls += 1
    run = f"{st.run}-" if st.run else ""
    return plan_update_events(st.turn_id, f"plan-{st.turn_id}-{run}{st.plan_calls}", steps)


def _image_events(
    item_id: str, item: dict[str, Any], phase: str, st: _CodexState
) -> list[dict[str, Any]]:
    itype = item["type"]
    out: list[dict[str, Any]] = []
    from dodaios.agent_chat.image_activity import native_result, preview_event

    viewing = itype in {"imageView", "image_view"}
    name = "view_image" if viewing else "generate_image"
    if item_id not in st.items:
        st.items[item_id] = (item_id, name)
        out.append(make_event("tool_call", {
            "turn_id": st.turn_id, "call_id": item_id, "name": name,
            "input": {"path": item.get("path")} if viewing else {},
        }))
    if phase == "updated" and not viewing:
        frame = preview_event(st.turn_id, item_id, {"data": item.get("partial_image_b64")})
        if frame:
            out.append(frame)
    if phase == "completed":
        output, failed = native_result(item)
        if not viewing and not failed and item.get("result"):
            st.delivered_images.add(hashlib.sha256(str(item["result"]).encode()).digest())
        out.append(make_event("tool_result", {
            "turn_id": st.turn_id, "call_id": item_id, "is_error": failed, "output": output,
        }))
    return out


def _codex_mcp_result(item: dict[str, Any], name: str, st: _CodexState) -> tuple[str, bool]:
    result = item.get("result")
    output = json.dumps(result or item.get("error") or {}, ensure_ascii=False)
    is_error = (
        bool(item.get("error"))
        or str(item.get("status") or "") == "failed"
        or (isinstance(result, dict) and bool(result.get("isError")))
    )
    if is_error:
        # The call's own row shows it. It never fails the turn: the agent read the failure and
        # may have gone another way, and ``turn.completed`` / ``turn.failed`` say how it ended.
        st.last_error = st.last_tool_error = f"{name} failed: {output[:300]}"
    return output, is_error


def _codex_v2_discovered(
    thread_id: str, raw: Any, item_id: str, st: _CodexState
) -> tuple[str, list[dict[str, Any]]]:
    """Synthesize ``subagent_started`` when ``multi_agent_v2`` omitted ``spawn_agent``."""
    existing = st.agents.get(thread_id)
    if existing:
        return existing, []
    agent_id = f"{item_id}:{thread_id}"
    st.agents[thread_id] = agent_id
    info = raw if isinstance(raw, dict) else {}
    desc = str(
        info.get("nickname") or info.get("agent_nickname") or info.get("description") or ""
    ).strip()
    role = str(info.get("role") or info.get("agent_role") or "").strip()
    model = str(info.get("model") or "").strip()
    payload: dict[str, Any] = {
        "turn_id": st.turn_id,
        "agent_id": agent_id,
        "thread_id": thread_id,
        "description": desc,
        "agent_type": role,
        "prompt": str(info.get("prompt") or ""),
        "background": True,
    }
    if model:
        payload["model"] = model
    return agent_id, [make_event("subagent_started", payload)]


def _codex_collab_events(item: dict[str, Any], phase: str, st: _CodexState) -> list[dict[str, Any]]:
    """Codex's multi-agent calls (``collab_tool_call``) as sub-agent cards.

    ``spawn_agent`` becomes the card's call; the agent's thread id is
    remembered, so every later call that reports ``agents_states`` (``wait``,
    ``send_input``, ``close_agent``) updates that card. ``codex exec`` does not
    stream a sub-agent's own steps — the card carries its task and its answer.
    """
    out: list[dict[str, Any]] = []
    item_id = _codex_item_id(st, item)
    tool = str(item.get("tool") or "agent")
    prompt = str(extract_spawn_meta(item)["prompt"])
    receivers = [str(t) for t in item.get("receiver_thread_ids") or [] if t]
    raw_states = item.get("agents_states")
    states: dict[str, Any] = raw_states if isinstance(raw_states, dict) else {}
    if item_id not in st.items:
        st.items[item_id] = (item_id, tool)
        st.started_at[item_id] = time.perf_counter()
        summary = prompt.strip().splitlines()[0][:200] if prompt.strip() else ""
        args: dict[str, Any] = {"prompt": prompt} if prompt else {}
        if tool != "spawn_agent" and receivers:
            args["agents"] = receivers
        out.append(
            make_event(
                "tool_call",
                {
                    "turn_id": st.turn_id,
                    "call_id": item_id,
                    "name": tool,
                    "input": args,
                    "summary": summary,
                },
            )
        )
    if tool == "spawn_agent":
        out.extend(_codex_spawn_started(
            item, item_id, prompt, receivers, st, completed=phase == "completed"
        ))
    for thread_id, raw in states.items():
        tid = str(thread_id or "").strip()
        if not tid:
            continue
        agent_id, synth = _codex_v2_discovered(tid, raw, item_id, st)
        out.extend(synth)
        status, message = _codex_agent_state(raw)
        if not status or status in _CODEX_AGENT_LIVE:
            continue
        if status in {"shutdown", "not_found"} and agent_id in st.agents_ended:
            continue
        st.agents_ended.add(agent_id)
        out.append(
            make_event(
                "subagent_finished",
                {
                    "turn_id": st.turn_id,
                    "agent_id": agent_id,
                    "status": subagent_status(status),
                    "summary": message,
                },
            )
        )
    if phase == "completed":
        started = st.started_at.get(item_id)
        failed = str(item.get("status") or "") == "failed"
        out.append(
            make_event(
                "tool_result",
                {
                    "turn_id": st.turn_id,
                    "call_id": item_id,
                    "output": ", ".join(receivers) if tool == "spawn_agent" else "done",
                    "is_error": failed,
                    "duration_ms": int((time.perf_counter() - started) * 1000) if started else None,
                },
            )
        )
    return out


def _codex_agent_message_events(
    item: dict[str, Any], item_id: str, phase: str, st: _CodexState
) -> list[dict[str, Any]]:
    text = str(item.get("text") or "")
    if phase != "completed" or not text.strip():
        return []
    st.emitted_text = True
    payload: dict[str, Any] = {"turn_id": st.turn_id, "message_id": item_id, "text": text}
    if str(item.get("phase") or "").strip().lower() == "commentary":
        payload["phase"] = "commentary"
    out = [make_event("assistant_text", payload)]
    usage_ev = _codex_tracker(st).note_stream_text(text)
    if usage_ev is not None:
        out.append(usage_ev)
    return out


def _codex_turn_completed_events(obj: dict[str, Any], st: _CodexState) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    usage = obj.get("usage")
    if isinstance(usage, dict):
        for k in (
            "input_tokens",
            "output_tokens",
            "cached_input_tokens",
            "cache_write_input_tokens",
            "reasoning_output_tokens",
        ):
            val = usage.get(k)
            if isinstance(val, int | float) and not isinstance(val, bool):
                st.usage[k] = int(val)
        norm = normalize_usage(usage, input_includes_cache=True)
        tracker = _codex_tracker(st)
        # ``turn.completed.usage`` is turn-cumulative across every tool step
        # (often tens of millions of cached tokens); never treat it as
        # single-step context occupancy. UsageWatch reads exact
        # ``last_token_usage`` from the rollout.
        delta_ev = tracker.note_cumulative_usage(norm, model=st.model)
        if delta_ev is not None:
            out.append(delta_ev)
        if not tracker.prefer_watcher_context:
            ctx_ev = tracker.finish_context_event()
            if ctx_ev is not None:
                out.append(ctx_ev)
    # A completed turn wins over a retryable error seen on the way.
    st.status = "done"
    st.error = None
    st.last_error = None
    st.limit = LimitSignal()
    return out


def translate_codex_line(obj: dict[str, Any], st: _CodexState) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    kind = str(obj.get("type") or "")
    if kind == "turn.started":
        st.saw_result = False
        return out
    if kind == "thread.started":
        tid = obj.get("thread_id")
        if tid:
            st.vendor_session = str(tid)
        return out
    if kind == "turn.completed":
        st.saw_result = True
        return _codex_turn_completed_events(obj, st)
    if kind == "turn.failed":
        st.saw_result = True
        st.status = "error"
        err = obj.get("error")
        limit_from_codex_error(st.limit, err)
        st.error = (
            str(err.get("message") or err)
            if isinstance(err, dict)
            else str(err or st.last_error or "turn failed")
        )
        return out
    if kind == "error":
        # A server notification — may be retried by the CLI; remembered, and
        # only terminal when no turn.completed follows (exit code decides).
        st.last_error = str(obj.get("message") or "error")
        limit_from_codex_error(st.limit, obj)
        return out
    if not kind.startswith("item."):
        return out

    item = obj.get("item") or {}
    item_id = _codex_item_id(st, item)
    itype = str(item.get("type") or "")
    phase = kind.split(".", 1)[1]  # started | updated | completed

    if itype in {"imageView", "image_view", "imageGeneration", "image_generation"}:
        return _image_events(item_id, item, phase, st)
    if itype == "agent_message":
        return _codex_agent_message_events(item, item_id, phase, st)
    if itype == "reasoning":
        text = str(item.get("text") or "")
        if phase == "started":
            out.append(
                make_event(
                    "reasoning_started",
                    {"turn_id": st.turn_id, "message_id": item_id},
                )
            )
            return out
        if phase == "completed" and text.strip():
            out.append(
                make_event(
                    "reasoning",
                    {
                        "turn_id": st.turn_id,
                        "message_id": item_id,
                        "text": text,
                        "duration_ms": None,
                    },
                )
            )
            usage_ev = _codex_tracker(st).note_stream_text(text)
            if usage_ev is not None:
                out.append(usage_ev)
        return out
    if itype == "collab_tool_call":
        return _codex_collab_events(item, phase, st)
    if itype == "todo_list":
        return _plan_events(item, st)
    if itype in {"command_execution", "file_change", "mcp_tool_call", "web_search"}:
        args: dict[str, Any]
        if itype == "command_execution":
            name, args = "RunCommand", {"command": str(item.get("command") or "")}
            if isinstance(item.get("cwd"), str) and item["cwd"]:
                args["cwd"] = item["cwd"]
            summary = args["command"].splitlines()[0][:200] if args["command"] else ""
        elif itype == "file_change":
            changes = item.get("changes") or []
            paths = [str(c.get("path") or "") for c in changes if isinstance(c, dict)]
            name, args = "Edit", {"changes": changes}
            summary = ", ".join(p for p in paths if p)[:200]
        elif itype == "mcp_tool_call":
            name = str(item.get("tool") or item.get("server") or "mcp")
            args = item.get("arguments") or {}
            summary = str(item.get("server") or "")
        else:
            name, args = "WebSearch", {"query": str(item.get("query") or "")}
            summary = args["query"]
        is_mcp_spawn = itype == "mcp_tool_call" and is_spawn_tool(name)
        if item_id not in st.items:
            st.items[item_id] = (item_id, name)
            st.started_at[item_id] = time.perf_counter()
            out.append(
                make_event(
                    "tool_call",
                    {
                        "turn_id": st.turn_id,
                        "call_id": item_id,
                        "name": name,
                        "input": args if isinstance(args, dict) else {"input": args},
                        "summary": summary,
                    },
                )
            )
            if is_mcp_spawn:
                out.append(make_subagent_started(st.turn_id, item_id, args))
        if itype == "command_execution" and phase == "updated":
            out.extend(
                st.terminals.preview(
                    st.turn_id,
                    item_id,
                    item.get("aggregated_output"),
                    metadata=item,
                )
            )
        if phase == "completed":
            st.terminals.clear(item_id)
            if itype == "command_execution":
                output = str(item.get("aggregated_output") or "")
                code = item.get("exit_code")
                if code is not None:
                    output = (output.rstrip() + f"\n[exit {code}]").strip()
                item_status = str(item.get("status") or "")
                is_error = bool(code) or item_status in {"failed", "declined"}
                if item_status == "declined":
                    output = (output.rstrip() + "\n[declined by the sandbox / policy]").strip()
            elif itype == "file_change":
                output = "\n".join(
                    f"{c.get('kind', 'edit')}: {c.get('path', '')}"
                    for c in (item.get("changes") or [])
                    if isinstance(c, dict)
                )
                is_error = str(item.get("status") or "") == "failed"
            elif itype == "mcp_tool_call":
                output, is_error = _codex_mcp_result(item, name, st)
            else:
                output = "done"
                is_error = False
            started = st.started_at.get(item_id)
            duration_ms = int((time.perf_counter() - started) * 1000) if started else None
            out.append(
                make_event(
                    "tool_result",
                    {
                        "turn_id": st.turn_id,
                        "call_id": item_id,
                        "output": output,
                        "is_error": is_error,
                        "duration_ms": duration_ms,
                        **exit_fields(
                            item.get("exit_code") if itype == "command_execution" else None
                        ),
                    },
                )
            )
            if is_mcp_spawn:
                out.append(
                    _codex_mcp_subagent_end(
                        st.turn_id, item_id, args, output, is_error, duration_ms
                    )
                )
        return out
    if itype == "error":
        # NOT a failed turn: Codex files warnings here (skills budget, hook
        # clamps, model reroutes) in every run. Remembered for the error text
        # should the turn fail without a message of its own.
        st.last_error = str(item.get("message") or "error")
    return out


#: Codex features a task turn must not reach: only the Dodaios gateway's tools.
_CODEX_TASK_DISABLED: Final[tuple[str, ...]] = (
    "shell_tool",
    "apps",
    "hooks",
    "multi_agent",
    "browser_use",
    "web_search_request",
    "goals",
    "memories",
    "plugins",
    "computer_use",
    "image_generation",
    "multi_agent_v2",
)


def isolate_task_tools(argv: list[str], runner: str) -> None:
    """Leave a task turn only the Dodaios gateway's tools (``gateway_only``), in place.

    An identity turn already carries some of codex's flags, and codex refuses
    a flag given twice, so each goes in once.
    """
    if runner == "claude-cli":
        argv += ["--tools", ""]
        if "--strict-mcp-config" not in argv:
            argv.append("--strict-mcp-config")
        return
    if runner != "codex-cli":
        raise CliUnavailable("The selected runner cannot isolate task tools.")
    for flag in ("--ignore-user-config", "--ignore-rules"):
        if flag not in argv:
            argv.append(flag)
    disabled = {argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == "--disable"}
    for feature in _CODEX_TASK_DISABLED:
        if feature not in disabled:
            argv += ["--disable", feature]


async def _deliver_codex_images(
    handle: TurnHandle, env: dict[str, str], thread_id: str, since: float,
    delivered_images: set[bytes] | None = None,
) -> bool:
    """Recover native visual results omitted by the CLI's text event stream."""
    from dodaios.agent_chat.generated_images import collect_generated_images
    from dodaios.core.paths import repo_root, resolve_outputs_root

    raw_home = env.get("CODEX_HOME", "")
    home = Path(raw_home) if raw_home else Path.home() / ".codex"
    try:
        images = await asyncio.to_thread(
            collect_generated_images,
            codex_home=home,
            thread_id=thread_id,
            since=since,
            delivered_images=delivered_images,
            outputs_root=resolve_outputs_root(repo_root()),
        )
    except (OSError, ValueError):
        log.warning("agent chat: generated image delivery failed", exc_info=True)
        await handle.emit(
            make_event(
                "error",
                {
                    "turn_id": handle.turn_id,
                    "message": "A generated image could not be added to the chat artifacts.",
                },
            )
        )
        return False
    for image in images:
        await handle.emit(
            make_event(
                "assistant_text",
                {
                    "turn_id": handle.turn_id,
                    "message_id": image.message_id,
                    "text": image.markdown,
                },
            )
        )
    return True


def _existing_dir(cwd: Path | None) -> str | None:
    return str(cwd) if cwd and cwd.is_dir() else None


async def compact_codex_thread(
    thread_id: str, cwd: Path | None = None, *, timeout_s: float = 45.0
) -> tuple[bool, str]:
    """Compact a Codex conversation via ``codex app-server`` ``thread/compact/start``."""
    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    try:
        base = _rc.codex_argv_prefix()
    except CliUnavailable as exc:
        log.debug("agent chat: codex compact skipped (%s)", exc)
        return False, str(exc)
    env = dodaios_harness.apply_env(_rc._account_env("codex"))
    work = _existing_dir(cwd)
    try:
        proc = await asyncio.create_subprocess_exec(
            *base,
            "app-server",
            env=env,
            cwd=work,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=4 * 1024 * 1024,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except OSError as exc:
        log.debug("agent chat: codex app-server launch failed (%s)", exc)
        return False, str(exc)
    assert proc.stdin is not None and proc.stdout is not None

    async def send(payload: dict[str, Any]) -> None:
        assert proc.stdin is not None
        proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
        await proc.stdin.drain()

    async def call(request_id: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
        await send({"id": request_id, "method": method, "params": params})
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                raise ValueError("Codex app-server ended before replying")
            reply = json.loads(line.decode("utf-8", errors="replace"))
            if not isinstance(reply, dict) or reply.get("id") != request_id:
                continue
            if "error" in reply:
                err = reply["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise ValueError(msg or "Codex app-server rejected the request")
            result = reply.get("result")
            return result if isinstance(result, dict) else {}

    try:
        async with asyncio.timeout(timeout_s):
            await call(1, "initialize", {"clientInfo": {"name": "dodaios", "version": "1.0.0"}})
            await send({"method": "initialized"})
            await call(2, "thread/compact/start", {"threadId": thread_id})
        return True, "Conversation compacted."
    except (TimeoutError, ValueError, OSError) as exc:
        log.debug("agent chat: codex compact failed: %s", exc)
        return False, str(exc) or "Codex app-server did not complete compaction."
    finally:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except TimeoutError:
                log.debug("agent chat: codex app-server did not exit after terminate; killing")
                proc.kill()
