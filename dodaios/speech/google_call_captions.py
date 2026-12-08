"""What a Google subscription call says, shown while it is being said.

The client gives its record of the call only when its voice chat has stopped,
so the call's panel showed nothing but "Listening..." (December 2026). It does
draw both sides on its own screen as they happen: the person's words in its
status row while they speak and as a line of their own once understood, and
the answer as it is generated, ahead of the voice. Those are passed on as the
call's captions, like every other live call's.

When the call is over, the client's own record replaces them: what the chat
keeps of the call is exactly what the client wrote down.
"""

from __future__ import annotations

import re
import time
from typing import Any

from dodaios.core.events import VoiceTranscriptUpdated
from dodaios.core.redact import redact_secrets

_LAYER = "realtime.gemini-live.captions"


class CallCaptions:
    """The captions of one call, one segment per side and turn."""

    def __init__(self, publish: Any, call_id: str) -> None:
        self._publish = publish
        self._call_id = call_id
        self._began_ns = time.time_ns()
        #: The person's understood lines, in order: one per turn.
        self._said: list[str] = []
        #: The last turn's answer has begun: a line after it is a new turn.
        self._answered = False
        self._tracking = ""
        self._cursor: int | None = None
        #: segment id -> (revision, text, start_ms)
        self._shown: dict[str, tuple[int, str, int]] = {}

    async def show(self, heard: str, said: str, answer: str, *, timed: bool = False) -> None:
        """What the client draws now: words being heard, the last line, its answer."""
        if said:
            if not self._said or (self._answered and (said != self._said[-1] or not answer)):
                self._tracking = ""
                self._cursor = None
                self._said.append(said)
                self._answered = False
            else:
                # The client extends the line while the person goes on
                # ("What's up?", then "What's up? Okay."): the same turn.
                self._said[-1] = said
            turn = len(self._said) - 1
            await self._caption(turn, "user", said)
            if answer:
                if timed and not self._answered:
                    self._tracking = f"{self._call_id}:a{turn}"
                    self._cursor = 0
                self._answered = True
                await self._caption(turn, "assistant", answer)
        if heard and heard != said and (not self._said or self._answered):
            # Speaking again after an answer: the next turn's line, until the
            # client has it.
            self._tracking = ""
            await self._caption(len(self._said), "user", heard)

    async def show_assistant(self, turn: int, text: str) -> None:
        """Record a host-owned assistant prompt (such as hang-up confirmation) for ``turn``."""
        self._answered = True
        await self._caption(turn, "assistant", text)

    async def advance(self, seconds: float) -> None:
        """Estimate word boundaries from device-written audio; Google supplies no alignment."""
        known = self._shown.get(self._tracking)
        if known is None or seconds <= 0:
            return
        text = redact_secrets(known[1])
        words = re.finditer(r"[\u3400-\u9fff\u3040-\u30ff]|[^\s\u3400-\u9fff\u3040-\u30ff]+", text)
        weight = 0
        end = 0
        for word in words:
            weight += max(2, len(word.group()))
            if weight > seconds * 14 or word.end() == len(text):
                break
            end = word.end()
        await self._move(len(text[:end].encode("utf-16-le")) // 2)

    async def complete(self) -> None:
        known = self._shown.get(self._tracking)
        if known is not None:
            await self._move(len(redact_secrets(known[1]).encode("utf-16-le")) // 2)

    async def _move(self, cursor: int) -> None:
        if self._cursor is not None and cursor > self._cursor:
            revision, text, start = self._shown[self._tracking]
            self._cursor = cursor
            await self._emit(self._tracking, "assistant", text, start, revision + 1)

    async def settle(self, turns: tuple[Any, ...]) -> None:
        """Replace the captions with what the client wrote down, turn by turn."""
        floor = -1
        for index, turn in enumerate(turns):
            # In the order the client wrote them down, also where its times tie.
            start = self._ms(getattr(turn, "started_ns", 0))
            if start is None:
                known = self._shown.get(f"{self._call_id}:u{index}")
                start = known[2] if known is not None else floor + 1
            start = max(start, floor + 1)
            await self._caption(index, "user", str(getattr(turn, "user", "") or ""), start)
            await self._caption(index, "assistant", str(getattr(turn, "voice", "") or ""),
                                start + 1)
            floor = start + 1
        # Lines the screen showed as turns of their own that the record does
        # not have: emptied, so the chat keeps only what was written down.
        for segment, (revision, text, start_ms) in list(self._shown.items()):
            if int(segment.rsplit(":", 1)[1][1:]) >= len(turns) and text:
                await self._emit(segment, "user" if segment.rsplit(":", 1)[1][0] == "u"
                                 else "assistant", "", start_ms, revision + 1)

    def fallback_turns(self) -> tuple[Any, ...]:
        """Reconstruct spoken turns seen on screen when the client gave no record."""
        from types import SimpleNamespace

        by_turn: dict[int, dict[str, Any]] = {}
        for segment, (_revision, text, start_ms) in self._shown.items():
            clean = str(text or "").strip()
            if not clean:
                continue
            tag = segment.rsplit(":", 1)[1]
            role = tag[0]
            if not tag[1:].isdigit():
                continue
            index = int(tag[1:])
            row = by_turn.setdefault(
                index,
                {"user": "", "voice": "", "started_ns": self._began_ns + start_ms * 1_000_000},
            )
            if role == "u":
                row["user"] = clean
            elif role == "a":
                row["voice"] = clean
        return tuple(
            SimpleNamespace(
                user=row["user"],
                voice=row["voice"],
                started_ns=row["started_ns"],
                ended_ns=0,
            )
            for _idx, row in sorted(by_turn.items())
            if row["user"] or row["voice"]
        )

    def _ms(self, at_ns: int) -> int | None:
        return max(0, (at_ns - self._began_ns) // 1_000_000) if at_ns else None

    async def _caption(
        self, turn: int, role: str, text: str, start_ms: int | None = None,
    ) -> None:
        text = " ".join(text.split())
        segment = f"{self._call_id}:{'u' if role == 'user' else 'a'}{turn}"
        known = self._shown.get(segment)
        if not text or (known is not None and known[1] == text
                        and (start_ms is None or known[2] == start_ms)):
            return
        now_ms = (time.time_ns() - self._began_ns) // 1_000_000
        if start_ms is None:
            # A turn's answer follows its line on the call's own clock.
            start_ms = known[2] if known is not None else now_ms
        revision = known[0] + 1 if known is not None else 1
        await self._emit(segment, role, text, start_ms, revision)

    async def _emit(
        self, segment: str, role: str, text: str, start_ms: int, revision: int,
    ) -> None:
        self._shown[segment] = (revision, text, start_ms)
        now_ms = (time.time_ns() - self._began_ns) // 1_000_000
        await self._publish(VoiceTranscriptUpdated(
            session_id=self._call_id, segment_id=segment, role=role,  # type: ignore[arg-type]
            text=redact_secrets(text), start_ms=start_ms, end_ms=max(start_ms, now_ms),
            revision=revision, source_layer=_LAYER,
            estimated_spoken_chars=self._cursor if segment == self._tracking else None,
        ))
