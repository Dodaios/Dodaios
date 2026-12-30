"""The in-process agent loop — one turn on a provider's chat API.

The provider's own streaming chat API
(``dodaios.plugins.brain.*``) driven in a tool-use loop over
:mod:`dodaios.agent_chat.tools`. Per round the model streams text (forwarded
live as ``text_delta``), may request tool calls, each call is gated by the
session's permission mode, executed, and its result fed back; the loop ends
when a round produces no tool calls, the round budget is spent, or the
person stops it.

Provider-agnostic by construction (AP-21): the provider id selects the brain
class through a capability-style map, the reasoning effort goes through the
``BrainRequest.reasoning_effort`` hint every plugin already reads, and the
agent-tier credential is applied through ``override_provider_secrets`` so a
dedicated Agents-tab key wins over the shared brain key without touching the
process environment.

Conversation memory is the session's persisted event log: the turn
reconstructs the provider messages from it (user text, assistant text + tool
calls, tool results), so a reopened session continues with its whole
history and nothing is kept in process between turns.
"""

from __future__ import annotations

import asyncio
import json
import logging
import platform
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat import app_tools
from dodaios.agent_chat.effort import effort_note, normalize_effort
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.permissions import normalize_permission
from dodaios.agent_chat.store import AgentChatSession
from dodaios.agent_chat.tools import (
    EDIT_TOOLS,
    READ_ONLY_TOOLS,
    TOOL_SPECS,
    execute_tool,
    path_within,
    shell_label,
    summarize_call,
)
from dodaios.core.branding import DEFAULT_ASSISTANT_NAME
from dodaios.core.protocols import BrainDelta, BrainMessage, BrainRequest
from dodaios.core.response_style import CONVERSATIONAL_RESPONSE_STYLE
from dodaios.core.tool_call_ids import history_tool_call_ids, reserve_tool_call_id

log = logging.getLogger(__name__)

# Provider slug -> (module, class). Lazy-imported so a turn on one provider
# never imports another's SDK. Mirrors the agent worker's map; the chat has
# no reason to diverge from the set the Agents tab offers.
BRAIN_BY_PROVIDER: Final[dict[str, tuple[str, str]]] = {
    "openai": ("dodaios.plugins.brain.openai", "OpenAIBrain"),
    "openrouter": ("dodaios.plugins.brain.openrouter", "OpenRouterBrain"),
    "litellm": ("dodaios.plugins.brain.litellm", "LiteLLMBrain"),
    "grok": ("dodaios.plugins.brain.grok", "GrokBrain"),
    "nvidia": ("dodaios.plugins.brain.nvidia", "NvidiaBrain"),
    "deepseek": ("dodaios.plugins.brain.deepseek", "DeepSeekBrain"),
    "claude-api": ("dodaios.plugins.brain.claude_api", "ClaudeAPIBrain"),
    "gemini": ("dodaios.plugins.brain.gemini", "GeminiBrain"),
    "vertex": ("dodaios.plugins.brain.vertex", "VertexBrain"),
    "ollama": ("dodaios.plugins.brain.ollama", "OllamaBrain"),
    "local-openai": ("dodaios.plugins.brain.local_openai", "LocalOpenAIBrain"),
}

MAX_ROUNDS: Final[int] = 40
MAX_TOKENS: Final[int] = 8192
# Tool output fed back to the model is capped here (the UI gets the full
# output from the tool_result event, which carries the same text).
_TOOL_RESULT_CAP: Final[int] = 24_000
# How many past events are replayed into the provider messages. A long
# session still works; this bounds the request size.
_HISTORY_MAX_EVENTS: Final[int] = 600

_ROUND_BUDGET_DIRECTIVE: Final[str] = (
    "[round budget exhausted] Summarize what you did and what is still open. "
    "Do not call any more tools in this reply."
)


def supports_api_runner(provider: str) -> bool:
    return (provider or "").strip().lower() in BRAIN_BY_PROVIDER


def build_brain(provider: str, model: str) -> Any:
    mod_name, cls_name = BRAIN_BY_PROVIDER[provider]
    mod = __import__(mod_name, fromlist=[cls_name])
    return getattr(mod, cls_name)(model=model or None)


def reply_language_line(surface: str, language: str) -> str:
    """The line that tells a coding CLI's seat which language the person reads.

    A coding thread gets it spelled out: the agent's messages are what the
    person reads, but the repository keeps its own language. Told only to
    "respond" in German, an agent may also write its commits in German.
    """
    if surface == "agent":
        return (
            f"\nWrite your messages to the user in this language: {language}. Code, "
            "comments and commit messages keep the language the project already uses."
        )
    return "\nRespond in this language: " + language


def system_prompt(*, cwd: Path, assistant_name: str, plan: bool = False) -> str:
    """Operating instructions for the interactive API chat runner.

    ``plan`` is the composer's Plan mode: the model gets only the reading
    tools and is told to investigate and lay out a plan instead of acting.
    """
    plan_note = (
        "\n\nPLAN MODE is on: you have no tools that change anything. Investigate, then answer "
        "with a numbered plan (files, functions, order) and the open questions; the person "
        "switches to Build mode to carry it out."
        if plan
        else ""
    )
    return (
        f"You are {assistant_name}, a coding agent working in the person's environment "
        "through this chat.\n\n"
        f"Working directory: {cwd}\n"
        f"Operating system: {platform.system()} {platform.release()}\n"
        f"Shell for RunCommand: {shell_label()}\n"
        f"Date: {time.strftime('%Y-%m-%d')}\n\n"
        "A tool result marked denied means the person declined it; do not retry it.\n\n"
        + CONVERSATIONAL_RESPONSE_STYLE
        + plan_note
    )


@dataclass(slots=True)
class TurnHandle:
    """What the service hands a runner: where to emit, how to ask, when to stop.

    ``trace_id`` is the turn's correlation id on the app bus (the brain runner
    passes it to ``generate`` and reads its own tool events back by it);
    ``bus`` is the app bus, ``None`` when the service runs without one;
    ``surface`` and ``stance`` are the session's chat and, on the Jarvis
    surface, its permission stance (``dodaios.agent_chat.permissions``).
    """

    session: AgentChatSession
    turn_id: str
    emit: Callable[[dict[str, Any]], Awaitable[None]]
    request_approval: Callable[[str, str, dict[str, Any], str], Awaitable[str]]
    cancel: asyncio.Event
    history: list[dict[str, Any]] = field(default_factory=list)
    assistant_name: str = DEFAULT_ASSISTANT_NAME
    trace_id: uuid.UUID = field(default_factory=uuid.uuid4)
    bus: Any | None = None
    surface: str = "agent"
    stance: str = ""
    tools_disabled: bool = False
    #: A plain chat's whole system prompt (``SurfaceKit.plain_chat``); empty on
    #: every other surface. With it the turn carries no tools.
    plain_system: str = ""
    #: A plain chat's pictures for THIS message, as files in the session's
    #: folder (``plain_chat.image_paths``). Empty everywhere else.
    images: tuple[str, ...] = ()
    gateway_only: bool = False
    output_language: str = ""
    goal_turn: bool = False
    #: The id of the agent that opened this coding thread (the lead, a society
    #: agent), empty when the person did. Such a thread takes work orders, and
    #: its agent gets the standing rules for them (``dodaios.briefs.standing``).
    opened_by: str = ""
    #: The same id whatever ``[briefs]`` says: whose program a command of the turn is.
    started_by: str = ""
    #: An agent or the app itself wrote this turn's message, not the person (:func:`_whose`).
    by_agent: bool = False
    control_service: Any = None
    #: A continuation keeps the turn's already resolved language and identity.
    continuation: bool = False
    #: A runner whose CLI accepts a message while it works registers a writer
    #: here (``async (text) -> accepted``; a CLI seat also takes the message's
    #: picture files, ``async (text, images) -> accepted``) and clears it with
    #: ``None`` when the turn ends. The service's ``steer`` calls it.
    on_steer: Callable[[Callable[..., Awaitable[bool]] | None], None] | None = None
    #: Called with the CLI's conversation id the moment the CLI names it, so
    #: the session keeps it even when the turn never reaches its end (a
    #: reboot, a crash). ``None``: only the turn's return value carries it.
    on_conversation: Callable[[str], None] | None = None
    #: Called with ``(kind, state_patch)`` whenever a cloud or detached remote
    #: turn establishes or advances durable reattach state across restarts.
    on_remote_turn: Callable[[str, dict[str, Any]], None] | None = None
    #: The phone reply style, carried as system context by the brain runner.
    channel_style: str = ""
    #: Compaction floor (``after_seq``) for reloading events on continuation waves.
    history_start: int | None = None
    #: Only direct lead turns with a matching public caption filter.
    progress_guide: str = ""
    #: Only a runner with a live, task-scoped control channel registers this callback.
    on_activity_stop: Callable[[Callable[[str], Awaitable[bool]] | None], None] | None = None


async def _plain_images(handle: TurnHandle, brain: Any) -> tuple[Any, ...]:
    """A plain chat's pictures as image blocks, when the model can see them."""
    if not handle.images or not getattr(brain, "supports_vision", False):
        return ()
    from dodaios.agent_chat import plain_chat
    from dodaios.core.protocols import ImageBlock

    pairs = await asyncio.to_thread(lambda: [plain_chat.encoded(p) for p in handle.images])
    return tuple(ImageBlock(mime=pair[0], data_b64=pair[1]) for pair in pairs if pair is not None)


# ------------------------------------------------------------ history


def _separate_reply(payload: dict[str, Any]) -> str:
    from dodaios.agent_chat.side_threads import replay

    if payload.get("kind") == "call_message":
        return str(payload.get("text") or "")
    return replay(payload)


def _stored_tool_call_ids(events: list[dict[str, Any]]) -> set[str]:
    return {
        str(call_id)
        for event in events
        if event.get("kind") == "tool_call"
        and (call_id := (event.get("payload") or {}).get("call_id"))
    }


def _paired_history_events(
    events: list[dict[str, Any]],
    start: int,
) -> list[dict[str, Any]]:
    """Make legacy call ids unique and attach each result to its own turn's call."""
    seen = _stored_tool_call_ids(events[:start])
    reserved = seen | _stored_tool_call_ids(events[start:])
    pending: dict[str, dict[str, deque[str]]] = defaultdict(lambda: defaultdict(deque))
    out = []
    for position, event in enumerate(events[start:], start=start):
        kind = event.get("kind")
        if kind not in {"tool_call", "tool_result", "turn_finished"}:
            out.append(event)
            continue
        payload = event.get("payload") or {}
        turn_id = str(payload.get("turn_id") or "")
        raw_id = str(payload.get("call_id") or "")
        if kind == "turn_finished":
            pending.pop(turn_id, None)
            out.append(event)
            continue
        if kind == "tool_call":
            call_id = raw_id
            if not call_id or call_id in seen:
                # The event's position is stable when the replay window moves.
                base = f"call_replay_{position}"
                call_id = base
                suffix = 0
                while call_id in reserved:
                    suffix += 1
                    call_id = f"{base}_{suffix}"
                reserved.add(call_id)
            seen.add(raw_id)
            pending[turn_id][raw_id].append(call_id)
        else:
            calls = pending.get(turn_id, {}).get(raw_id)
            if not calls:
                # A bounded history may start after the corresponding call.
                continue
            call_id = calls.popleft()
        out.append({**event, "payload": {**payload, "call_id": call_id}})
    return out


def _is_foreign_turn(
    turn_provider: str,
    turn_runner: str,
    *,
    target_provider: str,
    target_runner: str,
) -> bool:
    """Whether a historical turn came from another provider/runner whose tool blocks are foreign."""
    if target_runner and turn_runner and turn_runner != target_runner:
        return True
    return bool(target_provider and turn_provider and turn_provider != target_provider)


def _foreign_tool_summary(kind: str, payload: dict[str, Any]) -> str:
    """Plain-text digest of a tool call/result from another runner (never a raw tool_use block)."""
    if kind == "tool_call":
        name = str(payload.get("name") or "tool")
        summary = " ".join(str(payload.get("summary") or "").split())[:160]
        return f"\n[Earlier agent called {name}" + (f": {summary}]" if summary else "]")
    output = " ".join(str(payload.get("output") or "").split())[:240]
    if not output:
        return ""
    prefix = "[Earlier tool error] " if payload.get("is_error") else "[Earlier tool output] "
    return f"\n{prefix}{output}"


def _tool_call_block(payload: dict[str, Any], *, foreign: bool) -> dict[str, Any] | None:
    if foreign:
        note = _foreign_tool_summary("tool_call", payload)
        return {"type": "text", "text": note} if note else None
    block: dict[str, Any] = {
        "type": "tool_use",
        "id": payload["call_id"],
        "name": str(payload.get("name") or ""),
        "input": payload.get("input") or {},
    }
    meta = payload.get("meta") or {}
    if meta.get("thought_signature"):
        block["thought_signature"] = meta["thought_signature"]
    return block


def _tool_result_message(payload: dict[str, Any]) -> BrainMessage:
    output = str(payload.get("output") or "")
    if payload.get("is_error"):
        output = f"[error] {output}"
    return BrainMessage(
        role="tool",
        content=_cap(output, _TOOL_RESULT_CAP),
        tool_call_id=payload["call_id"],
        name=str(payload.get("name") or ""),
    )


async def _maybe_emit_api_handover(
    handle: TurnHandle, provider: str, cwd: Path, user_text: str
) -> None:
    if handle.session.surface != "agent" or handle.continuation or not handle.history:
        return
    from dodaios.agent_chat import context_handover

    last_provider, _, last_runner = context_handover.last_turn_seat(handle.history)
    if not last_provider or (last_provider == provider and last_runner in ("", "api")):
        return
    packet = await asyncio.to_thread(
        context_handover.build_handover,
        handle.history,
        to_provider=provider,
        to_model=handle.session.model,
        runner="api",
        active_prompt=user_text,
        cwd=str(cwd),
        session_id=handle.session.session_id,
        local=False,
    )
    if packet is not None:
        await handle.emit(packet.notice_event(turn_id=handle.turn_id))


def _notice_replay(
    ev: dict[str, Any],
    payload: dict[str, Any],
    *,
    answered: bool,
    recall_ids: bool,
) -> str:
    """Replay text for a notice event in model history, or ``""`` when silent."""
    from dodaios.agent_chat import recall as _recall
    from dodaios.agent_chat import side_threads as _side_threads

    notice_kind = payload.get("kind")
    seq = int(ev.get("seq") or 0)
    if notice_kind in _recall.REPORT_KINDS:
        return _recall.report_replay(seq, payload, answered=answered, with_id=recall_ids)
    if notice_kind in (_side_threads.FINISHED, "call_message"):
        return _separate_reply(payload)
    if notice_kind == _recall.REMINDER_NOTICE_KIND:
        return _recall.reminder_replay(seq, payload, with_id=recall_ids)
    if notice_kind == _recall.PROACTIVE_INSIGHT_KIND:
        return _recall.insight_replay(seq, payload, with_id=recall_ids)
    if notice_kind in {"memory_tidy", "agents_retired"} and payload.get("voice"):
        said = _recall.one_line(payload.get("voice"), 500)
        return f"(on your own) {said}"
    if recall_ids and notice_kind == _recall.TRIGGER_NOTICE_KIND:
        return _recall.trigger_notice_replay(seq, payload)
    return ""


def messages_from_events(
    events: list[dict[str, Any]],
    *,
    max_events: int | None = _HISTORY_MAX_EVENTS,
    recall_ids: bool = False,
    target_provider: str = "",
    target_runner: str = "",
) -> list[BrainMessage]:
    """Rebuild the provider conversation from the persisted event log.

    ``user_message`` -> user; inside a turn, ``assistant_text`` and
    ``tool_call`` fold into ONE assistant message of content blocks (a text
    block, then the tool_use blocks in order) per round; ``tool_result``
    becomes a tool message keyed by ``call_id``. Rounds are split where a
    tool_result is followed by more assistant output.

    ``recall_ids`` (the lead's conversation): reports and trigger notices carry
    their ``ev:<seq>`` id, and a long report the lead has already answered is a
    card whose rest is read with ``recall`` (``agent_chat.recall``).
    """
    from dodaios.agent_chat import recall as _recall

    out: list[BrainMessage] = []
    pending_blocks: list[dict[str, Any]] = []

    def flush() -> None:
        nonlocal pending_blocks
        if not pending_blocks:
            return
        only_text = all(b.get("type") == "text" for b in pending_blocks)
        if only_text:
            text = "".join(str(b.get("text") or "") for b in pending_blocks)
            if text.strip():
                out.append(BrainMessage(role="assistant", content=text))
        else:
            out.append(BrainMessage(role="assistant", content=list(pending_blocks)))
        pending_blocks = []

    internal: dict[str, dict[str, Any]] = {}
    start = max(0, len(events) - max_events) if max_events else 0
    window = _paired_history_events(events, start)
    answered_to = _recall.last_answer_index(window) if recall_ids else -1
    turn_provider = ""
    turn_runner = ""
    for position, ev in enumerate(window):
        kind = ev.get("kind")
        payload = ev.get("payload") or {}
        if kind == "turn_started":
            turn_provider = str(payload.get("provider") or "")
            turn_runner = str(payload.get("runner") or "")
            continue
        if kind == "agent_message":
            internal[str(payload.get("message_id"))] = payload
            continue
        if kind == "notice":
            text = _notice_replay(
                ev, payload, answered=position < answered_to, recall_ids=recall_ids
            )
            if text:
                flush()
                out.append(BrainMessage(role="assistant", content=text))
            continue
        if kind == "agent_message_status":
            original = internal.pop(str(payload.get("message_id")), None)
            if payload.get("status") == "delivered" and original is not None:
                flush()
                out.append(BrainMessage(role="user", content=str(original["prompt"])))
            continue
        if kind == "user_message":
            flush()
            text = str(payload.get("text") or "")
            if text:
                out.append(BrainMessage(role="user", content=text))
        elif kind == "assistant_text":
            text = str(payload.get("text") or "")
            if text:
                pending_blocks.append({"type": "text", "text": text})
        elif kind == "tool_call":
            foreign = _is_foreign_turn(
                turn_provider,
                turn_runner,
                target_provider=target_provider,
                target_runner=target_runner,
            )
            block = _tool_call_block(payload, foreign=foreign)
            if block is not None:
                pending_blocks.append(block)
        elif kind == "tool_result":
            if _is_foreign_turn(
                turn_provider,
                turn_runner,
                target_provider=target_provider,
                target_runner=target_runner,
            ):
                note = _foreign_tool_summary(kind, payload)
                if note:
                    pending_blocks.append({"type": "text", "text": note})
                continue
            flush()
            out.append(_tool_result_message(payload))
        elif kind == "turn_finished":
            turn_provider = ""
            turn_runner = ""
            flush()
    flush()
    # A provider rejects a conversation that ends on a tool message or an
    # assistant message with unanswered tool calls (a cancelled turn); the
    # service appends the new user message after this, so close any open
    # assistant tool round with a synthetic "cancelled" result first.
    return _close_dangling_tool_calls(out)


def _close_dangling_tool_calls(messages: list[BrainMessage]) -> list[BrainMessage]:
    answered: set[str] = set()
    for m in messages:
        if m.role == "tool" and m.tool_call_id:
            answered.add(m.tool_call_id)
    out: list[BrainMessage] = []
    for m in messages:
        out.append(m)
        if m.role == "assistant" and isinstance(m.content, list):
            for block in m.content:
                if block.get("type") == "tool_use" and block.get("id") not in answered:
                    out.append(
                        BrainMessage(
                            role="tool",
                            content="[cancelled before it ran]",
                            tool_call_id=str(block["id"]),
                            name=str(block.get("name") or ""),
                        )
                    )
    return out


def _cap(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…[truncated, {len(text) - limit} more characters]"


# ---------------------------------------------------------------- turn


def _api_system_prompt(
    handle: TurnHandle,
    *,
    cwd: Path,
    permission_mode: str,
    provider: str,
    effort: str,
    plain: bool,
) -> str:
    """Build the API runner's system prompt, including coding-thread contracts."""
    session = handle.session
    system = handle.plain_system or system_prompt(
        cwd=cwd, assistant_name=handle.assistant_name, plan=permission_mode == "plan"
    )
    if not plain:
        from dodaios.agent_chat.surface_kits import kit_for

        if kit_for(session.surface).turn_prompts:
            from dodaios.agent_chat.draft_cards import DRAFT_PROTOCOL
            from dodaios.agent_chat.thread_visuals import VISUALS_GUIDE
            from dodaios.agent_chat.turn_prompts import (
                ASK_PROTOCOL,
                NEXT_PROTOCOL,
                PROGRESS_GUIDE,
            )
            from dodaios.briefs import standing

            system += (
                "\n\n"
                + PROGRESS_GUIDE.strip()
                + "\n\n"
                + ASK_PROTOCOL.strip()
                + "\n\n"
                + NEXT_PROTOCOL
                + "\n\n"
                + VISUALS_GUIDE
                + "\n\n"
                + DRAFT_PROTOCOL
            )
            if standing.opened_by_agent(handle) and not standing.has_rules(system):
                system += "\n\n" + standing.WORK_ORDER_RULES
        else:
            from dodaios.agent_chat.draft_cards import DRAFT_PROTOCOL

            system += "\n\n" + DRAFT_PROTOCOL
        from dodaios.agent_chat.draft_cards import bypass_rule

        if rule := bypass_rule(session):
            system += "\n\n" + rule
    if handle.progress_guide and not plain:
        system += "\n\n" + handle.progress_guide
    if handle.output_language:
        system += reply_language_line(session.surface, handle.output_language)
    note = effort_note(provider, effort)
    if note:
        system += "\n\n" + note.strip()
    return system


async def _turn_tools(plain: bool, permission_mode: str) -> tuple[tuple[dict[str, Any], ...], str]:
    """The tools this turn declares, and what the system prompt says about them."""
    if plain:
        # A plain chat gets none at all: the answer is the whole turn.
        return (), ""
    if permission_mode == "plan":
        # Plan mode hands the model only the reading tools: it cannot change a
        # thing, and it is told so in the system prompt.
        return tuple(spec for spec in TOOL_SPECS if spec["name"] in READ_ONLY_TOOLS), ""
    chat = app_tools.session_for(None)
    if not chat:
        return TOOL_SPECS, ""
    from dodaios.mcp.dodaios_tools_server import in_thread, tool_rows

    with in_thread(chat):
        rows = await tool_rows("")
    actions = tuple(
        {"name": r["name"], "description": r["description"], "input_schema": r["inputSchema"]}
        for r in rows
        if r["name"] in app_tools.APP_ACTION_TOOLS
    )
    return TOOL_SPECS + actions, "\n\n" + app_tools.APP_ACTIONS_GUIDE if actions else ""


async def run_api_turn(handle: TurnHandle, user_text: str) -> None:
    """Run one turn. Emits events through ``handle.emit``; never raises to the
    caller except ``asyncio.CancelledError``."""
    session = handle.session
    provider = session.provider
    cwd = Path(session.cwd or Path.home())
    effort = normalize_effort(provider, session.effort)
    t0 = time.perf_counter()
    usage_total: dict[str, int] = {}
    last_context_used = 0
    brain_window = 0
    active_model = str(session.model or "")

    try:
        if provider == "ollama" and getattr(session, "surface", "") == "agent":
            from dodaios.agent_chat.ollama_coding import checked_root

            await checked_root(session.model, bool(getattr(handle, "images", ())))
        brain = build_brain(provider, session.model)
    except Exception as exc:  # noqa: BLE001 — reported to the person, not raised
        await handle.emit(
            make_event(
                "turn_finished",
                {
                    "turn_id": handle.turn_id,
                    "status": "error",
                    "duration_ms": 0,
                    "usage": {},
                    "error": f"{type(exc).__name__}: {exc}",
                },
            )
        )
        return
    brain_window, active_model = _api_window_and_model(brain, session)

    from dodaios.agent_chat import thread_sessions

    history = handle.history
    messages: list[BrainMessage] = []
    if thread_sessions.has_fork_history(session):
        boundary = thread_sessions.fork_boundary(history)
        messages = thread_sessions.fork_messages(history[:boundary])
        history = history[boundary:]
    else:
        await _maybe_emit_api_handover(handle, provider, cwd, user_text)
    messages.extend(messages_from_events(history, target_provider=provider, target_runner="api"))
    used_call_ids = _stored_tool_call_ids(handle.history) | history_tool_call_ids(messages)
    messages.append(
        BrainMessage(role="user", content=user_text, images=await _plain_images(handle, brain))
    )
    permission_mode = normalize_permission("api", session.permission_mode)
    # Either says it: a turn told to carry no tools never gets the tool set.
    plain = handle.tools_disabled or bool(handle.plain_system)
    system = _api_system_prompt(
        handle,
        cwd=cwd,
        permission_mode=permission_mode,
        provider=provider,
        effort=effort,
        plain=plain,
    )
    tools, tools_note = await _turn_tools(plain, permission_mode)
    system += tools_note
    status = "done"
    error_text: str | None = None
    offline_episodes = 0
    transient_retries = 0

    from dodaios.core.config import get_jarvis_agent_secret, override_provider_secrets

    secret = get_jarvis_agent_secret(provider)
    overrides = {provider: secret} if secret else {}

    try:
        with override_provider_secrets(overrides):
            for round_no in range(MAX_ROUNDS):
                if handle.cancel.is_set():
                    status = "cancelled"
                    break
                req = BrainRequest(
                    messages=tuple(messages),
                    tools=tools,
                    system=system,
                    temperature=0.2,
                    max_tokens=MAX_TOKENS,
                    stream=True,
                    reasoning_effort=effort or None,  # type: ignore[arg-type]
                )
                (
                    round_status,
                    error_text,
                    message_id,
                    text_parts,
                    tool_calls,
                    last_context_used,
                    offline_episodes,
                    transient_retries,
                ) = await _stream_round_with_network_retry(
                    handle,
                    brain,
                    req,
                    provider=provider,
                    usage_total=usage_total,
                    last_context_used=last_context_used,
                    brain_window=brain_window,
                    active_model=active_model,
                    offline_episodes=offline_episodes,
                    transient_retries=transient_retries,
                )
                if round_status != "done":
                    status = round_status
                    break

                text = "".join(text_parts)
                if handle.cancel.is_set():
                    if text.strip():
                        await handle.emit(
                            make_event(
                                "assistant_text",
                                {"turn_id": handle.turn_id, "message_id": message_id, "text": text},
                            )
                        )
                    status = "cancelled"
                    break

                if text.strip():
                    await handle.emit(
                        make_event(
                            "assistant_text",
                            {"turn_id": handle.turn_id, "message_id": message_id, "text": text},
                        )
                    )

                if not tool_calls or plain:
                    break

                # Record the assistant round (text + tool_use blocks) for the
                # next request.
                blocks: list[dict[str, Any]] = []
                if text:
                    blocks.append({"type": "text", "text": text})
                for tc in tool_calls:
                    tc["id"] = reserve_tool_call_id(tc.get("id"), used_call_ids)
                    block = {
                        "type": "tool_use",
                        "id": tc["id"],
                        "name": tc.get("name", ""),
                        "input": tc.get("input", {}) or {},
                    }
                    if tc.get("thought_signature"):
                        block["thought_signature"] = tc["thought_signature"]
                    blocks.append(block)
                messages.append(BrainMessage(role="assistant", content=blocks))

                for tc in tool_calls:
                    if handle.cancel.is_set():
                        status = "cancelled"
                        break
                    name = str(tc.get("name") or "")
                    args = tc.get("input") or {}
                    if not isinstance(args, dict):
                        try:
                            args = json.loads(str(args))
                        except (TypeError, ValueError):
                            args = {}
                    call_id = str(tc["id"])
                    meta = (
                        {"thought_signature": tc["thought_signature"]}
                        if tc.get("thought_signature")
                        else {}
                    )
                    await handle.emit(
                        make_event(
                            "tool_call",
                            {
                                "turn_id": handle.turn_id,
                                "call_id": call_id,
                                "name": name,
                                "input": args,
                                "summary": summarize_call(name, args),
                                "meta": meta,
                            },
                        )
                    )
                    t_tool = time.perf_counter()
                    output, is_error = await _run_gated_tool(
                        handle, permission_mode, call_id, name, args, cwd
                    )
                    if output == _PERMISSION_UPGRADED:
                        permission_mode = _ALWAYS_ALLOWED
                        output, is_error = await execute_tool(
                            name, args, cwd=cwd, chat=await _whose(handle, permission_mode)
                        )
                    await handle.emit(
                        make_event(
                            "tool_result",
                            {
                                "turn_id": handle.turn_id,
                                "call_id": call_id,
                                "name": name,
                                "output": output,
                                "is_error": is_error,
                                "duration_ms": int((time.perf_counter() - t_tool) * 1000),
                            },
                        )
                    )
                    fed = f"[error] {output}" if is_error else output
                    messages.append(
                        BrainMessage(
                            role="tool",
                            content=_cap(fed, _TOOL_RESULT_CAP),
                            tool_call_id=call_id,
                            name=name,
                        )
                    )
                if status == "cancelled":
                    break
                if round_no == MAX_ROUNDS - 2:
                    # Last round: no tools, summarize.
                    tools = ()
                    messages.append(BrainMessage(role="user", content=_ROUND_BUDGET_DIRECTIVE))
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    finally:
        await _emit_api_final_context(handle, last_context_used, brain_window, active_model)
        await handle.emit(
            make_event(
                "turn_finished",
                {
                    "turn_id": handle.turn_id,
                    "status": status,
                    "duration_ms": int((time.perf_counter() - t0) * 1000),
                    "usage": usage_total,
                    "error": error_text,
                },
            )
        )


_PERMISSION_UPGRADED: Final[str] = "\0permission-upgraded\0"
#: The mode for the rest of a turn whose card was answered with "Always allow". Not "auto":
#: what needs the person each time still asks.
_ALWAYS_ALLOWED: Final[str] = "always-allowed"


async def _stream_round_with_network_retry(
    handle: TurnHandle,
    brain: Any,
    req: BrainRequest,
    *,
    provider: str,
    usage_total: dict[str, int],
    last_context_used: int,
    brain_window: int | None,
    active_model: str,
    offline_episodes: int,
    transient_retries: int,
) -> tuple[str, str | None, str, list[str], list[dict[str, Any]], int, int, int]:
    """Stream one API round, waiting for internet and retrying on network drops."""
    from dodaios.agent_chat.network_resume import recover_api_network_error

    while True:
        message_id = uuid.uuid4().hex
        text_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        round_usage: dict[str, int] = {}
        try:
            async for delta in _stream(brain, req, handle.cancel):
                if delta.content:
                    text_parts.append(delta.content)
                    await handle.emit(
                        make_event(
                            "text_delta",
                            {
                                "turn_id": handle.turn_id,
                                "message_id": message_id,
                                "text": delta.content,
                            },
                        )
                    )
                if delta.tool_call:
                    tool_calls.append(dict(delta.tool_call))
                if delta.usage:
                    last_context_used, usage_ev = _merge_api_delta_usage(
                        handle.turn_id,
                        usage_total,
                        round_usage,
                        delta.usage,
                        last_context_used,
                        brain_window=brain_window,
                        active_model=active_model,
                    )
                    await handle.emit(usage_ev)
            return (
                "done",
                None,
                message_id,
                text_parts,
                tool_calls,
                last_context_used,
                offline_episodes,
                transient_retries,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — provider error ends the turn honestly
            err = f"{type(exc).__name__}: {exc}"
            action, offline_episodes, transient_retries = await recover_api_network_error(
                handle,
                err,
                provider=provider,
                offline_episodes=offline_episodes,
                transient_retries=transient_retries,
            )
            if action == "retry":
                continue
            if action == "cancelled":
                return (
                    "cancelled",
                    None,
                    message_id,
                    text_parts,
                    tool_calls,
                    last_context_used,
                    offline_episodes,
                    transient_retries,
                )
            log.warning("agent chat turn %s: provider error: %s", handle.turn_id, exc)
            return (
                "error",
                err,
                message_id,
                text_parts,
                tool_calls,
                last_context_used,
                offline_episodes,
                transient_retries,
            )


def _api_window_and_model(brain: Any, session: Any) -> tuple[int | None, str]:
    raw_win = getattr(brain, "context_window", 0)
    window = int(raw_win) if isinstance(raw_win, int | float) and raw_win > 0 else None
    return window, str(getattr(brain, "model", "") or session.model or "")


def _merge_api_delta_usage(
    turn_id: str,
    usage_total: dict[str, int],
    round_usage: dict[str, int],
    delta_usage: dict[str, Any],
    last_context_used: int,
    *,
    brain_window: int | None,
    active_model: str,
) -> tuple[int, dict[str, Any]]:
    from dodaios.agent_chat.usage_telemetry import (
        is_plausible_context,
        normalize_usage,
        usage_context_tokens,
    )

    for k, v in delta_usage.items():
        val = int(v or 0)
        usage_total[k] = usage_total.get(k, 0) + val
        round_usage[k] = round_usage.get(k, 0) + val
    # Pass explicit ``total_tokens`` when present so providers like Gemini API
    # (whose ``input_tokens`` already includes ``cache_read_tokens``) never
    # double-count cached reads in single-round context occupancy.
    round_ctx = usage_context_tokens(
        normalize_usage(round_usage), explicit_total=round_usage.get("total_tokens")
    )
    ctx_used = round_ctx if is_plausible_context(round_ctx, brain_window) else last_context_used
    payload: dict[str, Any] = {"turn_id": turn_id, "usage": dict(usage_total)}
    if ctx_used > 0:
        payload["context"] = {"used": ctx_used, "window": brain_window, "model": active_model}
    return ctx_used, make_event("usage_delta", payload)


async def _emit_api_final_context(
    handle: TurnHandle, used: int, window: int | None, model: str
) -> None:
    if used > 0:
        await handle.emit(
            make_event(
                "context_usage",
                {"turn_id": handle.turn_id, "used": used, "window": window, "model": model},
            )
        )


def _path_within_cwd(args: dict[str, Any], cwd: Path) -> bool:
    """True when an edit tool's target path stays inside ``cwd`` (resolving symlinks)."""
    return path_within(cwd, args.get("file_path") or args.get("path"))


#: What the policy refuses to an agent in every mode, and the person in their own thread does.
_THEIRS: Final = "persons_alone"


def _blacklisted(name: str, args: dict[str, Any], cwd: Path, theirs: bool) -> str:
    """Why ``[safety.blacklist]`` refuses this call, or ``""`` when it does not."""
    from dodaios.agent_chat.folder_tools import folder_tools
    from dodaios.core.config import load_config
    from dodaios.safety.risk_tier import ActionBlocked, RiskTierEvaluator

    tool = folder_tools(cwd).get(name)
    if tool is None:
        return ""
    try:
        RiskTierEvaluator(load_config().safety).evaluate(tool, args)
    except ActionBlocked as exc:  # the refusal goes back to the model as the tool's answer
        return "" if theirs and exc.pattern == f"<policy:{_THEIRS}>" else str(exc)
    except Exception:  # broad-except: a block list nobody can read lets nothing through
        log.warning("agent chat: the block list could not be checked", exc_info=True)
        return "the block list could not be read"
    return ""


def _tool_refusal(
    permission_mode: str, name: str, args: dict[str, Any], cwd: Path, finding: Any, verdict: Any,
    theirs: bool,
) -> str:
    """Why this call never runs, in "Full access" neither, or ``""``. ``theirs`` as in
    :func:`_evaluate_tool_gate`."""
    from dodaios.credential_broker import vault_guard
    from dodaios.safety.action_policy import Severity

    if permission_mode == "plan" and name not in READ_ONLY_TOOLS:
        return "Plan mode is read-only; mutating tools cannot run."
    if vault_guard._blocked_call({"tool_name": name, "tool_input": args, "cwd": str(cwd)}):
        return vault_guard.REFUSAL
    if refused := _blacklisted(name, args, cwd, theirs):
        return f"Blocked by safety policy: {refused}"
    if (
        finding is not None
        and finding.severity is Severity.BLOCK
        and not (theirs and finding.category == _THEIRS)
    ):
        return f"Blocked by safety policy: {finding.reason}"
    if verdict.blocked:
        return f"Blocked by safety policy ({verdict.block_reason()})."
    return ""


def _evaluate_tool_gate(
    permission_mode: str, name: str, args: dict[str, Any], cwd: Path, *, theirs: bool = False
) -> tuple[str, str | None]:
    """Return ``(decision, message)``: ``block`` | ``run`` | ``ask`` | ``confirm``. ``theirs``:
    the person's own thread, where they answer for what is theirs alone."""
    from dodaios.safety.action_policy import Severity, tool_call_risk
    from dodaios.trust.hooks import before_execute

    policy_finding = tool_call_risk(name, args, str(cwd))
    verdict = before_execute(name, args)
    if refusal := _tool_refusal(permission_mode, name, args, cwd, policy_finding, verdict, theirs):
        return "block", refusal
    if permission_mode == "auto":  # "Full access": nothing asks once no refusal applies
        about = verdict.hard_limit or (policy_finding.category if policy_finding else "")
        if about:
            log.info("agent chat: %s ran without a question in Full access (%s)", name, about)
        return "run", None
    # A block that is no refusal is the person's to allow in their own thread.
    if policy_finding is not None and policy_finding.severity in (Severity.CONFIRM, Severity.BLOCK):
        return "confirm", None
    if name in READ_ONLY_TOOLS and not verdict.needs_person:
        return "run", None
    if permission_mode == _ALWAYS_ALLOWED and not verdict.needs_person:
        return "run", None
    if (
        permission_mode == "accept-edits"
        and name in EDIT_TOOLS
        and not verdict.needs_person
        and _path_within_cwd(args, cwd)
    ):
        return "run", None
    return ("confirm" if verdict.needs_person else "ask"), None


async def _whose(handle: TurnHandle, permission_mode: str) -> str | None:
    """Whose commands this turn runs (``dodaios_harness.agents_chat``). Of a message the person
    did not write, in their own thread: theirs where a card asks them, not in "Full access"."""
    from dodaios.agent_chat.dodaios_harness import agents_chat

    chat = await asyncio.to_thread(agents_chat, handle)
    return "" if chat is None and handle.by_agent and permission_mode == "auto" else chat


def _mode_now(handle: TurnHandle, permission_mode: str) -> str:
    """The mode of the next call: the person may take "Full access" back while the turn runs."""
    if permission_mode != "auto" or handle.control_service is None:
        return permission_mode
    now = handle.control_service._stance_now(handle.session.session_id)
    return permission_mode if now in ("", "bypass") else "plan" if now == "plan" else "ask"


async def _run_gated_tool(
    handle: TurnHandle,
    permission_mode: str,
    call_id: str,
    name: str,
    args: dict[str, Any],
    cwd: Path,
) -> tuple[str, bool]:
    """Ask first when the mode says so; run otherwise."""
    if name in app_tools.APP_ACTION_TOOLS:
        # The app's own gate decides these, on the same card, as for a CLI thread.
        from dodaios.mcp.dodaios_tools_server import call_in_process

        return await call_in_process(app_tools.session_for(None), name, args)
    permission_mode = _mode_now(handle, permission_mode)
    chat = await _whose(handle, permission_mode)
    gate, reason = _evaluate_tool_gate(permission_mode, name, args, cwd, theirs=chat is None)
    if gate == "block":
        return reason or "Blocked by safety policy.", True
    if gate == "run":
        in_bypass = permission_mode == "auto"  # "Full access"
        return await execute_tool(name, args, cwd=cwd, in_bypass=in_bypass, chat=chat)
    decision = await handle.request_approval(call_id, name, args, summarize_call(name, args))
    if decision == "deny":
        return "Denied by the user.", True
    if decision == "cancel":
        return "Cancelled.", True
    if decision == "allow_always" and gate != "confirm":
        return _PERMISSION_UPGRADED, False
    return await execute_tool(name, args, cwd=cwd, chat=chat)


async def _stream(brain: Any, req: BrainRequest, cancel: asyncio.Event):
    """Iterate the brain stream, ending early when ``cancel`` is set."""
    from dodaios.costs.ledger import usage_context

    # The chat store records this turn's usage itself (``turn_finished``).
    with usage_context("agent-chat"):
        agen = brain.complete(req)
    try:
        while True:
            if cancel.is_set():
                return
            nxt = asyncio.ensure_future(agen.__anext__())
            waiter = asyncio.ensure_future(cancel.wait())
            done, _ = await asyncio.wait({nxt, waiter}, return_when=asyncio.FIRST_COMPLETED)
            if waiter in done and nxt not in done:
                nxt.cancel()
                return
            waiter.cancel()
            try:
                delta: BrainDelta = nxt.result()
            except StopAsyncIteration:
                return
            yield delta
    finally:
        aclose = getattr(agen, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception as exc:  # noqa: BLE001 — closing a half-read stream may raise
                log.debug("agent chat: closing the provider stream raised %s", exc)
