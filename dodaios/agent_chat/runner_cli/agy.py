"""Antigravity planning, model catalog and stream translator."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat import dodaios_harness, model_lists
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.cli_catalog import catalog_key
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.model_fallback import LimitSignal, limit_from_agy_result
from dodaios.agent_chat.permissions import (
    normalize_permission,
)
from dodaios.agent_chat.runner_cli.base import (
    _PREPARED_MODELS,
    _REMOTE_PLANNING,
    CLI_BINARIES,
    CliPlan,
    CliUnavailable,
    _catalog_cwd,
    _identity_message,
    _remember_models,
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

#: agy's print mode stops itself after 5 min unless told otherwise.
_AGY_PRINT_TIMEOUT: Final[str] = f"{365 * 24 * 3600}s"


def agy_argv_prefix() -> list[str]:
    from dodaios.google_cli.resolver import (
        GoogleCli,
        google_cli_compatibility_issue,
        resolve_google_cli,
    )

    try:
        cli = resolve_google_cli()
    except Exception:  # noqa: BLE001 — fall back to PATH below
        cli = None
        google_cli_compatibility_issue = None
        GoogleCli = None
    if cli is not None and cli.kind == "agy":
        prefix = list(cli.argv_prefix)
    else:
        binary = _rc._which(*CLI_BINARIES["agy-cli"])
        if not binary:
            raise CliUnavailable("Antigravity CLI (agy) is not installed or not on PATH.")
        prefix = [binary]
        cli = GoogleCli(kind="agy", argv_prefix=prefix) if GoogleCli is not None else None
    if cli is not None and google_cli_compatibility_issue is not None:
        # An agy too old for the flags below dies at Go flag parsing with exit 2
        # before the prompt is read (agy 1.0.8, live 2026-11-30). Fail here with
        # the update command instead — the turn error shows it verbatim.
        issue = google_cli_compatibility_issue(cli)
        if issue:
            raise CliUnavailable(issue)
    return prefix


#: agy's own model ids as of 1.5.21, for a login whose ``agy models`` has never
#: answered here. Any list agy gave (``model_lists``) replaces this one.
AGY_FALLBACK_MODELS: Final[tuple[tuple[str, str, tuple[str, ...]], ...]] = (
    ("gemini-4-neon", "Gemini 4 Neon", ("low", "medium", "high", "xhigh")),
    ("gemini-4-carbon", "Gemini 4 Carbon", ("low", "medium", "high")),
    ("gemini-4-hydrogen", "Gemini 4 Hydrogen", ("low", "medium", "high", "xhigh")),
    ("gemini-pro-orchestrator-neon", "Orchestrator (Neon)", ()),
    ("gemini-pro-orchestrator", "Orchestrator (Carbon)", ()),
    ("gemini-pro-orchestrator-argon", "Orchestrator (Argon)", ()),
    ("claude-opus-5-5", "Claude Opus 5.5", ("low", "medium", "high")),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5", ("low", "medium", "high")),
)


_AGY_EFFORT_SUFFIXES: Final[tuple[str, ...]] = ("low", "medium", "high", "xhigh", "max")
#: The levels every agy model family has had; the ones above are per model.
_AGY_COMMON_EFFORTS: Final[tuple[str, ...]] = ("low", "medium", "high")


def _split_effort(model: str) -> tuple[str, str]:
    """``gemini-4-neon-xhigh`` -> its base id and level; no suffix = ``(id, "")``."""
    for suffix in _AGY_EFFORT_SUFFIXES:
        if model.endswith("-" + suffix):
            return model[: -(len(suffix) + 1)], suffix
    return model, ""


def agy_lists(rows: list[dict[str, Any]] | None, model: str) -> bool:
    """Whether ``rows`` (a folded catalog) offers ``model``.

    Also true for a pick saved with its level in the id
    (``gemini-4-hydrogen-xhigh``), which the folded catalog lists as a level.
    """
    base, suffix = _split_effort(model)
    return any(
        row.get("id") == model
        or (suffix and row.get("id") == base and suffix in (row.get("efforts") or ()))
        for row in rows or ()
    )


def _vendor(model: str) -> str:
    """The family an id belongs to: ``gemini``, ``claude``, ``gpt``.

    agy offers several vendors' models. Version numbers only compare within one
    vendor, so the picker ranks each vendor's models on their own.
    """
    return model.partition("-")[0]


def agy_model_catalog(raw_models: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Fold agy's suffixed ids into base models with an effort ladder each.

    ``agy models`` lists ``gemini-3.5-flash-low`` / ``-medium`` / ``-high``
    as three ids; the composer shows ONE model with a three-step effort
    pick, so this folds ``<base>-<effort>`` onto ``<base>`` and records the
    efforts seen. Ids without a suffix (the Claude models, ``gpt-oss-120b``)
    keep an empty ladder = no effort pick. ``None`` (no list readable) gives
    the fallback table.
    """
    if not raw_models:
        return [
            {"id": mid, "label": label, "efforts": list(efforts), "vendor": _vendor(mid)}
            for mid, label, efforts in AGY_FALLBACK_MODELS
        ]
    order: list[str] = []
    efforts: dict[str, list[str]] = {}
    labels: dict[str, str] = {}
    for m in raw_models:
        mid = str(m.get("id") or "").strip()
        if not mid:
            continue
        label = str(m.get("label") or mid)
        base, suffix = _split_effort(mid)
        if base not in efforts:
            efforts[base] = []
            order.append(base)
            labels[base] = _strip_effort_label(label) if suffix else label
        if suffix and suffix not in efforts[base]:
            efforts[base].append(suffix)
    return [
        {
            "id": base,
            "label": labels[base],
            "efforts": sorted(efforts[base], key=_AGY_EFFORT_SUFFIXES.index),
            "vendor": _vendor(base),
        }
        for base in order
    ]


def _strip_effort_label(label: str) -> str:
    # "Gemini 3.5 Flash (High)" -> "Gemini 3.5 Flash"
    for sfx in ("(Low)", "(Medium)", "(High)", "(XHigh)", "(Max)"):
        if label.endswith(sfx):
            return label[: -len(sfx)].rstrip()
    return label


def _agy_catalog_is_live() -> bool:
    """The cached catalog is what ``agy models`` answered, not the fallback table."""
    if not _rc._AGY_CATALOG.get("live"):
        return False
    key = _agy_catalog_key(_rc.agy_argv_prefix(), _rc._account_env("antigravity"))
    return _rc._AGY_CATALOG.get("key") == key


def agy_model_args(
    model: str,
    effort: str,
    catalog: list[dict[str, Any]] | None = None,
    *,
    live: bool = False,
) -> list[str]:
    """The ``--model`` / ``--effort`` pair agy accepts for a base id + effort.

    agy is strict: it takes only the levels a model has (Carbon stops at
    high, Neon goes to xhigh), a suffixed id FORBIDS ``--effort``, and so do
    the models without levels (the Orchestrators). Older versions also
    REQUIRE it on a base Gemini id. The catalog says which is which; without
    one the fallback table does.
    """
    rows = catalog or agy_model_catalog(None)
    by_id = {r["id"]: r for r in rows}
    if live and catalog and model and not agy_lists(catalog, model):
        # The installed agy listed its models and this one is not among them (a
        # saved choice from the curated list, e.g. ``gemini-3.1-pro``): agy
        # would refuse it, so it runs its own default model instead.
        log.warning("agent chat: agy has no model %r; using its default", model)
        model = ""
    if not model:
        # Default model: agy accepts ``--effort`` alone. Which model that is
        # (and so whether it goes above high) is not known here.
        return ["--effort", _common_effort(effort)] if effort in _AGY_EFFORT_SUFFIXES else []
    ladder = list((by_id.get(model) or {}).get("efforts") or [])
    if not ladder:
        return ["--model", model, *_effort_without_ladder(model, effort)]
    if ladder == ["medium"] and model.startswith("gpt-oss"):
        # gpt-oss-120b: the bare id runs; ``-medium`` is the only suffix.
        return ["--model", model]
    level = effort if effort in ladder else _nearest_lower(effort, ladder)
    return ["--model", model, "--effort", level]


def _effort_without_ladder(model: str, effort: str) -> list[str]:
    """The ``--effort`` pair for a model no list gives levels for.

    A Gemini base id newer than the list still requires one on older agy
    versions (discovery failed, or listed the bare id without its levels). A
    suffixed id already names its level, and any other id takes none.
    """
    if not _is_base_gemini_id(model):
        return []
    level = _common_effort(effort) if effort in _AGY_EFFORT_SUFFIXES else _AGY_DEFAULT_EFFORT
    return ["--effort", level]


#: The level a base Gemini id newer than the catalog runs at when nobody chose
#: one: every Gemini ladder agy publishes has it (Pro knows only low/high).
_AGY_DEFAULT_EFFORT: Final = "high"


def _is_base_gemini_id(model: str) -> bool:
    """``gemini-3.8-flash`` yes; ``gemini-3.8-flash-high`` and ``claude-…`` no.

    Nor ``gemini-pro-orchestrator``: without a version it is not a model with
    levels, and agy refuses ``--effort`` beside it.
    """
    return bool(re.match(r"gemini-\d", model)) and not _split_effort(model)[1]


def _common_effort(effort: str) -> str:
    """``effort`` capped at the top level every model has (xhigh, max -> high)."""
    return effort if effort in _AGY_COMMON_EFFORTS else _AGY_COMMON_EFFORTS[-1]


def _nearest_lower(effort: str, ladder: list[str]) -> str:
    order = list(_AGY_EFFORT_SUFFIXES)
    if effort not in order:
        return "high" if "high" in ladder else ladder[0]
    idx = order.index(effort)
    lower = [lvl for lvl in ladder if order.index(lvl) <= idx]
    return lower[-1] if lower else ladder[0]


def plan_agy(
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    permission_mode: str,
    resume: str | None,
    identity: dodaios_harness.Identity | None = None,
    cloud: bool = False,
    cloud_env: str = "",
) -> CliPlan:
    mode = normalize_permission("agy-cli", permission_mode)
    # agy has no system-prompt flag: the identity rides in front of the prompt
    # on stdin, on a fresh conversation (a resumed one already knows).
    prompt = _identity_message("agy-cli", prompt, identity, resume)
    work = _resolved_cwd(cwd)
    if identity is not None and not cloud:
        # agy has no --mcp-config; a workspace plugin is how print-mode
        # actually sees Jarvis' tools (gmail, linear, the rest of the gateway).
        dodaios_harness.install_agy_jarvis_plugin(work, identity.session_id)
    argv = [
        *_rc.agy_argv_prefix(),
        "--output-format",
        "stream-json",
    ]
    if cloud:
        argv.append("--remote-agent")
        if cloud_env:
            argv += ["--project", cloud_env]
    else:
        argv += ["--add-dir", str(work)]
    argv += [
        # agy's own print timeout is 5 min; a turn here has no limit.
        "--print-timeout",
        _AGY_PRINT_TIMEOUT,
    ]
    if mode == "plan":
        argv += ["--mode", "plan"]
    else:
        if not cloud:
            # Print-mode agy 1.1.26: a tool that still wants a confirmation is
            # soft-denied and the process exits. ``accept-edits`` still asks for
            # RunCommand, so without this flag the turn dies after the first
            # shell call (live 2026-09-04, society:test / society:gamil-agent).
            argv += ["--dangerously-skip-permissions"]
        if mode == "accept-edits":
            argv += ["--mode", "accept-edits"]
    # A local catalog cannot replace a model selected for a different host.
    remote = cloud or _REMOTE_PLANNING.get()
    argv += agy_model_args(
        model, effort, None if remote else _rc._agy_catalog_cached(),
        live=not remote and _agy_catalog_is_live(),
    )
    if resume:
        argv += ["--conversation", resume]
    env = dodaios_harness.apply_env(_rc._account_env("antigravity"))
    env.setdefault("AGY_CLI_HIDE_LOGO", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    # Prompt on stdin: no argv length limit, and no ``-p`` that could swallow
    # the next flag as its value.
    return CliPlan(argv, env, prompt, "agy", resume)


_AGY_CATALOG: dict[str, Any] = {"at": 0.0, "rows": None}

_AGY_CATALOG_TTL_S: Final[float] = 600.0

#: After a read that failed, the next one may start this soon.
_AGY_RETRY_S: Final[float] = 30.0

#: How long a picker's background read may take. ``agy models`` starts every
#: MCP server first: 6 to 27 s on a desktop, over a minute on a busy machine.
#: The old 8 s limit stopped most reads, so the picker kept the shipped list.
_AGY_READ_TIMEOUT_S: Final[float] = 120.0

#: The most a starting turn (or a check before one) waits for the list.
AGY_TURN_TIMEOUT_S: Final[float] = 8.0

#: A turn trusts a saved list this old without asking agy again.
_AGY_KNOWN_FOR_TURN_S: Final[float] = 24 * 3600.0


def _agy_catalog_key(argv: list[str], env: dict[str, str]) -> str:
    """The login and binary a list belongs to.

    Not the project folder: the probe never runs there (``agy_probe_cwd``) and
    agy lists the same models everywhere. With the folder in the key, opening
    a thread in another project threw the list away.
    """
    return catalog_key(argv, env, Path.home())


def _agy_catalog_cached() -> list[dict[str, Any]] | None:
    """The list known for this login: this run's, else the saved one."""
    prepared = _PREPARED_MODELS.get()
    if prepared is not None and "agy-cli" in prepared:
        return prepared["agy-cli"]
    key = _agy_catalog_key(_rc.agy_argv_prefix(), _rc._account_env("antigravity"))
    rows = _rc._AGY_CATALOG.get("rows") if _rc._AGY_CATALOG.get("key") == key else None
    return rows if isinstance(rows, list) else model_lists.recall("agy-cli")


def agy_probe_cwd() -> Path:
    """An empty, app-owned folder the ``agy models`` probe runs in.

    agy boots every MCP server of its global ``mcp_config.json`` even for
    ``models``, through ``cmd.exe`` on Windows. A server argument like
    ``pkg@>=0.26.0`` reaches cmd unquoted and its ``>`` redirects into an
    empty file named ``0.26.0`` in the probe's folder. Run in an agent's
    workspace (or the home folder) that left a stray file in every fresh
    agent; this scratch folder keeps it out of anything the person reads.
    """
    from dodaios.core.private_tmp import private_temp_folder

    try:
        return private_temp_folder("dodaios-agy-probe")
    except OSError:
        return _catalog_cwd()


def read_agy_models(
    timeout_s: float = _AGY_READ_TIMEOUT_S,
    *,
    required_model: str = "",
    prefer_known: bool = False,
) -> list[dict[str, Any]]:
    """``agy --output-format json models`` -> the folded catalog (cached 10 min).

    Blocking (a subprocess of 6 s to over a minute) — call it off the event
    loop. A read that fails gives the last list agy answered with for this
    login, or the fallback table if it never has. It is tried again after
    :data:`_AGY_RETRY_S`.

    ``prefer_known`` is for a starting turn, which must not wait for a fresh
    read: a list from the last day answers at once unless ``required_model``
    is missing from it.
    """
    env = _rc._account_env("antigravity")
    argv = _rc.agy_argv_prefix()
    key = _agy_catalog_key(argv, env)
    rows = _agy_rows_on_hand(key, required_model, prefer_known)
    if rows is None:
        raw = _ask_agy(argv, env, timeout_s)
        if raw:
            rows = agy_model_catalog(raw)
            model_lists.remember("agy-cli", rows)
        else:
            rows = model_lists.recall("agy-cli") or agy_model_catalog(None)
        # Stamped when the read ENDS: a 27 s read must not use up its own lifetime.
        _rc._AGY_CATALOG.update(rows=rows, at=time.monotonic(), key=key, live=bool(raw))
    _remember_models("agy-cli", rows)
    return list(rows)


def read_agy_models_for_turn(model: str) -> list[dict[str, Any]]:
    """The catalog a starting turn on ``model`` is planned with (see ``prefer_known``)."""
    return _rc.read_agy_models(
        timeout_s=AGY_TURN_TIMEOUT_S, required_model=model, prefer_known=True
    )


def _agy_rows_on_hand(
    key: str, required_model: str, prefer_known: bool
) -> list[dict[str, Any]] | None:
    """A list that answers without asking agy, or ``None`` when it has to be asked."""

    def enough(rows: list[dict[str, Any]] | None) -> bool:
        return rows is not None and (not required_model or agy_lists(rows, required_model))

    cache = _rc._AGY_CATALOG
    cached = cache.get("rows") if cache.get("key") == key else None
    ttl = _AGY_CATALOG_TTL_S if cache.get("live") else _AGY_RETRY_S
    if enough(cached) and time.monotonic() - cache["at"] < ttl:
        return cached
    if prefer_known:
        known = model_lists.recall("agy-cli", max_age_s=_AGY_KNOWN_FOR_TURN_S)
        if enough(known):
            return known
    return None


def _ask_agy(argv: list[str], env: dict[str, str], timeout_s: float) -> list[dict[str, Any]] | None:
    """What ``agy models`` answers, unfolded; ``None`` when it does not answer."""
    import subprocess

    env.setdefault("AGY_CLI_HIDE_LOGO", "1")
    try:
        proc = subprocess.run(  # noqa: S603 — fixed argv, no shell
            [*argv, "--output-format", "json", "models"],
            capture_output=True,
            timeout=timeout_s,
            env=env,
            # Never the workspace: see agy_probe_cwd.
            cwd=str(agy_probe_cwd()),
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        text = proc.stdout.decode("utf-8", errors="replace")
        for line in text.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            obj = json.loads(line)
            data = ((obj.get("command") or {}).get("data") or {}) if isinstance(obj, dict) else {}
            models = data.get("models") if isinstance(data, dict) else None
            if isinstance(models, list):
                return [m for m in models if isinstance(m, dict) and m.get("id")]
    except (CliUnavailable, OSError, ValueError, subprocess.SubprocessError) as exc:
        log.info("agent chat: agy models unavailable (%s)", type(exc).__name__)
    return None


# ------------------------------------------------------------ agy translation


@dataclass(slots=True)
class _AgyState:
    turn_id: str
    model: str = ""
    terminals: TerminalActivity = field(default_factory=TerminalActivity, init=False)
    vendor_session: str | None = None
    status: str = "done"
    error: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    emitted_text: bool = False
    result_text: str = ""
    #: step_index -> wall-clock start, for tool durations
    started_at: dict[int, float] = field(default_factory=dict)
    #: step_index of tool steps already announced
    tool_steps: set[int] = field(default_factory=set)
    #: step_index of tool steps that spawned a sub-agent
    spawn_steps: set[int] = field(default_factory=set)
    #: sub-agent conversation_id -> spawning call_id
    agents: dict[str, str] = field(default_factory=dict)
    #: text per agent_response step (a DONE step repeats its last delta)
    text_acc: dict[int, str] = field(default_factory=dict)
    #: single-step context window reading from the latest step_update usage
    context_used: int = 0
    context_window: int | None = None
    context_model: str = ""
    #: What the stream said about a usage / rate limit (``model_fallback``).
    limit: LimitSignal = field(default_factory=LimitSignal)
    usage_tracker: LiveUsageTracker | None = None


def _agy_tracker(st: _AgyState) -> LiveUsageTracker:
    if st.usage_tracker is None:
        from dodaios.agent_chat.context_window import resolved_window

        model = st.context_model or st.model
        st.usage_tracker = LiveUsageTracker(
            st.turn_id, runner="agy-cli", context_model=model,
            context_window=st.context_window or resolved_window(model),
        )
    return st.usage_tracker


def _agy_step_usage(step_usage: dict[str, Any], idx: int, st: _AgyState) -> list[dict[str, Any]]:
    _agy_take_context(step_usage, st)
    norm = normalize_usage(step_usage)
    used = usage_context_tokens(norm, explicit_total=step_usage.get("total_tokens"))
    raw_window = step_usage.get("context_window")
    window = (
        int(raw_window)
        if isinstance(raw_window, int | float) and raw_window > 0
        else None
    )
    tracker = _agy_tracker(st)
    ev = tracker.note_step_usage(
        f"agy-step-{idx}", norm, model=st.context_model or st.model,
        context_used=used or None, context_window=window,
    )
    st.usage.update(tracker.real_usage)
    return [ev] if ev is not None else []


def _agy_result_usage(usage: dict[str, Any], st: _AgyState) -> list[dict[str, Any]]:
    tracker = _agy_tracker(st)
    ev = tracker.note_cumulative_usage(
        normalize_usage(usage), model=st.context_model or st.model
    )
    st.usage.update(tracker.real_usage)
    if st.context_used <= 0 and not st.tool_steps:
        _agy_take_context(usage, st)
    return [ev] if ev is not None else []


_AGY_TOOL_SUMMARY_KEYS: Final[tuple[str, ...]] = (
    "CommandLine",
    "AbsolutePath",
    "TargetFile",
    "Pattern",
    "SearchDirectory",
    "DirectoryPath",
    "Query",
    "Url",
)


def _agy_summary(params: Any) -> str:
    if not isinstance(params, dict):
        return ""
    for key in _AGY_TOOL_SUMMARY_KEYS:
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip().splitlines()[0][:200]
    first = next((v for v in params.values() if isinstance(v, str) and v.strip()), "")
    return first.splitlines()[0][:200] if first else ""


def _agy_tool_finish(
    su: dict[str, Any],
    info: dict[str, Any],
    params: Any,
    idx: int,
    call_id: str,
    state: str,
    st: _AgyState,
) -> list[dict[str, Any]]:
    """Build the ``tool_result`` (and sub-agent lifecycle event) for a finished agy tool step."""
    err = info.get("error")
    err_text = str(err.get("message") or err) if isinstance(err, dict) else str(err or "")
    output = _content_text(info.get("output"))
    is_error = state != "DONE" or bool(err_text)
    if is_error and err_text:
        output = (output.rstrip() + ("\n" if output else "") + err_text).strip()
    dur = su.get("duration_seconds")
    started = st.started_at.get(idx)
    if isinstance(dur, int | float):
        duration_ms: int | None = int(float(dur) * 1000)
    elif started:
        duration_ms = int((time.perf_counter() - started) * 1000)
    else:
        duration_ms = None
    out = [
        make_event(
            "tool_result",
            {
                "turn_id": st.turn_id,
                "call_id": call_id,
                "output": output or ("done" if not is_error else "failed"),
                "is_error": is_error,
                "duration_ms": duration_ms,
            },
        )
    ]
    if idx not in st.spawn_steps:
        return out
    is_receipt, child_id = parse_launch_receipt(output)
    if is_receipt:
        if child_id:
            st.agents[child_id] = call_id
        out.append(
            make_subagent_started(st.turn_id, call_id, params, background=True, thread_id=child_id)
        )
    else:
        out.append(
            make_subagent_finished(
                st.turn_id, call_id, is_error=is_error, summary=output, duration_ms=duration_ms
            )
        )
    return out


def _agy_tool_events(
    su: dict[str, Any], idx: int, state: str, st: _AgyState
) -> list[dict[str, Any]]:
    """Translate one agy ``tool`` (or sub-agent) step update into chat events."""
    out: list[dict[str, Any]] = []
    raw_info = su.get("tool_info")
    info: dict[str, Any] = raw_info if isinstance(raw_info, dict) else {}
    name = str(su.get("tool_name") or info.get("name") or "tool")
    params = info.get("parameters")
    call_id = f"agy-step-{idx}"
    if idx not in st.tool_steps:
        st.tool_steps.add(idx)
        st.started_at[idx] = time.perf_counter()
        out.append(
            make_event(
                "tool_call",
                {
                    "turn_id": st.turn_id,
                    "call_id": call_id,
                    "name": name,
                    "input": params if isinstance(params, dict) else {"input": params},
                    "summary": _agy_summary(params),
                },
            )
        )
        if is_spawn_tool(name):
            st.spawn_steps.add(idx)
            # Antigravity's invoke_subagent always runs asynchronously in the background.
            bg = True if name.strip().lower() == "invoke_subagent" else None
            out.append(make_subagent_started(st.turn_id, call_id, params, background=bg))
    terminal = name.lower() in {"run_command", "run_terminal_command", "bash", "shell"}
    if state in {"DONE", "ERROR", "CANCELED", "INVALID", "HALTED"}:
        st.terminals.clear(call_id)
        finished = _agy_tool_finish(su, info, params, idx, call_id, state, st)
        if terminal:
            finished[0]["payload"].update(exit_fields(info.get("exit_code")))
            finished[0]["payload"].update(terminal_fields({"status": state, **info}))
        out.extend(finished)
    elif terminal:
        out.extend(
            st.terminals.preview(
                st.turn_id, call_id, _content_text(info.get("output")),
                metadata={"status": state, **info},
            )
        )
    return out


def _agy_take_context(raw: dict[str, Any], st: _AgyState) -> dict[str, Any] | None:
    """Update ``st``'s single-step context reading from an agy ``usage`` dict."""
    from dodaios.agent_chat.context_window import learn_window, resolved_window
    from dodaios.agent_chat.context_window import reading as context_reading

    model = str(raw.get("model") or st.context_model or st.model).strip()
    if model:
        st.context_model = model
    for size_key in ("context_window", "contextWindow", "max_context_tokens", "size"):
        size = raw.get(size_key)
        if isinstance(size, int | float) and size > 0:
            st.context_window = int(size)
            if model:
                learn_window(model, int(size))
            break
    explicit = raw.get("used")
    if isinstance(explicit, int | float) and explicit > 0:
        used = int(explicit)
    else:
        raw_inp = raw.get("input_tokens")
        raw_cached = raw.get("cache_read_tokens")
        raw_out = raw.get("output_tokens")
        inp = int(raw_inp) if isinstance(raw_inp, int | float) else 0
        cached = int(raw_cached) if isinstance(raw_cached, int | float) else 0
        out = int(raw_out) if isinstance(raw_out, int | float) else 0
        used = inp + cached + out
    if used <= 0:
        return None
    st.context_used = used
    return context_reading(
        used, st.context_model, st.context_window or resolved_window(st.context_model)
    )


def translate_agy_line(obj: dict[str, Any], st: _AgyState) -> list[dict[str, Any]]:
    """One ``agy --output-format stream-json`` object -> agent-chat events.

    Shape (agy 1.1.19): ``{"event": "init" | "step_update" | "result", ...}``.
    A ``step_update`` carries ``step_index``, ``state`` (ACTIVE / DONE /
    ERROR / ...), ``step_type`` (``agent_response`` with ``text_delta``;
    ``tool`` with ``tool_name`` + ``tool_info{name, parameters, output?,
    error?}``) and, on DONE, ``duration_seconds`` + ``usage``. The final
    ``result`` carries ``status`` (SUCCESS / ERROR / CANCELED / ...),
    ``response``, ``error`` and the conversation id.
    """
    out: list[dict[str, Any]] = []
    kind = str(obj.get("event") or "")
    if kind == "init":
        cid = obj.get("conversation_id")
        if cid:
            st.vendor_session = str(cid)
        model = str(obj.get("model") or "").strip()
        if model:
            st.context_model = model
            st.model = model
        for size_key in ("context_window", "contextWindow", "max_context_tokens"):
            size = obj.get(size_key)
            if isinstance(size, int | float) and size > 0:
                st.context_window = int(size)
                break
        return out

    if kind == "step_update":
        su = obj.get("step_update") or {}
        if not isinstance(su, dict):
            return out
        cid = su.get("conversation_id")
        if cid and not st.vendor_session:
            st.vendor_session = str(cid)
        model = str(su.get("model") or "").strip()
        if model:
            st.context_model = model
            st.model = model
        try:
            idx = int(su.get("step_index") or 0)
        except (TypeError, ValueError):
            idx = 0
        state = str(su.get("state") or "")
        stype = str(su.get("step_type") or "")
        step_usage = su.get("usage")
        if isinstance(step_usage, dict):
            out.extend(_agy_step_usage(step_usage, idx, st))

        if stype == "agent_response":
            delta = str(su.get("text_delta") or "")
            if delta:
                acc = st.text_acc.get(idx, "")
                # The DONE step repeats the last delta — do not double it.
                if state == "DONE" and acc.endswith(delta):
                    delta = ""
            if delta:
                st.text_acc[idx] = st.text_acc.get(idx, "") + delta
                st.emitted_text = True
                out.append(
                    make_event(
                        "text_delta",
                        {"turn_id": st.turn_id, "message_id": f"agy-{idx}", "text": delta},
                    )
                )
            if state in {"DONE", "ERROR"} and st.text_acc.get(idx, "").strip():
                out.append(
                    make_event(
                        "assistant_text",
                        {
                            "turn_id": st.turn_id,
                            "message_id": f"agy-{idx}",
                            "text": st.text_acc[idx],
                        },
                    )
                )
            return out

        if stype in {"tool", "subagent", "invoke_subagent"}:
            out.extend(_agy_tool_events(su, idx, state, st))
            return out
        return out

    if kind == "result":
        res = obj.get("result") if isinstance(obj.get("result"), dict) else obj
        cid = res.get("conversation_id")
        if cid:
            st.vendor_session = str(cid)
        model = str(res.get("model") or "").strip()
        if model:
            st.context_model = model
        status = str(res.get("status") or "SUCCESS").upper()
        st.result_text = str(res.get("response") or "")
        usage = res.get("usage") or {}
        if isinstance(usage, dict):
            out.extend(_agy_result_usage(usage, st))
        if st.context_used > 0:
            _agy_tracker(st).note_context(
                st.context_used, st.context_window, st.context_model or st.model
            )
        final_context = _agy_tracker(st).finish_context_event()
        if final_context is not None:
            out.append(final_context)
        if status == "SUCCESS":
            st.status = "done"
            st.error = None
            st.limit = LimitSignal()
        elif status in {"CANCELED", "INTERRUPTED"}:
            st.status = "error"
            st.error = str(res.get("error") or f"agy stopped the turn ({status.lower()})")
        else:
            st.status = "error"
            st.error = str(res.get("error") or f"agy reported {status}")
            limit_from_agy_result(st.limit, res)
        return out
    return out


def _agy_model_ladder(model: str) -> list[str] | None:
    """agy's effort levels for ``model`` from the cached catalog (``None`` = unknown)."""
    try:
        rows = _rc._agy_catalog_cached()
    except CliUnavailable:  # agy is missing: the planner reports that right after this
        return None
    for row in rows or []:
        if row.get("id") == model and "efforts" in row:
            return list(row["efforts"])
    return None


def _agy_effective_effort(model: str, effort: str) -> str:
    """The ``--effort`` value agy is launched with for ``model`` + ``effort``."""
    try:
        rows = _rc._agy_catalog_cached()
    except CliUnavailable:  # agy is missing: the planner reports that right after this
        rows = None
    args = agy_model_args(model, effort, rows)
    return args[args.index("--effort") + 1] if "--effort" in args else ""
