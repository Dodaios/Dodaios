"""What a Google subscription call says, shown while it is being said.

The client gives its record of the call only when its voice chat has stopped,
so the call's panel showed nothing but "Listening..." (December 2026). It does
draw both sides on its own screen as they happen: the person's words in its
status row while they speak and as a line of their own once understood, and
the answer as it is generated, ahead of the voice. Those are passed on as the
call's captions, like every other live call's.

When the call is over, the client's own record replaces them. Display and
archive apply the same local spelling rules to the person's words.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from dodaios.core.events import VoiceTranscriptUpdated
from dodaios.core.redact import redact_secrets
from dodaios.core.speech_sync import (
    DEFAULT_WEIGHT_PER_S as _DEFAULT_WEIGHT_PER_S,
)
from dodaios.core.speech_sync import (
    best_sentence_end as _best_sentence_end,
)
from dodaios.core.speech_sync import (
    calibrate_rate as _calibrate_rate,
)
from dodaios.core.speech_sync import (
    char_index_from_utf16 as _char_index_from_utf16,
)
from dodaios.core.speech_sync import (
    combine_said_and_heard as _combine_said_and_heard,
)
from dodaios.core.speech_sync import (
    heard_is_stale_tail as _heard_is_stale_tail,
)
from dodaios.core.speech_sync import (
    merge_heard as _merge_heard,
)
from dodaios.core.speech_sync import (
    spoken_utf16_for_elapsed as _spoken_utf16_for_elapsed,
)
from dodaios.core.speech_sync import (
    utf16_len as _utf16_len,
)
from dodaios.core.speech_sync import (
    word_spans as _word_spans,
)

_LAYER = "realtime.gemini-live.captions"


class CallCaptions:
    """The captions of one call, one segment per side and turn."""

    def __init__(self, publish: Any, call_id: str) -> None:
        self._publish = publish
        self._call_id = call_id
        self._subtitle_observer: Any = None
        self._began_ns = time.time_ns()
        #: The person's understood lines, in order: one per turn.
        self._said: list[str] = []
        #: The last turn's answer has begun: a line after it is a new turn.
        self._answered = False
        self._tracking = ""
        self._cursor: int | None = None
        #: Character index (Python str) in the tracked answer where the active
        #: audio utterance began. Keeps multi-utterance turns advancing smoothly
        #: when ``played_seconds`` resets to 0 for each new spoken piece.
        self._utterance_anchor = 0
        self._utterance_id: int | None = None
        #: Adaptive speaking-rate estimate (punctuation-weighted chars/sec at 1x).
        self._rate = _DEFAULT_WEIGHT_PER_S
        #: Stitched live status-row transcript for the person's active speech.
        self._heard_buf = ""
        #: Raw status-row string observed when the previous turn committed, so a
        #: lingering ellipsized tail does not open a spurious next turn.
        self._stale_heard = ""
        #: True from when a turn's line/answer settles until ``heard`` clears.
        self._can_linger_heard = False
        #: segment id -> (revision, text, start_ms)
        self._shown: dict[str, tuple[int, str, int]] = {}
        #: segment id -> latest end_ms observed for that segment
        self._last_ms: dict[str, int] = {}
        self._previous_user: tuple[str, str] = ("", "")
        self._stable: dict[str, str] = {}

    def set_subtitle_observer(self, observer: Any) -> None:
        """Receive each published caption for optional display translation."""
        self._subtitle_observer = observer

    def attach_display_translation(
        self,
        role: Literal["user", "assistant"],
        segment: str,
        display_text: str,
        display_language: str,
    ) -> VoiceTranscriptUpdated | None:
        """Attach a translated caption inside this producer's revision sequence."""
        known = self._shown.get(segment)
        if known is None:
            return None
        revision, text, start_ms = known
        visible = self._user_display(segment, text) if role == "user" else text
        revision += 1
        self._shown[segment] = (revision, text, start_ms)
        now_ms = (time.time_ns() - self._began_ns) // 1_000_000
        end_ms = max(start_ms, now_ms)
        self._last_ms[segment] = end_ms
        return VoiceTranscriptUpdated(
            session_id=self._call_id, segment_id=segment, role=role,
            text=redact_secrets(visible), start_ms=start_ms, end_ms=end_ms,
            revision=revision, source_layer=_LAYER,
            estimated_spoken_chars=self._cursor if segment == self._tracking else None,
            display_text=redact_secrets(display_text), display_language=display_language,
        )

    async def observe_user(
        self, heard: str, said: str, *, has_answer: bool = False,
    ) -> int:
        """Update the person's caption for this tick without splitting an active answer.

        Returns the active user turn index (0-based). Callers that need to run
        host-owned hang-up checks before revealing ``answer`` call this first,
        then conditionally call :meth:`show_answer` and :meth:`show_heard`.
        """
        clean_said = " ".join(said.split())
        if not clean_said:
            if heard:
                await self.show_heard(heard, said="")
            return max(0, len(self._said) - 1)
        new_turn = (
            not self._said
            or (self._answered and (clean_said != self._said[-1] or not has_answer))
        )
        if not heard:
            self._stale_heard = ""
            self._can_linger_heard = False
        if new_turn:
            self._tracking = ""
            self._cursor = None
            self._utterance_anchor = 0
            self._utterance_id = None
            self._said.append(clean_said)
            self._answered = False
            self._heard_buf = ""
            self._stale_heard = " ".join(heard.split()) if heard else ""
            self._can_linger_heard = bool(heard)
        elif not self._answered:
            # The client extends the line while the person goes on
            # ("What's up?", then "What's up? Okay."): the same turn.
            if clean_said != self._said[-1] and heard:
                self._can_linger_heard = True
            self._said[-1] = clean_said
        turn = len(self._said) - 1
        display_user = clean_said
        if not self._answered and heard:
            if not _heard_is_stale_tail(
                heard, clean_said, self._stale_heard, can_linger=self._can_linger_heard,
            ):
                self._can_linger_heard = False
                self._heard_buf = _merge_heard(self._heard_buf, heard)
                display_user = _combine_said_and_heard(clean_said, self._heard_buf)
        elif not self._answered:
            self._heard_buf = ""
        await self._caption(turn, "user", display_user)
        return turn

    async def show_answer(self, turn: int, answer: str, *, timed: bool = False) -> None:
        """Show or extend the assistant's answer for ``turn``."""
        clean_answer = " ".join(answer.split())
        if not clean_answer:
            return
        if timed and not self._answered:
            self._tracking = f"{self._call_id}:a{turn}"
            self._cursor = 0
            self._utterance_anchor = 0
            self._utterance_id = None
        self._answered = True
        await self._caption(turn, "assistant", clean_answer)

    async def show_heard(self, heard: str, *, said: str = "") -> None:
        """Show live speech from the client's status row, stitched across ``…`` windows."""
        clean_heard = " ".join(heard.split())
        if not clean_heard:
            return
        clean_said = " ".join(said.split())
        if self._said and not self._answered:
            # Continuing the current uncommitted user turn (handled in observe_user too).
            if _heard_is_stale_tail(
                clean_heard, self._said[-1], self._stale_heard,
                can_linger=self._can_linger_heard,
            ):
                return
            self._can_linger_heard = False
            self._heard_buf = _merge_heard(self._heard_buf, clean_heard)
            combined = _combine_said_and_heard(self._said[-1], self._heard_buf)
            await self._caption(len(self._said) - 1, "user", combined)
            return
        if self._said and _heard_is_stale_tail(
            clean_heard, clean_said or self._said[-1], self._stale_heard,
            can_linger=self._can_linger_heard,
        ):
            return
        # Speaking again after an answer (or before the first committed line):
        # the next turn's live caption, stitched across sliding status-row frames.
        self._tracking = ""
        self._stale_heard = ""
        self._can_linger_heard = False
        self._heard_buf = _merge_heard(self._heard_buf, clean_heard)
        await self._caption(len(self._said), "user", self._heard_buf)

    async def show(self, heard: str, said: str, answer: str, *, timed: bool = False) -> None:
        """What the client draws now: words being heard, the last line, its answer."""
        has_answer = bool(" ".join(answer.split()))
        if " ".join(said.split()):
            turn = await self.observe_user(heard, said, has_answer=has_answer)
            if has_answer:
                await self.show_answer(turn, answer, timed=timed)
            if heard and self._answered:
                await self.show_heard(heard, said=said)
        elif heard:
            await self.show_heard(heard, said="")

    async def show_assistant(self, turn: int, text: str) -> None:
        """Record a host-owned assistant prompt (such as hang-up confirmation) for ``turn``."""
        self._answered = True
        await self._caption(turn, "assistant", text)

    async def advance(self, seconds: float, *, utterance_id: int | None = None) -> None:
        """Estimate word boundaries from device-played audio; Google supplies no alignment."""
        known = self._shown.get(self._tracking)
        if known is None or seconds <= 0:
            return
        text = redact_secrets(known[1])
        if (
            utterance_id is not None
            and self._utterance_id is not None
            and utterance_id != self._utterance_id
        ):
            self._utterance_anchor = max(
                self._utterance_anchor,
                _char_index_from_utf16(text, self._cursor or 0),
            )
        if utterance_id is not None:
            self._utterance_id = utterance_id
        anchor = min(self._utterance_anchor, len(text))
        next_cursor = _spoken_utf16_for_elapsed(
            text, seconds, rate=self._rate, anchor=anchor, current_utf16=self._cursor or 0,
        )
        await self._move(next_cursor)

    async def complete(self, audio_seconds: float | None = None) -> None:
        """Finish highlighting the utterance that just drained on the speaker."""
        known = self._shown.get(self._tracking)
        if known is None:
            return
        text = redact_secrets(known[1])
        anchor = min(self._utterance_anchor, len(text))
        remaining = text[anchor:]
        spans = _word_spans(remaining)
        target = len(text)
        if audio_seconds is not None and audio_seconds > 0.25 and spans:
            total_w = spans[-1][3]
            expected_w = audio_seconds * self._rate
            if total_w > expected_w * 1.45 + 16.0:
                sentence_end = _best_sentence_end(remaining, expected_w)
                if sentence_end is not None:
                    target = anchor + sentence_end
            else:
                self._rate = _calibrate_rate(self._rate, total_w, audio_seconds)
        await self._move(_utf16_len(text[:target]))
        self._utterance_anchor = target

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
            end_ms = self._last_ms.get(segment, start_ms)
            row = by_turn.setdefault(
                index,
                {
                    "user": "",
                    "voice": "",
                    "started_ns": self._began_ns + start_ms * 1_000_000,
                    "ended_ns": self._began_ns + end_ms * 1_000_000,
                },
            )
            seg_end_ns = self._began_ns + end_ms * 1_000_000
            if seg_end_ns > row["ended_ns"]:
                row["ended_ns"] = seg_end_ns
            if role == "u":
                row["user"] = clean
                row["started_ns"] = min(row["started_ns"], self._began_ns + start_ms * 1_000_000)
            elif role == "a":
                row["voice"] = clean
        return tuple(
            SimpleNamespace(
                user=row["user"],
                voice=row["voice"],
                started_ns=row["started_ns"],
                ended_ns=max(row["started_ns"], row["ended_ns"]),
            )
            for _idx, row in sorted(by_turn.items())
            if row["user"] or row["voice"]
        )

    def _ms(self, at_ns: int) -> int | None:
        return max(0, (at_ns - self._began_ns) // 1_000_000) if at_ns else None

    def archived_words(self, turn: int, raw: str) -> str:
        """Only reuse a revision when the client's own record agrees with it."""
        from dodaios.speech.live_words import user_words

        key = f"{self._call_id}:u{turn}"
        shown = self._shown.get(key)
        if shown and shown[1] == " ".join(raw.split()):
            raw = self._stable.get(key, raw)
        return user_words(raw)

    def _user_display(self, segment: str, raw: str) -> str:
        from dodaios.speech.live_words import stable_spelling, user_words

        last = self._shown.get(segment)
        if last is None or raw != last[1]:
            key, older = self._previous_user
            previous = last[1] if last else ""
            self._previous_user = segment, previous
            self._stable.pop(segment, None)
            if segment == key and raw:
                supported = stable_spelling(older, previous, raw)
                if supported != raw:
                    self._stable[segment] = supported
        return user_words(self._stable.get(segment, raw))

    async def _caption(
        self, turn: int, role: str, text: str, start_ms: int | None = None,
    ) -> None:
        text = " ".join(text.split())
        segment = f"{self._call_id}:{'u' if role == 'user' else 'a'}{turn}"
        known = self._shown.get(segment)
        if not text or (known is not None and known[1] == text
                        and (start_ms is None or known[2] == start_ms)):
            return
        if segment == self._tracking and self._cursor is not None:
            self._cursor = min(self._cursor, _utf16_len(redact_secrets(text)))
        now_ms = (time.time_ns() - self._began_ns) // 1_000_000
        if start_ms is None:
            # A turn's answer follows its line on the call's own clock.
            start_ms = known[2] if known is not None else now_ms
        revision = known[0] + 1 if known is not None else 1
        await self._emit(segment, role, text, start_ms, revision)

    async def _emit(
        self, segment: str, role: str, text: str, start_ms: int, revision: int,
    ) -> None:
        # Preserve provider text for comparison, fallback and hang-up control.
        visible = self._user_display(segment, text) if role == "user" else text
        self._shown[segment] = (revision, text, start_ms)
        now_ms = (time.time_ns() - self._began_ns) // 1_000_000
        end_ms = max(start_ms, now_ms)
        self._last_ms[segment] = end_ms
        event = VoiceTranscriptUpdated(
            session_id=self._call_id, segment_id=segment, role=role,  # type: ignore[arg-type]
            text=redact_secrets(visible), start_ms=start_ms, end_ms=end_ms,
            revision=revision, source_layer=_LAYER,
            estimated_spoken_chars=self._cursor if segment == self._tracking else None,
        )
        await self._publish(event)
        if self._subtitle_observer is not None:
            self._subtitle_observer(event)
