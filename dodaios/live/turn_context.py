"""Per-turn memory recall, language propagation and reconnect refresh for GPT-Live."""

from __future__ import annotations

import asyncio
import copy
import logging
from typing import Any

from dodaios.i18n.locales import language_name
from dodaios.live import identity as live_identity
from dodaios.live.coordination import spoken_language_rule

log = logging.getLogger(__name__)


async def push_language_update(session: Any) -> None:
    """Propagate a resolved conversation language silently to the speaking model."""
    connection = getattr(session, "_connection", None)
    language = str(getattr(session, "_conversation_language", "") or "")
    if connection is None or getattr(session, "_closing", False) or not language:
        return
    try:
        await connection.send(
            {
                "type": "session.thinking.append",
                "delegation_id": None,
                "content": "Apply this language update silently. "
                + spoken_language_rule(language),
            }
        )
    except (OSError, RuntimeError, ValueError):
        log.warning("Live reply language update could not be delivered", exc_info=True)


async def inject_recalled_memory(session: Any, text: str, revision: int) -> None:
    """Recall matching vault memories for ``text`` and attach them silently."""
    query = str(text or "").strip()
    if not query:
        return
    recalled = await live_identity.recall_memory(query)
    if not recalled:
        return
    connection = getattr(session, "_connection", None)
    tools = getattr(session, "_tools", None)
    if getattr(session, "_closing", False) or connection is None:
        return
    if tools is not None and getattr(tools, "revision", revision) != revision:
        return
    if recalled == getattr(session, "_last_recalled_memory", ""):
        return
    session._last_recalled_memory = recalled
    try:
        await connection.send(
            {
                "type": "response.item.create",
                "item": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": recalled}],
                },
            }
        )
        await connection.send(
            {
                "type": "session.thinking.append",
                "delegation_id": None,
                "content": recalled,
            }
        )
    except (OSError, RuntimeError, ValueError):
        log.warning("Live recalled memory could not be delivered", exc_info=True)


def schedule_memory_recall(session: Any, text: str, revision: int) -> None:
    """Schedule bounded per-turn recall off the event-receiving critical path."""
    if not str(text or "").strip():
        return
    task = asyncio.create_task(
        inject_recalled_memory(session, text, revision),
        name="live-memory-recall",
    )
    tasks = getattr(session, "_control_tasks", None)
    if isinstance(tasks, set):
        tasks.add(task)
        task.add_done_callback(tasks.discard)


async def note_spoken_user_text(session: Any, text: str, revision: int) -> None:
    """Update call language and schedule memory recall for spoken user input."""
    if session._update_user_language(text):
        await push_language_update(session)
    schedule_memory_recall(session, text, revision)


async def note_typed_user_text(session: Any, text: str) -> None:
    """Update turn state, language, and recalled memories for typed GPT-Live input."""
    revision = 0
    tools = getattr(session, "_tools", None)
    if tools is not None:
        tools.user_text = text
        if session._update_user_language(text):
            await push_language_update(session)
        tools.revision += 1
        revision = tools.revision
        if not getattr(session, "_recovering", False):
            session._resume_needs_input = False
            tools.accept_new_input()
            session._reconnect_attempts = 0
    await inject_recalled_memory(session, text, revision)


async def note_delegated_language_and_recall(session: Any) -> None:
    """Ensure language and recall are current when an API-key delegation opens."""
    tools = getattr(session, "_tools", None)
    if tools is None:
        return
    text = str(getattr(tools, "user_text", "") or "")
    if session._update_user_language(text):
        await push_language_update(session)
    schedule_memory_recall(session, text, int(getattr(tools, "revision", 0)))


async def handle_transcript_delta(
    session: Any,
    event: dict,
    kind: str,
    *,
    says_something: Any,
    caption_epoch: int | None = None,
) -> None:
    """Process one streaming user/assistant transcript delta on API-key GPT-Live."""
    from typing import Literal
    from uuid import uuid4

    from dodaios.live.state import TranscriptFragment

    assert session._ledger is not None and session._tools is not None
    role: Literal["user", "assistant"] = (
        "user" if kind == "session.input_transcript.delta" else "assistant"
    )
    delta = str(event.get("delta", ""))
    fragment = TranscriptFragment(
        session.session_id,
        event.get("event_id") or str(uuid4()),
        role,
        delta,
        session._timeline_offset + int(event.get("start_ms", 0)),
        session._timeline_offset + int(event.get("end_ms", 0)),
    )
    if not await asyncio.to_thread(session._ledger.append, fragment):
        return
    caption = session._transcript.feed(
        session_id=session.session_id,
        trace_id=session._indicator_trace_id,
        event_id=fragment.event_id,
        role=role,
        text=delta,
        start_ms=fragment.start_ms,
        end_ms=fragment.end_ms,
    )
    session._captions[role] = caption.text
    if session._bus is not None:
        await session._bus.publish(caption)
    current = fragment.end_ms >= session._last_end[role]
    session._last_end[role] = max(session._last_end[role], fragment.end_ms)
    if role == "user" and current:
        session._tools.note_user_caption(session._captions[role], caption.segment_id)
        # "Mhm" while Jarvis works is not a new request; counting it
        # discarded running actions as superseded (live 2026-10-01).
        if says_something(delta):
            session._tools.revision += 1
            await note_spoken_user_text(session, session._captions[role], session._tools.revision)
        if not session._closing and not session._recovering:
            session._resume_needs_input = False
            session._tools.accept_new_input()
            session._reconnect_attempts = 0
    await session._send_json(
        {
            "type": "transcript",
            "role": role,
            "text": session._captions[role],
            "is_final": False,
            "fragment": delta,
            "event_id": fragment.event_id,
            "start_ms": fragment.start_ms,
            "end_ms": fragment.end_ms,
        }
    )
    if current and session._is_current_output_caption(role, caption_epoch):
        await session._speech_timing(
            caption, delta, event.get("start_ms"), event.get("end_ms")
        )
        await session._note_thinking()


async def handle_input_transcript_done(session: Any, event: dict) -> bool:
    """Process a non-snapshot ``session.input_transcript.done`` final on API-key Live."""
    if event.get("type") != "session.input_transcript.done":
        return False
    text = str(
        event.get("transcript") or event.get("text") or session._captions.get("user") or ""
    ).strip()
    if not text:
        return True
    tools = getattr(session, "_tools", None)
    revision = 0
    if tools is not None:
        segment = str(event.get("segment_id") or event.get("event_id") or "")
        tools.note_user_caption(text, segment)
        revision = int(getattr(tools, "revision", 0))
    await note_spoken_user_text(session, text, revision)
    return True


def build_replacement_session_config(
    session: Any, history: list[dict], *, identity_fn: Any = None,
) -> dict:
    """Rebuild the reconnect payload with fresh identity, memory and language."""
    from dodaios.live.config import build_session_config

    profile = getattr(getattr(session, "_config", None), "live", None)
    tools = getattr(session, "_tools", None)
    declarations = getattr(tools, "declarations", None)
    read_identity = identity_fn if callable(identity_fn) else live_identity._identity
    refreshed_identity = read_identity(session._config)
    rebuilt = False
    if (
        profile is not None
        and getattr(profile, "configured", False)
        and str(getattr(profile, "backend_model", "") or "").strip()
        and callable(declarations)
    ):
        session._base_session_config = build_session_config(
            profile,
            language=session._conversation_language,
            tools=declarations(defer_catalog=True),
            identity=refreshed_identity,
        )
        rebuilt = True

    config = copy.deepcopy(session._base_session_config)
    config["input"] = history
    instructions = str(config.get("instructions") or "")
    if not rebuilt and refreshed_identity and refreshed_identity not in instructions:
        instructions = (refreshed_identity + "\n\n" + instructions).strip()
    instructions += (
        " Reconnected; earlier receipts stay valid. Wait for the user before any task."
    )
    name = language_name(session._conversation_language)
    if name:
        instructions += f" The current conversation language is {name}."
    config["instructions"] = instructions

    delegation = config.get("delegation")
    if isinstance(delegation, dict):
        responses = delegation.get("responses")
        if isinstance(responses, dict) and isinstance(responses.get("instructions"), str):
            backend_instructions = responses["instructions"]
            if (
                not rebuilt
                and refreshed_identity
                and refreshed_identity not in backend_instructions
            ):
                backend_instructions = (
                    refreshed_identity + "\n\n" + backend_instructions
                ).strip()
            if name:
                backend_instructions += f" The current conversation language is {name}."
            responses["instructions"] = backend_instructions
    return config
