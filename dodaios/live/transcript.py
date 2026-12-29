"""Continuous caption projection; display boundaries never control model turns."""

import logging
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Literal
from uuid import UUID

from dodaios.core.events import VoiceTranscriptUpdated
from dodaios.core.redact import redact_secrets
from dodaios.core.speech_sync import merge_live_user_transcript


class LiveTranscript:
    """Retain each speaker's segment independently, including overlapping speech."""

    def __init__(self) -> None:
        self._current: dict[str, VoiceTranscriptUpdated] = {}
        self._recent: dict[str, list[VoiceTranscriptUpdated]] = {"user": [], "assistant": []}
        self._finished: set[str] = set()
        self._final_user_segments: set[str] = set()
        self._order_counter = 0
        self._segment_order: dict[str, int] = {}
        #: Called whenever the model's own words arrive.
        self.on_assistant: Callable[[], None] | None = None

    def finish(self, role: str) -> None:
        self._finished.add(role)
        if role == "user" and (caption := self._current.get(role)) is not None:
            self._final_user_segments.add(caption.segment_id)

    def recent_turns(self, *, finalized_user_only: bool = False) -> list[tuple[str, str, str]]:
        """Recent utterances paired with the replies that followed them."""
        segments = sorted(
            (*self._recent["user"], *self._recent["assistant"]),
            key=lambda item: (
                item.start_ms,
                item.timestamp_ns,
                self._segment_order.get(item.segment_id, 0),
            ),
        )
        turns: list[tuple[str, str, str]] = []
        for segment in segments:
            text = segment.text.strip()
            if not text:
                continue
            if segment.role == "user":
                if finalized_user_only and not self._is_final_user_segment(segment.segment_id):
                    continue
                turns.append((segment.segment_id, text, ""))
            elif turns:
                segment_id, user, answer = turns[-1]
                turns[-1] = (segment_id, user, f"{answer} {text}".strip())
        return turns

    def _is_final_user_segment(self, segment_id: str) -> bool:
        # A line the person sent with the call's composer already has its boundary.
        return segment_id in self._final_user_segments or segment_id.startswith("typed-")

    def _resolve_target(
        self, role: Literal["user", "assistant"], start_ms: int,
    ) -> tuple[VoiceTranscriptUpdated | None, bool]:
        old = self._current.get(role)
        late = old is not None and start_ms < old.start_ms
        if not late:
            return old, False
        matched = next(
            (
                item
                for item in reversed(self._recent[role])
                if item.start_ms <= start_ms <= item.end_ms + 1500
            ),
            None,
        )
        return matched, True

    def _opens_new_segment(
        self,
        *,
        role: Literal["user", "assistant"],
        old: VoiceTranscriptUpdated | None,
        late: bool,
        event_id: str,
        start_ms: int,
        text: str,
        snapshot: bool,
    ) -> bool:
        if old is None:
            return True
        same_segment = bool(event_id) and old.segment_id == event_id
        if same_segment:
            return not snapshot and len(old.text) + len(text) > 32000
        if not late and role in self._finished:
            return True
        other = self._current.get("assistant" if role == "user" else "user")
        if other is not None and old.end_ms <= other.start_ms <= start_ms:
            return True
        if role == "user" and snapshot and not late:
            return False
        if start_ms - old.end_ms > 1500:
            return True
        return not snapshot and len(old.text) + len(text) > 32000

    def feed(
        self,
        *,
        session_id: str,
        trace_id: UUID,
        event_id: str,
        role: Literal["user", "assistant"],
        text: str,
        start_ms: int,
        end_ms: int,
        snapshot: bool = False,
        attachments: tuple[dict, ...] = (),
    ) -> VoiceTranscriptUpdated:
        if role == "assistant" and self.on_assistant is not None:
            self.on_assistant()
        old, late = self._resolve_target(role, start_ms)
        new = self._opens_new_segment(
            role=role,
            old=old,
            late=late,
            event_id=event_id,
            start_ms=start_ms,
            text=text,
            snapshot=snapshot,
        )
        if not late:
            self._finished.discard(role)
        if new:
            result = VoiceTranscriptUpdated(
                session_id=session_id,
                segment_id=event_id,
                role=role,
                text=redact_secrets(text),
                start_ms=start_ms,
                end_ms=end_ms,
                trace_id=trace_id,
                source_layer="live.transcript",
                attachments=attachments,
            )
        else:
            assert old is not None
            merged = (
                merge_live_user_transcript(old.text, text)
                if snapshot and role == "user"
                else (text if snapshot else old.text + text)
            )
            result = replace(
                old,
                text=redact_secrets(merged),
                end_ms=max(old.end_ms, end_ms),
                revision=old.revision + 1,
                timestamp_ns=time.time_ns(),
                attachments=attachments or old.attachments,
            )
        self._keep_recent(role, old if not new else None, result)
        if not late:
            self._current[role] = result
        return result

    def _keep_recent(
        self, role: str, old: VoiceTranscriptUpdated | None, updated: VoiceTranscriptUpdated,
    ) -> None:
        recent = self._recent[role]
        if old is not None:
            recent[recent.index(old)] = updated
            return
        self._order_counter += 1
        self._segment_order[updated.segment_id] = self._order_counter
        recent.append(updated)
        if len(recent) > 64:
            evicted = recent.pop(0).segment_id
            self._final_user_segments.discard(evicted)
            self._segment_order.pop(evicted, None)


def read_legacy_transcript(path: Path, session_id: str) -> list[VoiceTranscriptUpdated]:
    """Recover pre-fix conversations from existing fragments without rewriting data."""
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute(
                "SELECT event_id,role,delta,start_ms,end_ms FROM live_transcripts "
                "WHERE session_id=? ORDER BY start_ms,rowid",
                (session_id,),
            ).fetchall()
    except sqlite3.Error:
        logging.getLogger(__name__).debug("Legacy Live captions unavailable", exc_info=True)
        return []
    projector = LiveTranscript()
    segments = {}
    from uuid import uuid4

    trace = uuid4()
    for event_id, role, text, start, end in rows:
        if role not in {"user", "assistant"}:
            continue
        caption = projector.feed(
            session_id=session_id,
            trace_id=trace,
            event_id=event_id,
            role=role,
            text=text,
            start_ms=start,
            end_ms=end,
        )
        segments[caption.segment_id] = caption
    return sorted(segments.values(), key=lambda item: item.start_ms)
