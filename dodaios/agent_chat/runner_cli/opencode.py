"""OpenCode planning, model catalog and stream translator."""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat import app_tools, dodaios_harness, model_lists
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.cli_catalog import catalog_key
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.model_fallback import LimitSignal, limit_from_opencode_error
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
    _catalog_cwd,
    _cli_tool_summary,
    _identity_message,
    _resolved_cwd,
    log,
)
from dodaios.agent_chat.runner_cli.claude_stream import _content_text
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
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS


def opencode_argv_prefix() -> list[str]:
    binary = _rc._which(*CLI_BINARIES["opencode-cli"])
    if not binary:
        raise CliUnavailable("OpenCode (opencode) is not installed or not on PATH.")
    return _behind_shim(binary, "opencode")


def opencode_acp_argv() -> list[str]:
    """Return the argv to launch OpenCode in persistent ACP JSON-RPC stdio mode."""
    return [*_rc.opencode_argv_prefix(), "acp"]


def opencode_warm_key(
    cwd: Path | str,
    *,
    account_id: str = "",
    model: str = "",
    env: dict[str, str] | None = None,
) -> Any:
    """Build a :class:`WarmAcpKey` for an OpenCode ACP process."""
    from dodaios.agent_runtimes.acp import WarmAcpKey

    sig_env = sorted((k, v) for k, v in (env or {}).items() if k.startswith(("OPENCODE_", "XDG_")))
    return WarmAcpKey.make(
        "opencode",
        cwd,
        account_id=account_id,
        signature_parts=(model.strip(), sig_env),
    )


async def acquire_warm_opencode_acp(
    cwd: Path | str,
    *,
    account_id: str = "",
    model: str = "",
    env: dict[str, str] | None = None,
    pool: Any | None = None,
) -> Any:
    """Acquire (or reuse) a warm initialized ``opencode acp`` process for ``cwd``."""
    from dodaios import __version__
    from dodaios.agent_runtimes.acp import warm_acp_pool

    effective_env = (
        dict(env)
        if env is not None
        else _rc._registry_env("opencode", _rc._account_env("opencode"))
    )
    key = opencode_warm_key(cwd, account_id=account_id, model=model, env=effective_env)
    target_pool = pool if pool is not None else warm_acp_pool()
    return await target_pool.acquire(
        key,
        argv=opencode_acp_argv(),
        env=effective_env,
        client_version=__version__,
    )


async def release_warm_opencode_acp(
    entry: Any,
    *,
    session_id: str = "",
    healthy: bool = True,
    pool: Any | None = None,
) -> None:
    """Return a warm ``opencode acp`` process to the pool, or retire it if unhealthy."""
    from dodaios.agent_runtimes.acp import warm_acp_pool

    target_pool = pool if pool is not None else warm_acp_pool()
    await target_pool.release(entry, session_id=session_id, healthy=healthy)


_OPENCODE_CATALOG: dict[str, Any] = {"at": 0.0, "rows": None}

_OPENCODE_CATALOG_TTL_S: Final[float] = 600.0

#: After a read that failed, the next one may start this soon.
_OPENCODE_RETRY_S: Final[float] = 30.0


def read_opencode_models(timeout_s: float = 20.0) -> list[dict[str, Any]]:
    """``opencode models`` -> the ids this install can run (cached 10 min).

    OpenCode's ids are ``provider/model`` and the list is whatever providers
    the person configured — nothing to curate, only to ask. The label is the
    model half and the note the provider, so ``anthropic/claude-opus-5`` and
    ``cloudflare-ai-gateway/anthropic/claude-opus-5`` read apart in the picker.
    Blocking (a ~2 s subprocess) — call it off the event loop. A read that
    fails gives the last list OpenCode answered with here, or an empty one,
    and is tried again after :data:`_OPENCODE_RETRY_S`.
    """
    import subprocess

    env = _rc._registry_env("opencode", _rc._account_env("opencode"))
    prefix = _rc.opencode_argv_prefix()
    cwd = _catalog_cwd()
    key = catalog_key(prefix, env, cwd)
    now = time.monotonic()
    cache = _rc._OPENCODE_CATALOG
    ttl = _OPENCODE_RETRY_S if cache.get("failed") else _OPENCODE_CATALOG_TTL_S
    if cache.get("key") == key and cache["rows"] is not None and now - cache["at"] < ttl:
        return list(cache["rows"])
    rows: list[dict[str, Any]] = []
    failed = False
    try:
        argv = [*prefix, "models"]
        proc = subprocess.run(  # noqa: S603 — fixed argv, no shell
            argv,
            capture_output=True,
            timeout=timeout_s,
            env=env,
            cwd=str(cwd),
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
            mid = line.strip()
            if not mid or "/" not in mid or " " in mid:
                continue
            provider, _, model = mid.partition("/")
            rows.append({"id": mid, "label": model, "note": provider})
        failed = not rows and proc.returncode != 0
    except (CliUnavailable, OSError, ValueError, subprocess.SubprocessError) as exc:
        failed = True
        log.info("agent chat: opencode models unavailable (%s)", type(exc).__name__)
    if failed:
        rows = model_lists.recall("opencode-cli") or []
    else:
        model_lists.remember("opencode-cli", rows)
    cache.update(rows=rows, at=time.monotonic(), key=key, failed=failed)
    return list(rows)


def _split_opencode_command(prompt: str, cwd: Path) -> tuple[str, str] | None:
    """Split ``/<command> [args]`` when ``<command>`` is a known OpenCode command."""
    stripped = prompt.lstrip()
    if not stripped.startswith("/"):
        return None
    parts = stripped.split(None, 1)
    name = parts[0][1:].strip()
    if not name:
        return None
    from dodaios.agent_chat.typeahead import opencode_command_names

    if name not in opencode_command_names(cwd):
        return None
    return name, (parts[1].strip() if len(parts) > 1 else "")


def _opencode_file_tools(cwd: Path) -> list[str]:
    """The names of the tools the folder and the person added as files (``tools/deploy.ts``)."""
    home = Path.home()
    roots = [folder / ".opencode" for folder in (cwd, *cwd.parents, home)]
    roots.append(home / ".config" / "opencode")
    if config_home := os.environ.get("XDG_CONFIG_HOME"):
        roots.append(Path(config_home) / "opencode")
    if config_dir := os.environ.get("OPENCODE_CONFIG_DIR"):
        roots.append(Path(config_dir))
    folders = [root / kind for root in roots for kind in ("tool", "tools")]
    return sorted({file.stem for folder in folders for file in folder.glob("*.[jt]s")})


def plan_opencode(
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    permission_mode: str,
    resume: str | None,
    identity: dodaios_harness.Identity | None = None,
) -> CliPlan:
    mode = normalize_permission("opencode-cli", permission_mode)
    # A command may run programs before the model answers, and as an agent of its
    # own: in Plan it is only the words the person typed.
    command_call = (
        _split_opencode_command(prompt, cwd) if identity is None and mode != "plan" else None
    )
    # The prompt is a positional of ``run`` (no stdin mode), behind ``--`` so
    # a sentence that starts with a dash is a sentence and not a flag; the
    # identity rides in front of it on a fresh conversation.
    if command_call is None:
        text = _PLAN_PREAMBLE + prompt if mode == "plan" else prompt
        prompt = _identity_message("opencode-cli", text, identity, resume)
    argv = [*_rc.opencode_argv_prefix(), "run", "--format", "json", "--thinking"]
    if mode == "auto":
        argv += ["--auto"]
    elif mode == "plan":
        # Not OpenCode's own plan agent: that one refuses edits and keeps its shell.
        argv += ["--agent", dodaios_harness.OPENCODE_READ_ONLY_AGENT]
    if model:
        argv += ["--model", model]
    if effort:
        argv += ["--variant", effort]
    if resume:
        argv += ["--session", resume]
    if command_call is not None:
        cmd_name, cmd_args = command_call
        argv += ["--command", cmd_name]
        if cmd_args:
            argv += ["--", _argv_prompt(argv, cmd_args)]
    else:
        argv += ["--", _argv_prompt(argv, prompt)]
    env = _rc._registry_env("opencode", _rc._account_env("opencode"))
    # OpenCode takes its folder from PWD, which still names the app's own.
    env = {**env, "PWD": str(_resolved_cwd(cwd))}
    if (chat := app_tools.session_for(identity)) and not _REMOTE_PLANNING.get():
        if identity is not None:  # a coding thread's config holds the key of its turn
            env = dodaios_harness.apply_env(env)
        env = dodaios_harness.apply_opencode_mcp_env(env, chat)
    env = dodaios_harness.apply_opencode_thread_env(env)
    if mode == "plan":
        denied = (*dodaios_harness.OPENCODE_ACTING_TOOLS, *_opencode_file_tools(cwd))
        env = dodaios_harness.apply_opencode_read_only_env(env, denied)
    return CliPlan(argv, env, None, "opencode", resume)


# ------------------------------------------------------ opencode translation


@dataclass(slots=True)
class _OpenCodeState:
    turn_id: str
    model: str = ""
    terminals: TerminalActivity = field(default_factory=TerminalActivity, init=False)
    vendor_session: str | None = None
    status: str = "done"
    error: str | None = None
    limit: LimitSignal | None = None
    usage: dict[str, int] = field(default_factory=dict)
    cost_usd: float | None = None
    emitted_text: bool = False
    result_text: str = ""
    #: callIDs already announced as tool rows
    tool_calls: set[str] = field(default_factory=set)
    #: callIDs of spawn calls (sub-agent lifecycle emitted alongside tool events)
    spawn_calls: set[str] = field(default_factory=set)
    started_at: dict[str, float] = field(default_factory=dict)
    usage_tracker: LiveUsageTracker | None = None
    steps: int = 0


#: Kept for the runner facade's import contract.
_OPENCODE_TOKEN_KEYS: Final[tuple[tuple[str, str], ...]] = (
    ("input", "input_tokens"),
    ("output", "output_tokens"),
    ("reasoning", "reasoning_output_tokens"),
)


def _part_duration_ms(part: dict[str, Any]) -> int | None:
    span = part.get("time")
    if not isinstance(span, dict):
        return None
    start, end = span.get("start"), span.get("end")
    if isinstance(start, int | float) and isinstance(end, int | float) and end >= start:
        return int(end - start)
    return None


def _opencode_spawn_meta(state: dict[str, Any]) -> tuple[str, str]:
    """Return ``(child_session_id, model_id)`` from an OpenCode ``task`` state's metadata."""
    raw_meta = state.get("metadata")
    meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    child_id = str(meta.get("sessionId") or meta.get("session_id") or "").strip()
    model_raw = meta.get("model")
    if isinstance(model_raw, dict):
        model = str(model_raw.get("modelID") or model_raw.get("model_id") or "").strip()
    elif isinstance(model_raw, str):
        model = model_raw.strip()
    else:
        model = ""
    return child_id, model


def _opencode_tool_finish(
    call_id: str,
    state: dict[str, Any],
    args: dict[str, Any],
    child_id: str,
    model: str,
    st: _OpenCodeState,
) -> list[dict[str, Any]]:
    """Build ``tool_result`` and sub-agent events for a finished OpenCode tool."""
    is_error = str(state.get("status") or "") == "error"
    output = _content_text(state.get("output"))
    err = state.get("error")
    if is_error and err:
        output = (output.rstrip() + ("\n" if output else "") + str(err)).strip()
    started = st.started_at.get(call_id)
    duration_ms = _part_duration_ms(state) or (
        int((time.perf_counter() - started) * 1000) if started else None
    )
    out: list[dict[str, Any]] = []
    sub_events: list[dict[str, Any]] = []
    if call_id in st.spawn_calls:
        is_receipt, receipt_id = parse_launch_receipt(output)
        if is_receipt:
            out.append(
                make_subagent_started(
                    st.turn_id,
                    call_id,
                    args,
                    background=True,
                    thread_id=receipt_id or child_id,
                    model=model,
                )
            )
        else:
            sub_events.append(
                make_subagent_finished(
                    st.turn_id,
                    call_id,
                    is_error=is_error,
                    summary=output,
                    duration_ms=duration_ms,
                )
            )
    out.append(
        make_event(
            "tool_result",
            {
                "turn_id": st.turn_id,
                "call_id": call_id,
                "output": output or ("failed" if is_error else "done"),
                "is_error": is_error,
                "duration_ms": duration_ms,
            },
        )
    )
    out.extend(sub_events)
    return out


def _opencode_tool_events(part: dict[str, Any], st: _OpenCodeState) -> list[dict[str, Any]]:
    """Translate one OpenCode ``tool_use`` part into ``tool_*`` and ``subagent_*`` events."""
    out: list[dict[str, Any]] = []
    name = str(part.get("tool") or "tool")
    call_id = str(part.get("callID") or part.get("id") or uuid.uuid4().hex)
    raw_state = part.get("state")
    state: dict[str, Any] = raw_state if isinstance(raw_state, dict) else {}
    raw_args = state.get("input")
    args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}
    child_id, model = _opencode_spawn_meta(state)
    title = str(state.get("title") or "").strip()
    if call_id not in st.tool_calls:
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
                    "summary": _cli_tool_summary(name, args) or title[:200],
                },
            )
        )
        if is_spawn_tool(name):
            st.spawn_calls.add(call_id)
            out.append(
                make_subagent_started(
                    st.turn_id, call_id, args, thread_id=child_id, description=title, model=model
                )
            )
    elif call_id in st.spawn_calls and (child_id or model):
        out.append(
            make_subagent_started(
                st.turn_id, call_id, args, thread_id=child_id, description=title, model=model
            )
        )
    shell = name.lower() in {"bash", "shell"}
    meta = state.get("metadata")
    metadata = meta if isinstance(meta, dict) else {}
    if str(state.get("status") or "") in {"completed", "error"}:
        st.terminals.clear(call_id)
        finished = _opencode_tool_finish(call_id, state, args, child_id, model, st)
        if shell:
            finished[0]["payload"].update(exit_fields(metadata.get("exit")))
            finished[0]["payload"].update(terminal_fields(metadata))
        out.extend(finished)
    elif shell:
        out.extend(
            st.terminals.preview(
                st.turn_id,
                call_id,
                metadata.get("output") or state.get("output"),
                metadata={"status": state.get("status"), **metadata},
            )
        )
    return out


def _opencode_step_usage(part: dict[str, Any], st: _OpenCodeState) -> list[dict[str, Any]]:
    tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
    norm = normalize_usage(tokens)
    st.steps += 1
    if st.usage_tracker is None:
        st.usage_tracker = LiveUsageTracker(
            st.turn_id, runner="opencode-cli", context_model=st.model
        )
    ev = st.usage_tracker.note_step_usage(
        str(part.get("id") or part.get("messageID") or f"opencode-step-{st.steps}"),
        norm, model=st.model,
        context_used=usage_context_tokens(norm, explicit_total=tokens.get("total")) or None,
    )
    st.usage.update(st.usage_tracker.real_usage)
    out = [ev] if ev is not None else []
    cost = part.get("cost")
    if isinstance(cost, int | float):
        st.cost_usd = (st.cost_usd or 0.0) + float(cost)
    if str(part.get("reason") or "") == "stop":
        st.status, st.error, st.limit = "done", None, None
        ctx_ev = st.usage_tracker.finish_context_event()
        if ctx_ev is not None:
            out.append(ctx_ev)
    return out


def translate_opencode_line(obj: dict[str, Any], st: _OpenCodeState) -> list[dict[str, Any]]:
    """One ``opencode run --format json`` object -> agent-chat events.

    Shape (opencode 1.18.23): ``{"type", "timestamp", "sessionID", "part"}``
    where ``type`` is ``step_start`` / ``text`` / ``reasoning`` / ``tool_use``
    / ``step_finish``, and ``part`` is the session record's part of that
    kind — a finished ``text`` part with its ``text``, a ``tool`` part with
    ``tool``, ``callID`` and ``state{status, input, output, title, time}``,
    a ``step-finish`` part with ``tokens{input, output, reasoning,
    cache{read, write}}`` and ``cost``. An ``error`` line carries
    ``error{name, data{message}}`` instead of a part.
    """
    out: list[dict[str, Any]] = []
    kind = str(obj.get("type") or "")
    sid = obj.get("sessionID")
    if sid and not st.vendor_session:
        st.vendor_session = str(sid)
    raw_part = obj.get("part")
    part: dict[str, Any] = raw_part if isinstance(raw_part, dict) else {}

    if kind == "text":
        text = str(part.get("text") or "")
        mid = str(part.get("id") or part.get("messageID") or uuid.uuid4().hex)
        if text.strip():
            st.emitted_text = True
            st.result_text = text
            # An answer after a retryable error means the retry worked.
            st.status, st.error, st.limit = "done", None, None
            out.append(
                make_event(
                    "assistant_text",
                    {"turn_id": st.turn_id, "message_id": mid, "text": text},
                )
            )
        return out

    if kind == "reasoning":
        text = str(part.get("text") or "")
        mid = str(part.get("id") or part.get("messageID") or uuid.uuid4().hex)
        if text.strip():
            out.append(
                make_event(
                    "reasoning",
                    {
                        "turn_id": st.turn_id,
                        "message_id": mid,
                        "text": text,
                        "duration_ms": _part_duration_ms(part),
                    },
                )
            )
        return out

    if kind == "tool_use":
        return _opencode_tool_events(part, st)

    if kind == "step_finish":
        return _opencode_step_usage(part, st)

    if kind == "error":
        err = obj["error"] if isinstance(obj.get("error"), dict) else {}
        data = err["data"] if isinstance(err.get("data"), dict) else {}
        message = data.get("message") or err.get("message") or err.get("name") or "error"
        # Terminal unless a later part shows the CLI retried and got through.
        st.status = "error"
        st.error = str(message)
        st.limit = limit_from_opencode_error(err)
        return out

    return out
