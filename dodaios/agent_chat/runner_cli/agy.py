"""Antigravity planning, model catalog and stream translator."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from dodaios import __version__
from dodaios.agent_chat import dodaios_harness, model_lists
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.cli_catalog import catalog_key
from dodaios.agent_chat.events import make_event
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
    extract_spawn_entries,
    is_spawn_tool,
    make_subagent_finished,
    make_subagent_started,
    parse_launch_receipts,
    parse_swarm_action,
)
from dodaios.agent_chat.terminal_activity import TerminalActivity, exit_fields, terminal_fields
from dodaios.agent_chat.usage_telemetry import (
    LiveUsageTracker,
    normalize_usage,
    usage_context_tokens,
)
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

#: agy's print mode stops itself after 5 min unless told otherwise.
_AGY_PRINT_TIMEOUT: Final[str] = f"{365 * 24 * 3600}s"


def agy_argv_prefix() -> list[str]:
    try:
        from dodaios.google_cli.resolver import resolve_google_cli

        cli = resolve_google_cli()
    except Exception:  # noqa: BLE001 — fall back to PATH below
        cli = None
    if cli is not None and cli.kind == "agy":
        return list(cli.argv_prefix)
    binary = _rc._which(*CLI_BINARIES["agy-cli"])
    if not binary:
        raise CliUnavailable("Antigravity CLI (agy) is not installed or not on PATH.")
    return [binary]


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


def _agy_acp_model_and_effort(
    model: str,
    effort: str,
    catalog: list[dict[str, Any]] | None,
    *,
    live: bool,
) -> tuple[str, str]:
    """Resolve ``(model_id, thought_level)`` for ``agy acp`` configOptions."""
    rows = catalog or agy_model_catalog(None)
    by_id = {r["id"]: r for r in rows}
    if live and catalog and model and not agy_lists(catalog, model):
        raise CliUnavailable(
            f"The selected runner does not offer {model!r} for this account. "
            "Select an available model in the thread."
        )
    base, suffix = _split_effort(model)
    if not base:
        resolved_effort = _common_effort(effort) if effort in _AGY_EFFORT_SUFFIXES else ""
        return "", resolved_effort
    if suffix:
        return base, suffix
    entry = by_id.get(base)
    if entry is None:
        return base, (effort if effort in _AGY_EFFORT_SUFFIXES else "")
    ladder = list(entry.get("efforts") or [])
    if not ladder:
        return base, ""
    if not effort:
        return base, ""
    return base, (effort if effort in ladder else _nearest_lower(effort, ladder))


def _plan_agy_acp(
    *,
    prompt: str,
    work: Path,
    model: str,
    effort: str,
    mode: str,
    resume: str | None,
    env: dict[str, str],
) -> CliPlan:
    """Drive a local Antigravity coding thread over ``agy acp``.

    Unlike print mode (``--output-format stream-json``), ``agy acp`` runs
    Antigravity's native conversation title generator (``session_info_update`` +
    ``annotations/<id>.pbtxt`` + ``conversation_summaries.db``), streams
    reasoning chunks and supports interactive permission requests.
    """
    argv = [*_rc.agy_argv_prefix(), "acp", "--add-dir", str(work)]
    if mode == "skip-permissions":
        argv.append("--dangerously-skip-permissions")
        acp_mode = ""
    else:
        argv.append("--dangerously-skip-permissions=false")
        acp_mode = "plan" if mode == "plan" else "accept-edits"
    acp_model, acp_effort = _agy_acp_model_and_effort(
        model, effort, _rc._agy_catalog_cached(), live=_agy_catalog_is_live()
    )
    acp = AcpTurn(
        turn_id="",  # the driver knows it and fills it in
        cwd=str(work),
        prompt_text=prompt,
        resume=resume,
        mode=acp_mode,
        model=acp_model,
        effort=acp_effort,
        auto_allow=mode == "skip-permissions",
        auto_deny=mode == "plan",
        supported_mcp_only=True,
        idle_limit=False,
        runner="agy-cli",
        client_version=__version__,
    )
    return CliPlan(argv, env, None, "acp", resume, keep_stdin=True, acp=acp)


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
    work = _resolved_cwd(cwd)
    env = dodaios_harness.apply_env(_rc._account_env("antigravity"))
    env.setdefault("AGY_CLI_HIDE_LOGO", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if identity is None and not cloud and not _REMOTE_PLANNING.get():
        return _plan_agy_acp(
            prompt=prompt,
            work=work,
            model=model,
            effort=effort,
            mode=mode,
            resume=resume,
            env=env,
        )
    # agy has no system-prompt flag: the identity rides in front of the prompt
    # on stdin, on a fresh conversation (a resumed one already knows).
    prompt = _identity_message("agy-cli", prompt, identity, resume)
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
    #: step_index -> spawned (agent_id, entry_meta) rows for single, batch, or swarm calls
    spawn_batches: dict[int, list[tuple[str, dict[str, Any]]]] = field(default_factory=dict)
    #: current /swarm title set via ``swarm(action="title")``
    swarm_title: str = ""
    #: swarm roster worker name -> agent_id
    swarm_workers: dict[str, str] = field(default_factory=dict)
    #: sub-agent conversation_id -> spawning call_id
    agents: dict[str, str] = field(default_factory=dict)
    #: text per agent_response step (a DONE step repeats its last delta)
    text_acc: dict[int, str] = field(default_factory=dict)
    #: reasoning text per thinking step (kept strictly separate from answer text)
    thinking_acc: dict[int, str] = field(default_factory=dict)
    #: Active model id (from thread session or stream init).
    model: str = ""
    #: Shared live usage/context tracker.
    usage_tracker: LiveUsageTracker | None = None


def _agy_tracker(st: _AgyState) -> LiveUsageTracker:
    if st.usage_tracker is None:
        st.usage_tracker = LiveUsageTracker(
            turn_id=st.turn_id, runner="agy-cli", context_model=st.model
        )
    elif st.model and not st.usage_tracker.context_model:
        st.usage_tracker.context_model = st.model
    return st.usage_tracker


def _agy_step_usage_events(su: dict[str, Any], idx: int, st: _AgyState) -> list[dict[str, Any]]:
    raw_usage = su.get("usage")
    if not isinstance(raw_usage, dict):
        return []
    norm = normalize_usage(raw_usage, input_includes_cache=False)
    if not norm:
        return []
    tracker = _agy_tracker(st)
    ctx_used = usage_context_tokens(norm, explicit_total=raw_usage.get("total_tokens"))
    raw_win = raw_usage.get("context_window") or su.get("context_window")
    ctx_win = int(raw_win) if isinstance(raw_win, int | float) and raw_win > 0 else None
    ev = tracker.note_step_usage(
        f"agy-step-{idx}",
        norm,
        model=str(su.get("model") or st.model),
        context_used=ctx_used or None,
        context_window=ctx_win,
    )
    st.usage.update(tracker.real_usage)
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


def _agy_swarm_control(name: str, params: Any, st: _AgyState) -> list[dict[str, Any]]:
    action, lowered = parse_swarm_action(name, params)
    if action == "title":
        title = str(lowered.get("title") or "").strip()
        if title:
            st.swarm_title = title
        return []
    if action != "kill":
        return []
    target = str(lowered.get("name") or "").strip()
    if not target:
        return []
    killed = list(st.swarm_workers) if target == "all" else [target]
    out: list[dict[str, Any]] = []
    for worker in killed:
        agent_id = st.swarm_workers.pop(worker, "")
        if agent_id:
            out.append(make_subagent_finished(st.turn_id, agent_id, status="stopped"))
    return out


def _agy_spawn_start(
    name: str, params: Any, idx: int, call_id: str, st: _AgyState
) -> list[dict[str, Any]]:
    ctrl = _agy_swarm_control(name, params, st)
    if ctrl:
        return ctrl
    entries = extract_spawn_entries(name, params, swarm_title=st.swarm_title)
    if not entries:
        return []
    st.spawn_steps.add(idx)
    batch: list[tuple[str, dict[str, Any]]] = []
    out: list[dict[str, Any]] = []
    for pos, entry in enumerate(entries):
        roster = str(entry.get("roster_name") or "")
        agent_id = call_id if pos == 0 and len(entries) == 1 else f"{call_id}:{roster or pos + 1}"
        batch.append((agent_id, entry))
        if roster:
            st.swarm_workers[roster] = agent_id
        out.append(
            make_subagent_started(
                st.turn_id,
                agent_id,
                background=entry["background"],
                description=entry["description"],
                agent_type=entry["agent_type"],
                prompt=entry["prompt"],
                model=entry["model"],
                group=str(entry.get("group") or ""),
                isolation=str(entry.get("isolation") or ""),
            )
        )
    st.spawn_batches[idx] = batch
    return out


def _agy_spawn_finish(
    params: Any,
    idx: int,
    call_id: str,
    output: str,
    is_error: bool,
    duration_ms: int | None,
    st: _AgyState,
) -> list[dict[str, Any]]:
    batch = st.spawn_batches.get(idx) or [(call_id, {})]
    is_receipt, child_ids = parse_launch_receipts(output)
    is_swarm = any(entry.get("agent_type") == "swarm" for _, entry in batch)
    if is_receipt or (is_swarm and not is_error):
        out: list[dict[str, Any]] = []
        for pos, (agent_id, entry) in enumerate(batch):
            cid = child_ids[pos] if pos < len(child_ids) else ""
            if cid:
                st.agents[cid] = agent_id
            if is_receipt or cid:
                out.append(
                    make_subagent_started(
                        st.turn_id,
                        agent_id,
                        params if len(batch) == 1 else None,
                        background=True,
                        thread_id=cid,
                        description=str(entry.get("description") or ""),
                        agent_type=str(entry.get("agent_type") or ""),
                        prompt=str(entry.get("prompt") or ""),
                        model=str(entry.get("model") or ""),
                        group=str(entry.get("group") or ""),
                    )
                )
        return out
    return [
        make_subagent_finished(
            st.turn_id, agent_id, is_error=is_error, summary=output, duration_ms=duration_ms
        )
        for agent_id, _ in batch
    ]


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
    out.extend(_agy_spawn_finish(params, idx, call_id, output, is_error, duration_ms, st))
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
            out.extend(_agy_spawn_start(name, params, idx, call_id, st))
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


def _agy_thinking_events(
    su: dict[str, Any], idx: int, state: str, st: _AgyState, *, fallback_text_delta: bool
) -> list[dict[str, Any]]:
    """Translate reasoning deltas on an agy step update without touching answer text."""
    out: list[dict[str, Any]] = []
    raw_delta = su.get("thinking_delta") or su.get("thought_delta")
    if not raw_delta and fallback_text_delta:
        raw_delta = su.get("text_delta")
    thought_delta = str(raw_delta or "")
    if thought_delta and state == "DONE" and st.thinking_acc.get(idx, "").endswith(thought_delta):
        thought_delta = ""
    if thought_delta:
        st.thinking_acc[idx] = st.thinking_acc.get(idx, "") + thought_delta
        out.append(
            make_event(
                "reasoning_delta",
                {
                    "turn_id": st.turn_id,
                    "message_id": f"agy-think-{idx}",
                    "text": thought_delta,
                },
            )
        )
        usage_ev = _agy_tracker(st).note_stream_text(thought_delta)
        if usage_ev is not None:
            out.append(usage_ev)
    if state in {"DONE", "ERROR"} and st.thinking_acc.get(idx, "").strip():
        dur = su.get("duration_seconds") if fallback_text_delta else None
        duration_ms = int(float(dur) * 1000) if isinstance(dur, int | float) else None
        out.append(
            make_event(
                "reasoning",
                {
                    "turn_id": st.turn_id,
                    "message_id": f"agy-think-{idx}",
                    "text": st.thinking_acc[idx],
                    "duration_ms": duration_ms,
                },
            )
        )
    return out


def _agy_response_events(
    su: dict[str, Any], idx: int, state: str, st: _AgyState
) -> list[dict[str, Any]]:
    out = _agy_thinking_events(su, idx, state, st, fallback_text_delta=False)
    delta = str(su.get("text_delta") or "")
    if delta and state == "DONE" and st.text_acc.get(idx, "").endswith(delta):
        # The DONE step repeats the last delta — do not double it.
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
        usage_ev = _agy_tracker(st).note_stream_text(delta)
        if usage_ev is not None:
            out.append(usage_ev)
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


def _agy_result_usage_events(res: dict[str, Any], st: _AgyState) -> list[dict[str, Any]]:
    usage = res.get("usage")
    if not isinstance(usage, dict):
        return []
    out: list[dict[str, Any]] = []
    norm = normalize_usage(usage, input_includes_cache=False)
    for k in (
        "input_tokens",
        "output_tokens",
        "thinking_tokens",
        "cache_read_tokens",
        "total_tokens",
    ):
        val = usage.get(k)
        if isinstance(val, int | float) and not isinstance(val, bool):
            st.usage[k] = int(val)
    if "cache_read_input_tokens" in norm:
        st.usage["cache_read_input_tokens"] = norm["cache_read_input_tokens"]
    tracker = _agy_tracker(st)
    # ``result.usage`` is turn-cumulative across every tool call; never treat
    # it as single-step context occupancy. Only explicit context_used (if any)
    # or an already-captured single-step reading applies.
    raw_ctx = usage.get("context_used") or res.get("context_used")
    ctx_used = (
        int(raw_ctx)
        if isinstance(raw_ctx, int | float) and not isinstance(raw_ctx, bool) and raw_ctx > 0
        else None
    )
    raw_win = usage.get("context_window") or res.get("context_window")
    ctx_win = int(raw_win) if isinstance(raw_win, int | float) and raw_win > 0 else None
    delta_ev = tracker.note_cumulative_usage(
        norm,
        model=str(res.get("model") or st.model),
        context_used=ctx_used,
        context_window=ctx_win,
    )
    if delta_ev is not None:
        out.append(delta_ev)
    if not tracker.prefer_watcher_context:
        ctx_ev = tracker.finish_context_event()
        if ctx_ev is not None:
            out.append(ctx_ev)
    return out


def _agy_result_events(obj: dict[str, Any], st: _AgyState) -> list[dict[str, Any]]:
    raw_res = obj.get("result")
    res: dict[str, Any] = raw_res if isinstance(raw_res, dict) else obj
    cid = res.get("conversation_id")
    if cid:
        st.vendor_session = str(cid)
    status = str(res.get("status") or "SUCCESS").upper()
    st.result_text = str(res.get("response") or "")
    out = _agy_result_usage_events(res, st)
    if status == "SUCCESS":
        st.status = "done"
    elif status in {"CANCELED", "INTERRUPTED"}:
        st.status = "error"
        st.error = str(res.get("error") or f"agy stopped the turn ({status.lower()})")
    else:
        st.status = "error"
        st.error = str(res.get("error") or f"agy reported {status}")
    return out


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
        if isinstance(obj.get("model"), str) and obj["model"]:
            st.model = obj["model"]
        return out

    if kind == "step_update":
        su = obj.get("step_update") or {}
        if not isinstance(su, dict):
            return out
        cid = su.get("conversation_id")
        if cid and not st.vendor_session:
            st.vendor_session = str(cid)
        try:
            idx = int(su.get("step_index") or 0)
        except (TypeError, ValueError):
            idx = 0
        state = str(su.get("state") or "")
        stype = str(su.get("step_type") or "")

        if stype in {"thought", "thinking", "reasoning"}:
            out.extend(_agy_thinking_events(su, idx, state, st, fallback_text_delta=True))
        elif stype == "agent_response":
            out.extend(_agy_response_events(su, idx, state, st))
        elif stype in {"tool", "subagent", "invoke_subagent"}:
            out.extend(_agy_tool_events(su, idx, state, st))
        out.extend(_agy_step_usage_events(su, idx, st))
        return out

    if kind == "result":
        return _agy_result_events(obj, st)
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
