"""Plan a society turn on an external agent runtime (Hermes, OpenClaw).

The CLI runner (``runner_cli``) owns the process for every CLI seat — spawn,
containment, cancellation, rollover, resume-lost retries, approvals — and
these runtimes are just one more seat to it. This module answers the part
that differs: which agent the chat belongs to, which model route and Jarvis
tools that agent gets, and which process to start (from the runtime's
driver in ``dodaios.agent_runtimes``). The turn itself is driven over ACP by
``dodaios.agent_runtimes.acp.AcpTurn``, handed to the runner on the plan.
"""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Protocol

from dodaios.agent_runtimes import RUNNER_RUNTIMES, driver, gateway
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.agent_runtimes.base import RuntimeTurn, RuntimeUnavailable, not_ready_kind
from dodaios.agent_runtimes.model_map import RouteUnavailable, prepare_route

log = logging.getLogger(__name__)

#: Native tools must honor the same capability selection as the MCP surface.
_NATIVE_GROUPS: dict[str, str] = {"core:shell": "shell", "core:browser": "web"}


def supports_runner(runner: str) -> bool:
    return runner in RUNNER_RUNTIMES


class RuntimeOwnerPort(Protocol):
    """Surface-agnostic owner resolver for external ACP runtime sessions."""

    async def get_agent(self, agent_id: str) -> Any: ...

    def get_config(self) -> Any: ...

    async def is_remote_session(self, session: Any) -> bool: ...


_OWNER_PORTS: dict[str, RuntimeOwnerPort] = {}


def register_runtime_owner(prefix: str, port: RuntimeOwnerPort) -> None:
    """Register a surface owner resolver for session IDs starting with ``prefix:``."""
    clean = prefix.strip().rstrip(":")
    if not clean:
        raise ValueError("runtime owner prefix must be non-empty")
    _OWNER_PORTS[clean] = port


def unregister_runtime_owner(prefix: str) -> None:
    """Remove a previously registered runtime owner resolver (no-op if absent)."""
    _OWNER_PORTS.pop(prefix.strip().rstrip(":"), None)


def registered_runtime_owners() -> tuple[str, ...]:
    """Return all registered runtime owner prefixes."""
    return tuple(_OWNER_PORTS)


def _resolve_owner(session_id: str) -> tuple[RuntimeOwnerPort | None, str]:
    parts = session_id.split(":", 2)
    if len(parts) < 2:
        return None, ""
    prefix, agent_id = parts[0], parts[1]
    port = _OWNER_PORTS.get(prefix)
    if port is not None:
        return port, agent_id
    if prefix == "society":
        return None, agent_id
    return None, ""


def _agent_id(session_id: str) -> str:
    _, agent_id = _resolve_owner(session_id)
    return agent_id


async def _agent(agent_id: str) -> Any:
    from dodaios.society.runtime import current_runtime

    runtime = current_runtime()
    if runtime is None or not agent_id:
        return None
    return await runtime.roster.get(agent_id)


def _config() -> Any:
    from dodaios.society.runtime import current_runtime

    runtime = current_runtime()
    cfg = runtime.config() if runtime is not None else None
    if cfg is not None:
        return cfg
    from dodaios.core.config import load_config

    return load_config()


#: ``supported_parameters`` a catalog lists for a model that reasons.
_REASONING_PARAMETERS: frozenset[str] = frozenset(
    {"reasoning", "include_reasoning", "reasoning_effort"}
)


def model_capabilities(provider: str, model: str) -> tuple[bool | None, bool | None]:
    """``(reasons, reads_images)`` as the model catalog DECLARES them.

    ``None`` = the catalog says nothing (no cached entry, or a provider whose
    feed carries no such field): the runtime keeps its own default. Never a
    provider- or model-name rule (AP-21). Blocking (catalog cache file).
    """
    from dodaios.brain.model_catalog import ModelCatalog

    try:
        info = ModelCatalog().cached_model(provider, model)
    except Exception as exc:  # noqa: BLE001 — an unreadable cache means "unknown"
        log.debug("agent runtimes: catalog entry of %s/%s unreadable: %s", provider, model, exc)
        return None, None
    if info is None:
        return None, None
    params = info.supported_parameters
    inputs = info.input_modalities
    reasons = bool(_REASONING_PARAMETERS & set(params)) if params is not None else None
    vision = ("image" in inputs) if inputs is not None else None
    return reasons, vision


def runtime_effort(provider: str, picked: str, model_efforts: tuple[str, ...] | None) -> str:
    """The level a runtime turn runs on: the provider's fold, then the model's own.

    ``model_efforts`` is the model's ladder from its catalog (``None`` = not
    listed: the provider ladder alone applies). A level the model lists passes
    as is; any other folds to the highest one it lists below, else its
    lightest. ``""`` stays the model's own default.
    """
    from dodaios.agent_chat.effort import normalize_effort, snap_to_ladder

    level = (picked or "").strip().lower()
    if model_efforts is not None and level in model_efforts:
        return level
    effort = normalize_effort(provider, level)
    if model_efforts is None or not effort:
        return effort
    return snap_to_ladder(effort, model_efforts)


def _denied_native(agent: Any, plan_mode: bool) -> frozenset[str]:
    grants = set(agent.grants or [])
    denies = set(agent.denies or [])
    denied = {
        group
        for cap, group in _NATIVE_GROUPS.items()
        if cap in denies or (str(agent.grant_mode) == "allowlist" and cap not in grants)
    }
    if plan_mode:
        denied.add("shell")
    return frozenset(denied)


async def _ready(handle: Any, runtime_name: str, runtime: Any) -> None:
    """Install or update the runtime first when it cannot run this turn.

    Nobody sets Hermes or OpenClaw up by hand: the first turn on a fresh
    machine (or after a failed update) waits for the official installer and
    says so in the chat. A runtime that still is not ready ends the turn
    with the reason.
    """
    from dodaios.agent_chat.events import make_event
    from dodaios.agent_chat.runner_cli import CliUnavailable
    from dodaios.agent_runtimes import manager

    current = manager.job(runtime_name)
    setting_up = current is not None and current.state == "running"
    status = await asyncio.to_thread(runtime.detect, fast=True)
    if not setting_up and manager.needed(runtime, status) is None:
        return
    await handle.emit(
        make_event(
            "notice",
            {
                "kind": "runtime_setup",
                "runtime": runtime_name,
                "turn_id": handle.turn_id,
                "text": f"Setting up {runtime.label} for this agent. The first time takes "
                "a few minutes; the message is sent as soon as it is ready.",
            },
        )
    )
    status = await manager.wait_ready(runtime_name)
    if not status.ready:
        reason = manager.failure_reason(runtime_name) or status.problem
        raise CliUnavailable(f"{runtime.label} could not be set up. {reason}".strip())


async def _runtime_turn(
    session: Any,
    agent: Any,
    *,
    cwd: Path,
    resume: str | None,
    tools: bool,
    warm: bool,
    cfg: Any | None = None,
) -> RuntimeTurn:
    """The runtime's view of one turn; raises ``RouteUnavailable``."""
    from dodaios.agent_chat import dodaios_harness

    resolved_cfg = cfg if cfg is not None else _config()
    route = await prepare_route(
        resolved_cfg, session.provider, session.model,
        agent_id=agent.agent_id,
        account_id=getattr(session, "account_id", "") or "",
        session_id=session.session_id,
    )
    plan_mode = session.permission_mode in ("plan", "read-only")
    reasoning, vision = await asyncio.to_thread(model_capabilities, route.provider, route.model)
    if route.efforts is not None:
        # The provider's own per-model effort list is the stronger statement:
        # a model listing a level above "none" reasons; one listing none (or
        # only "none") does not.
        reasoning = any(level and level != "none" for level in route.efforts)
    return RuntimeTurn(
        agent_id=agent.agent_id,
        agent_name=agent.name,
        session_id=session.session_id,
        workspace=cwd,
        route=route,
        resume=resume,
        auto_approve=session.permission_mode == "bypass",
        mcp_url=dodaios_harness.endpoint() if tools else None,
        control_key=dodaios_harness.control_key() if tools else None,
        denied_native=_denied_native(agent, plan_mode),
        effort=runtime_effort(
            session.provider, getattr(session, "effort", "") or "", route.efforts
        ),
        reasoning=reasoning,
        efforts=route.efforts,
        vision=vision,
        warm=warm,
    )


async def warm_session(session: Any, store: Any | None = None) -> bool:
    """Get an agent's runtime ready before its next message (chat opened, typing).

    Starts the agent's process (OpenClaw: its Gateway too) and opens the
    conversation, so the message that follows only costs the model call.
    No paid model call is made. ``False`` = nothing to warm (not a runtime
    agent, not set up, a turn running, another computer). ``store`` re-reads
    the chat's conversation id once the agent's slot is held.
    """
    from dodaios.agent_chat.runner_cli import _resolved_cwd

    runtime_name = str(getattr(session, "runtime", "") or "")
    session_id = str(getattr(session, "session_id", "") or "")
    owner_port, agent_id = _resolve_owner(session_id)
    if runtime_name not in RUNNER_RUNTIMES.values() or not agent_id:
        return False
    if owner_port is not None:
        if await owner_port.is_remote_session(session):
            return False  # its process runs on the other computer, per turn
        agent = await owner_port.get_agent(agent_id)
        owner_cfg = owner_port.get_config()
    else:
        from dodaios.society.remote import placement_for_session

        if await placement_for_session(session) is not None:
            return False  # its process runs on the other computer, per turn
        agent = await _agent(agent_id)
        owner_cfg = None
    if agent is None:
        return False
    runtime = driver(runtime_name)
    warm = getattr(runtime, "warm", None)
    if warm is None:
        return False
    try:
        turn = await _runtime_turn(
            session, agent,
            cwd=_resolved_cwd(session.cwd or Path.home()),
            resume=session.vendor_session or None,
            tools=True,
            warm=True,
            cfg=owner_cfg,
        )
        def latest_resume() -> str | None:
            fresh = store.get_session(session.session_id) if store is not None else None
            row = fresh if fresh is not None else session
            return str(getattr(row, "vendor_session", "") or "") or None

        return bool(await warm(turn, latest_resume))
    except (RouteUnavailable, RuntimeUnavailable) as exc:
        log.info("agent runtimes: %s not warmed: %s", runtime_name, exc)
        return False


async def plan_runtime_turn(
    handle: Any,
    runner: str,
    *,
    prompt: str,
    cwd: Path,
    resume: str | None,
    identity: Any | None,
) -> Any:
    """The ``CliPlan`` for one turn on ``runner``; raises ``CliUnavailable``."""
    from dodaios import __version__
    from dodaios.agent_chat.runner_cli import (
        _REMOTE_PLANNING,
        CliUnavailable,
    )

    session = handle.session
    runtime_name = RUNNER_RUNTIMES[runner]
    owner_port, agent_id = _resolve_owner(session.session_id)
    if owner_port is not None:
        agent = await owner_port.get_agent(agent_id)
        owner_cfg = owner_port.get_config()
    else:
        agent = await _agent(agent_id)
        owner_cfg = None
    if agent is None:
        raise CliUnavailable(f"{runtime_name.title()} requires a registered agent owner.")
    plan_mode = session.permission_mode in ("plan", "read-only")
    runtime = driver(runtime_name)
    # The route (catalog facts, maybe a network read) and the runtime's
    # readiness check are independent: neither waits for the other.
    turn_task = asyncio.ensure_future(
        _runtime_turn(
            session, agent,
            cwd=cwd,
            resume=resume,
            tools=not getattr(handle, "tools_disabled", False),
            # A turn placed on another computer starts its process there.
            warm=not _REMOTE_PLANNING.get(),
            cfg=owner_cfg,
        )
    )
    try:
        await _ready(handle, runtime_name, runtime)
    except BaseException:
        turn_task.cancel()
        raise
    try:
        turn = await turn_task
    except RouteUnavailable as exc:
        raise CliUnavailable(str(exc)) from exc
    route = turn.route
    try:
        launch = await runtime.launch(turn)
    except RuntimeUnavailable as exc:
        raise CliUnavailable(str(exc)) from exc

    def release_launch() -> None:
        lease = launch.proc
        if lease is not None and not lease.finished:
            # Planning ended before the turn ran: the process stays warm.
            lease.finish()
        if launch.release is not None:
            launch.release()

    try:
        if route.api_key:
            failure = gateway.watch_failure(route.api_key, effort=turn.effort)
        else:
            # The Claude CLI route: no model call passes through Dodaios'
            # gateway, so no gateway failure can end this turn.
            failure = Future()
    except BaseException:
        release_launch()
        raise

    def release() -> None:
        if route.api_key:
            gateway.unwatch_failure(route.api_key, failure)
        acp = plan.acp if plan is not None else None
        if launch.invalidate is not None and poisons_runtime(
            acp,
            cancelled=handle.cancel.is_set(),
            provider_failed=failure.done() and not failure.cancelled(),
        ):
            launch.invalidate()
        release_launch()

    plan: Any = None
    try:
        plan = _plan(
            handle, launch, turn, failure, release,
            prompt=prompt, plan_mode=plan_mode, identity=identity, resume=resume,
            client_version=__version__,
        )
        return plan
    except BaseException:
        # Never a warm process left leased (and the slot held) by a plan
        # that was not handed to the runner.
        release()
        raise


def poisons_runtime(acp: AcpTurn | None, *, cancelled: bool, provider_failed: bool) -> bool:
    """Whether a finished turn leaves its runtime process (OpenClaw: its
    Gateway) to be restarted before the next one.

    A prompt the runtime answered (also a run it ended itself, or a stop)
    proves the process and its Gateway work: a restart then only costs a
    minute and cuts off the runtime's own recovery of the conversation (live
    2026-10-28: OpenClaw ended a failed run as ``cancelled``; its restarted
    Gateway could not resume the run, ``delegated_authority_unavailable``).
    A failure the model gateway saw still restarts it: the runtime may keep
    the failed provider state. A runtime still finishing its start keeps its
    process too: a restart would only begin that start again.
    """
    if acp is None:
        return True
    if acp.prompt_answered:
        return provider_failed
    starting = not_ready_kind(acp.error) == "starting"
    return (
        cancelled
        or provider_failed
        or ((not acp.saw_result or acp.status != "done") and not starting)
    )


def _plan(
    handle: Any,
    launch: Any,
    turn: RuntimeTurn,
    failure: Any,
    release: Any,
    *,
    prompt: str,
    plan_mode: bool,
    identity: Any | None,
    resume: str | None,
    client_version: str,
) -> Any:
    from dodaios.agent_chat.draft_cards import DRAFT_PROTOCOL
    from dodaios.agent_chat.runner_cli import _PLAN_PREAMBLE, CliPlan, _with_identity
    from dodaios.agent_runtimes import native_gate

    guided = (
        prompt
        if DRAFT_PROTOCOL in prompt or prompt.lstrip().startswith("/")
        else f"{DRAFT_PROTOCOL}\n\n{prompt}"
    )
    text = _PLAN_PREAMBLE + guided if plan_mode else guided
    acp = AcpTurn(
        turn_id=handle.turn_id,
        cwd=str(launch.cwd),
        prompt_text=_with_identity(text, identity, resume),
        resume=launch.acp_resume,
        mcp_servers=launch.mcp_servers,
        auto_allow=turn.auto_approve,
        auto_deny=plan_mode,
        always_ask=handle.session.permission_mode == "always_ask",
        native_always=native_gate.always_for(handle.session.session_id),
        # The whole answers, for the text OpenClaw's stream cut short.
        reply_texts=lambda: gateway.turn_replies(failure),
        runner=(
            f"{handle.session.runtime}-cli"
            if getattr(handle.session, "runtime", "")
            else f"{turn.route.provider}-cli"
        ),
        context_model=turn.route.model,
        context_window=turn.route.context_window,
        usage_snapshot=lambda: gateway.turn_usage(failure),
        client_version=client_version,
        report_session=launch.vendor_session,
        session_meta=launch.session_meta,
        prompt_meta=launch.prompt_meta,
        failure_replies=tuple(getattr(launch, "failure_replies", ()) or ()),
    )
    if launch.proc is not None:
        # The agent's warm process: initialized, maybe with the session open.
        acp.initialized = launch.proc.initialized
        acp.open_session = launch.proc.open_session
        launch.proc.turn = acp
    return CliPlan(
        argv=launch.argv,
        env=launch.env,
        stdin_text=None,
        shape="acp",
        vendor_session=None,
        keep_stdin=True,
        acp=acp,
        after_turn=release,
        provider_failure=failure,
        failure_probe=getattr(launch, "failure_probe", None),
        proc=launch.proc,
    )
