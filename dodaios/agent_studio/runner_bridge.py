"""Multi-runner capability parity across Brain/API, all 11 coding CLIs, and ACP runtimes.

Exposes a clean dependency-injectable :class:`RunnerAdapter` protocol so unit
tests run deterministically with fakes and zero live model calls, while
production turns execute across Dodaios's native ``BrainManager``, all 11 CLI
planners in ``dodaios.agent_chat.runner_cli.plans``, and external ACP runtimes
via the surface-agnostic ``RuntimeOwnerPort`` registry.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from dodaios.agent_studio.environments import SessionWorkspace
from dodaios.agent_studio.models import (
    AgentDetail,
    AgentEvent,
    AgentSession,
    ApprovalDecision,
    CostMetering,
    EventKind,
    InvalidStateError,
    RunnerCapabilities,
    RunnerDescriptor,
    RunnerKind,
)
from dodaios.agent_studio.store import AgentStudioStore

log = logging.getLogger(__name__)

_CLI_TOOL_APPROVAL_SKIP = frozenset({"dsh-cli", "custom-cli"})


@dataclass(frozen=True, slots=True)
class TurnRequest:
    """Immutable execution context passed to a runner adapter for one turn."""

    agent: AgentDetail
    session: AgentSession
    turn_id: str
    user_text: str
    history: tuple[AgentEvent, ...]
    workspace: SessionWorkspace
    cancel_event: asyncio.Event
    attachments: tuple[dict[str, Any], ...] = ()
    vendor_session: str | None = None
    drain_steers: Callable[[], list[str]] | None = None
    request_tool_approval: (
        Callable[[str, str, dict[str, Any], str], Awaitable[ApprovalDecision]] | None
    ) = None


@dataclass(frozen=True, slots=True)
class RunnerStreamEvent:
    """Normalized streaming frame emitted by any runner backend."""

    kind: EventKind
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TurnResult:
    """Final usage and assistant reply returned at the end of a runner turn."""

    text: str
    tokens: int = 0
    cost_usd: float = 0.0
    step_count: int = 1
    vendor_session: str | None = None


class RunnerAdapter(Protocol):
    """Dependency-injectable execution adapter for one runner or runner kind."""

    async def run_turn(
        self,
        request: TurnRequest,
        emit: Callable[[RunnerStreamEvent], Awaitable[None]],
    ) -> TurnResult: ...


@dataclass(frozen=True, slots=True)
class _StudioOwnerAgent:
    """Minimal agent projection consumed by ``runner_acp._runtime_turn``."""

    agent_id: str
    name: str
    grants: tuple[str, ...] = ()
    denies: tuple[str, ...] = ()
    grant_mode: str = "open"


class StudioRuntimeOwnerPort:
    """Surface-agnostic ``RuntimeOwnerPort`` exposing ``agent_studio`` agents to ACP."""

    def __init__(self, store: AgentStudioStore) -> None:
        self._store = store

    async def get_agent(self, agent_id: str) -> _StudioOwnerAgent | None:
        try:
            agent = await self._store.run(self._store.get_agent, agent_id)
        except Exception as exc:  # noqa: BLE001  # broad-except: missing/archived owner returns None
            log.debug("runner_bridge: owner lookup failed for %s: %s", agent_id, exc)
            return None
        denies = tuple(
            tool for tool, stance in agent.tool_overrides.items() if stance in ("deny", "block")
        )
        return _StudioOwnerAgent(agent_id=agent.id, name=agent.name, denies=denies)

    def get_config(self) -> Any:
        from dodaios.core.config import load_config

        return load_config()

    async def is_remote_session(self, session: Any) -> bool:
        return bool(getattr(session, "computer_id", ""))


def parse_runner_id(runner_id: str) -> tuple[RunnerKind, str]:
    """Split ``<kind>:<target>`` into a validated ``(kind, target)`` pair."""
    raw = (runner_id or "brain:default").strip()
    if ":" not in raw:
        return "brain", raw or "default"
    prefix, target = raw.split(":", 1)
    if prefix in ("brain", "api", "cli", "acp"):
        return prefix, target or "default"  # type: ignore[return-value]
    return "brain", target or "default"


def _default_brain_getter() -> Any | None:
    from dodaios.core import runtime_refs

    return runtime_refs.get_brain_manager()


def _provider_has_credential(provider_id: str, *, keyless: bool) -> bool:
    if keyless:
        return True
    try:
        from dodaios.core.config import get_jarvis_agent_secret, get_provider_secret

        return bool(get_jarvis_agent_secret(provider_id) or get_provider_secret(provider_id))
    except Exception as exc:  # noqa: BLE001  # broad-except: unreadable keyring reports unavailable
        log.debug("runner_bridge: secret probe failed for %s: %s", provider_id, exc)
        return False


def _probe_cli_descriptors() -> list[RunnerDescriptor]:
    from dodaios.agent_chat.catalog import PLAIN_TEXT_RUNNERS, PROVIDER_ROWS
    from dodaios.agent_chat.runner_cli import cli_installed
    from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS

    row_by_runner: dict[str, Any] = {
        str(row.runner): row for row in PROVIDER_ROWS if row.runner != "api"
    }
    descriptors: list[RunnerDescriptor] = []
    for runner_name in sorted(CLI_RUNNERS):
        row = row_by_runner.get(runner_name)
        label = row.label if row is not None else runner_name.replace("-", " ").title()
        installed = runner_name == "custom-cli" or cli_installed(runner_name)
        plain_text = runner_name in PLAIN_TEXT_RUNNERS
        descriptors.append(
            RunnerDescriptor(
                id=f"cli:{runner_name}",
                kind="cli",
                label=label,
                available=installed,
                capabilities=RunnerCapabilities(
                    streaming=not plain_text,
                    mid_run_steer=False,
                    tool_approval=runner_name not in _CLI_TOOL_APPROVAL_SKIP,
                    subthreads=bool(row.native_resume) if row is not None else False,
                    cost_metering="plan_included",
                ),
                unavailable_reason=None if installed else f"Binary for {label} not found on PATH",
            )
        )
    return descriptors


def _probe_acp_descriptors() -> list[RunnerDescriptor]:
    from dodaios.agent_runtimes import RUNNER_RUNTIMES, driver

    descriptors: list[RunnerDescriptor] = []
    for runner_name, runtime_name in sorted(RUNNER_RUNTIMES.items()):
        available = False
        reason: str | None = None
        label = f"{runtime_name.title()} Runtime"
        try:
            rt = driver(runtime_name)
            label = str(getattr(rt, "label", label) or label)
            status = rt.detect(fast=True)
            available = bool(getattr(status, "ready", False))
            if not available:
                reason = str(getattr(status, "problem", "") or f"{label} is not installed yet")
        except Exception as exc:  # noqa: BLE001  # broad-except: failing runtime probe stays honest
            log.debug("runner_bridge: ACP detect failed for %s: %s", runtime_name, exc)
            reason = f"{label} probe unavailable"
        descriptors.append(
            RunnerDescriptor(
                id=f"acp:{runner_name}",
                kind="acp",
                label=label,
                available=available,
                capabilities=RunnerCapabilities(
                    streaming=True,
                    mid_run_steer=True,
                    tool_approval=True,
                    subthreads=True,
                    cost_metering="metered",
                ),
                unavailable_reason=reason,
            )
        )
    return descriptors


def _probe_api_descriptors() -> list[RunnerDescriptor]:
    from dodaios.agent_chat.catalog import PROVIDER_ROWS

    descriptors: list[RunnerDescriptor] = []
    for row in PROVIDER_ROWS:
        if row.runner != "api":
            continue
        has_cred = _provider_has_credential(row.id, keyless=row.keyless)
        metering: CostMetering = "none" if row.keyless else "metered"
        descriptors.append(
            RunnerDescriptor(
                id=f"api:{row.id}",
                kind="api",
                label=row.label,
                available=has_cred,
                capabilities=RunnerCapabilities(
                    streaming=True,
                    mid_run_steer=True,
                    tool_approval=True,
                    subthreads=False,
                    cost_metering=metering,
                ),
                unavailable_reason=None
                if has_cred
                else f"Add a credential for {row.label} in Settings",
            )
        )
    return descriptors


def _build_brain_history(events: tuple[AgentEvent, ...]) -> list[Any]:
    from dodaios.core.protocols import BrainMessage

    messages: list[Any] = []
    for event in events[-80:]:
        if event.kind == "user_message":
            text = str(event.payload.get("text") or "").strip()
            if text:
                messages.append(BrainMessage(role="user", content=text))
        elif event.kind == "assistant_message":
            text = str(event.payload.get("text") or "").strip()
            if text:
                messages.append(BrainMessage(role="assistant", content=text))
    return messages


def _permission_mode_for_policy(policy: str) -> str:
    if policy == "always_ask":
        return "always_ask"
    if policy == "bypass_safe":
        return "bypass"
    return "ask"


class RunnerBridge:
    """Unified multi-runner catalog and streaming turn dispatcher."""

    def __init__(
        self,
        *,
        store: AgentStudioStore | None = None,
        brain_getter: Callable[[], Any] | None = None,
        adapters: Mapping[str, RunnerAdapter] | None = None,
        default_adapter: RunnerAdapter | None = None,
    ) -> None:
        self._store = store
        self._brain_getter = brain_getter or _default_brain_getter
        self._adapters: dict[str, RunnerAdapter] = dict(adapters or {})
        self._default_adapter = default_adapter
        self._owner_registered = False
        if store is not None:
            self._register_owner_port(store)

    def _register_owner_port(self, store: AgentStudioStore) -> None:
        from dodaios.agent_chat.runner_acp import register_runtime_owner

        register_runtime_owner("agents", StudioRuntimeOwnerPort(store))
        self._owner_registered = True

    def close(self) -> None:
        if self._owner_registered:
            from dodaios.agent_chat.runner_acp import unregister_runtime_owner

            unregister_runtime_owner("agents")
            self._owner_registered = False

    def register_adapter(self, key: str, adapter: RunnerAdapter) -> None:
        """Register a custom or fake adapter for a runner ID or kind."""
        self._adapters[key] = adapter

    async def list_runners(self) -> list[RunnerDescriptor]:
        """Return honest capability descriptors for Brain, APIs, all 11 CLIs, and ACP runtimes."""
        brain = self._brain_getter()
        brain_ready = (
            brain is not None
            or "brain:default" in self._adapters
            or self._default_adapter is not None
        )
        runners: list[RunnerDescriptor] = [
            RunnerDescriptor(
                id="brain:default",
                kind="brain",
                label="Default Brain",
                available=brain_ready,
                capabilities=RunnerCapabilities(
                    streaming=True,
                    mid_run_steer=True,
                    tool_approval=True,
                    subthreads=True,
                    cost_metering="metered",
                ),
                unavailable_reason=None if brain_ready else "Default brain is not initialized yet",
            )
        ]
        api_rows, cli_rows, acp_rows = await asyncio.gather(
            asyncio.to_thread(_probe_api_descriptors),
            asyncio.to_thread(_probe_cli_descriptors),
            asyncio.to_thread(_probe_acp_descriptors),
        )
        runners.extend(api_rows)
        runners.extend(cli_rows)
        runners.extend(acp_rows)
        return runners

    async def run_turn(
        self,
        request: TurnRequest,
        emit: Callable[[RunnerStreamEvent], Awaitable[None]],
    ) -> TurnResult:
        """Dispatch one agent turn to the configured runner and stream normalized events."""
        kind, target = parse_runner_id(request.agent.runner_id)
        adapter = (
            self._adapters.get(request.agent.runner_id)
            or self._adapters.get(kind)
            or self._default_adapter
        )
        if adapter is not None:
            return await adapter.run_turn(request, emit)
        if kind in ("brain", "api"):
            return await self._run_brain_or_api_turn(request, emit, kind=kind, provider=target)
        if kind == "cli":
            return await self._run_cli_or_acp_turn(request, emit, runner_name=target, is_acp=False)
        if kind == "acp":
            return await self._run_cli_or_acp_turn(request, emit, runner_name=target, is_acp=True)
        raise InvalidStateError(f"Unsupported runner {request.agent.runner_id!r}")

    async def _run_brain_or_api_turn(
        self,
        request: TurnRequest,
        emit: Callable[[RunnerStreamEvent], Awaitable[None]],
        *,
        kind: RunnerKind,
        provider: str,
    ) -> TurnResult:
        brain = self._brain_getter()
        if brain is None or not callable(getattr(brain, "generate", None)):
            raise RuntimeError("Brain manager is not initialized yet.")

        from dodaios.brain.turn_override import TurnOverride, TurnReceipt
        from dodaios.costs.ledger import usage_context

        receipt = TurnReceipt()
        override = TurnOverride(
            provider=provider if kind == "api" else "",
            model=(request.agent.model_override or "").strip(),
            system_extra=request.agent.instructions,
            receipt=receipt,
        )
        loop = asyncio.get_running_loop()
        pending: list[asyncio.Future[Any]] = []

        def on_chunk(chunk: str) -> None:
            if not chunk or request.cancel_event.is_set():
                return

            async def _send_chunk() -> None:
                await emit(
                    RunnerStreamEvent(
                        kind="assistant_delta",
                        payload={"turn_id": request.turn_id, "delta": chunk},
                    )
                )

            pending.append(
                asyncio.wrap_future(asyncio.run_coroutine_threadsafe(_send_chunk(), loop))
            )

        history = _build_brain_history(request.history)
        with usage_context("agent_studio", f"agent:{request.agent.id}"):
            reply = await brain.generate(
                request.user_text,
                use_history=False,
                history_override=history,
                conversation_id=request.session.id,
                source_layer="agent_studio",
                allow_voice_confirm=False,
                emit_tool_ack=False,
                publish_response=False,
                text_consumer=on_chunk,
                turn_override=override,
            )
        for fut in pending:
            try:
                await fut
            except Exception as exc:  # noqa: BLE001  # broad-except: lost delta never drops reply
                log.debug("runner_bridge: stream chunk await failed: %s", exc)
        if receipt.provider_down:
            raise RuntimeError(f"Provider error: {receipt.provider_down_cause or 'unavailable'}")
        tokens = int(receipt.tokens_in) + int(receipt.tokens_out)
        return TurnResult(
            text=str(reply or ""),
            tokens=tokens,
            cost_usd=round(float(receipt.cost_usd), 6),
            step_count=1,
        )

    async def _run_cli_or_acp_turn(
        self,
        request: TurnRequest,
        emit: Callable[[RunnerStreamEvent], Awaitable[None]],
        *,
        runner_name: str,
        is_acp: bool,
    ) -> TurnResult:
        from dodaios.agent_chat.catalog import PROVIDER_ROWS
        from dodaios.agent_chat.runner_api import TurnHandle
        from dodaios.agent_chat.runner_cli.turn import run_cli_turn
        from dodaios.agent_chat.store import AgentChatSession
        from dodaios.agent_runtimes import RUNNER_RUNTIMES

        row = next((r for r in PROVIDER_ROWS if r.runner == runner_name), None)
        provider_id = row.id if row is not None else runner_name
        runtime_name = RUNNER_RUNTIMES.get(runner_name, "") if is_acp else ""
        chat_session_id = (
            f"agents:{request.agent.id}:{request.session.id}" if is_acp else request.session.id
        )
        now_ms = int(time.time() * 1000)
        chat_session = AgentChatSession(
            session_id=chat_session_id,
            title=request.session.title,
            provider=provider_id,
            model=(request.agent.model_override or "").strip(),
            effort="",
            cwd=str(request.workspace.workspace_dir),
            permission_mode=_permission_mode_for_policy(request.agent.tool_policy),
            vendor_session=request.vendor_session,
            created_ms=now_ms,
            updated_ms=now_ms,
            message_count=0,
            preview="",
            surface="agent",
            runtime=runtime_name,
        )
        chunks: list[str] = []
        usage_totals = {"tokens": 0, "cost_usd": 0.0, "steps": 0}
        turn_error: list[str] = []

        async def handle_emit(raw_event: dict[str, Any]) -> None:
            await self._forward_cli_event(
                raw_event, request.turn_id, emit, chunks, usage_totals, turn_error
            )

        async def handle_approval(
            call_id: str, name: str, args: dict[str, Any], summary: str
        ) -> str:
            if request.request_tool_approval is None:
                return "deny"
            decision = await request.request_tool_approval(call_id, name, args, summary)
            return (
                "always"
                if decision == "always_allow"
                else ("allow" if decision == "allow_once" else "deny")
            )

        handle = TurnHandle(
            session=chat_session,
            turn_id=request.turn_id,
            emit=handle_emit,
            request_approval=handle_approval,
            cancel=request.cancel_event,
            stance=_permission_mode_for_policy(request.agent.tool_policy),
        )
        vendor_session = await run_cli_turn(handle, request.user_text, runner_name, identity=False)
        if turn_error:
            raise RuntimeError(turn_error[-1])
        return TurnResult(
            text="".join(chunks).strip(),
            tokens=int(usage_totals["tokens"]),
            cost_usd=round(float(usage_totals["cost_usd"]), 6),
            step_count=max(1, int(usage_totals["steps"])),
            vendor_session=vendor_session,
        )

    @staticmethod
    async def _forward_cli_event(
        raw_event: dict[str, Any],
        turn_id: str,
        emit: Callable[[RunnerStreamEvent], Awaitable[None]],
        chunks: list[str],
        usage_totals: dict[str, float],
        turn_error: list[str],
    ) -> None:
        kind = str(raw_event.get("kind") or "")
        raw_payload = raw_event.get("payload")
        payload = raw_payload if isinstance(raw_payload, dict) else {}
        if kind == "text_delta":
            await _forward_text_delta(payload, turn_id, emit, chunks)
        elif kind == "reasoning_delta":
            await _forward_reasoning_delta(payload, turn_id, emit)
        elif kind in ("tool_start", "tool_call"):
            await _forward_tool_call(payload, turn_id, emit, usage_totals)
        elif kind == "tool_result":
            await _forward_tool_result(payload, turn_id, emit)
        elif kind == "assistant_text" and not chunks:
            text = str(payload.get("text") or "")
            if text:
                chunks.append(text)
        elif kind == "turn_finished":
            _record_turn_finished(payload, usage_totals, turn_error)


async def _forward_text_delta(
    payload: dict[str, Any],
    turn_id: str,
    emit: Callable[[RunnerStreamEvent], Awaitable[None]],
    chunks: list[str],
) -> None:
    delta = str(payload.get("text") or payload.get("delta") or "")
    if delta:
        chunks.append(delta)
        await emit(RunnerStreamEvent("assistant_delta", {"turn_id": turn_id, "delta": delta}))


async def _forward_reasoning_delta(
    payload: dict[str, Any],
    turn_id: str,
    emit: Callable[[RunnerStreamEvent], Awaitable[None]],
) -> None:
    delta = str(payload.get("text") or payload.get("delta") or "")
    if delta:
        await emit(RunnerStreamEvent("thinking_delta", {"turn_id": turn_id, "delta": delta}))


async def _forward_tool_call(
    payload: dict[str, Any],
    turn_id: str,
    emit: Callable[[RunnerStreamEvent], Awaitable[None]],
    usage_totals: dict[str, float],
) -> None:
    usage_totals["steps"] += 1
    step = int(usage_totals["steps"])
    await emit(
        RunnerStreamEvent(
            "tool_call",
            {
                "turn_id": turn_id,
                "call_id": str(payload.get("call_id") or f"call_{step}"),
                "tool_name": str(payload.get("tool_name") or payload.get("name") or "tool"),
                "arguments": payload.get("arguments") or payload.get("args") or {},
                "step": step,
            },
        )
    )


async def _forward_tool_result(
    payload: dict[str, Any],
    turn_id: str,
    emit: Callable[[RunnerStreamEvent], Awaitable[None]],
) -> None:
    await emit(
        RunnerStreamEvent(
            "tool_result",
            {
                "turn_id": turn_id,
                "call_id": str(payload.get("call_id") or ""),
                "tool_name": str(payload.get("tool_name") or payload.get("name") or "tool"),
                "ok": bool(payload.get("ok", True)),
                "output": str(payload.get("output") or ""),
                "duration_ms": int(payload.get("duration_ms") or 0),
                "diff": payload.get("diff"),
            },
        )
    )


def _record_turn_finished(
    payload: dict[str, Any],
    usage_totals: dict[str, float],
    turn_error: list[str],
) -> None:
    raw_usage = payload.get("usage")
    usage = raw_usage if isinstance(raw_usage, dict) else {}
    tokens = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
    usage_totals["tokens"] += tokens
    usage_totals["cost_usd"] += float(usage.get("cost_usd") or 0.0)
    if payload.get("status") == "error" and payload.get("error"):
        turn_error.append(str(payload["error"]))


__all__ = [
    "RunnerAdapter",
    "RunnerBridge",
    "RunnerStreamEvent",
    "StudioRuntimeOwnerPort",
    "TurnRequest",
    "TurnResult",
    "parse_runner_id",
]
