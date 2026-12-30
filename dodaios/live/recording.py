"""Archive continuous transcripts without inventing provider turn boundaries."""

from __future__ import annotations

import asyncio

from dodaios.core.events import VoiceSessionEnded, VoiceTurnCompleted


async def archive_turn(session, *, finalized_user_only: bool = False) -> None:
    """Keep one archive row, with separate utterances for background learning."""
    if session._ledger is None or session._bus is None:
        return
    if not getattr(session, "owner_on_line", True):
        # A completed turn is filed as the owner's words: their chat, memory and
        # wishes. Somebody else's stay in the call's own record (its captions).
        return
    fragments = await asyncio.to_thread(session._ledger.transcript, session.session_id)
    text = {
        role: "".join(f["delta"] for f in fragments if f["role"] == role)
        for role in ("user", "assistant")
    }
    if any(text.values()):
        tools = session._tools
        turns = session._transcript.recent_turns(finalized_user_only=finalized_user_only)
        await session._bus.publish(
            VoiceTurnCompleted(
                session_id=session.session_id,
                turn_id=session._archive_turn_id,
                user_text=text["user"],
                jarvis_text=text["assistant"],
                user_lang=session._language,
                jarvis_lang=session._language,
                provider=session.active_provider,
                model=session._active_model,
                tier="realtime",
                learning_turns=tuple(
                    (user, assistant, tools is not None and tools.remembered(segment_id))
                    for segment_id, user, assistant in turns
                ),
            )
        )


async def archive_session(session, reason: str) -> None:
    """One archive group at close; timestamped fragments remain the source of truth."""
    if session._ledger is None or session._bus is None:
        return
    await archive_turn(session, finalized_user_only=True)
    await session._bus.publish(
        VoiceSessionEnded(
            session_id=session.session_id,
            hangup_reason=reason,
            duration_s=session._voice_seconds,
            owner_on_line=getattr(session, "owner_on_line", True),
        )
    )
