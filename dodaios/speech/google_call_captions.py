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

import difflib
import re
import time
from typing import Any

from dodaios.core.events import VoiceTranscriptUpdated
from dodaios.core.redact import redact_secrets

_LAYER = "realtime.gemini-live.captions"
_WORD_RE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff]|[^\s\u3400-\u9fff\u3040-\u30ff]+")
#: Empirical punctuation-weighted speech rate at speed=1.0 (measured across
#: real Gemini Live calls, December 2026). Online calibration refines this
#: per call after each cleanly completed utterance.
_DEFAULT_WEIGHT_PER_S = 19.0
_MIN_WEIGHT_PER_S = 13.0
_MAX_WEIGHT_PER_S = 26.0
_SENTENCE_PAUSE_WEIGHT = 6.0
_CLAUSE_PAUSE_WEIGHT = 2.5


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _char_index_from_utf16(text: str, utf16_offset: int) -> int:
    if utf16_offset <= 0:
        return 0
    units = 0
    for idx, ch in enumerate(text):
        units += 2 if ord(ch) > 0xFFFF else 1
        if units >= utf16_offset:
            return idx + 1
    return len(text)


def _strip_leading_ellipsis(text: str) -> tuple[bool, str]:
    clean = " ".join(text.split())
    if clean.startswith("…"):
        return True, clean[1:].lstrip()
    if clean.startswith("..."):
        return True, clean[3:].lstrip()
    return False, clean


def _merge_heard(accumulated: str, incoming: str) -> str:
    """Stitch the client's single-line sliding status-row transcript into a full paragraph.

    The CLI status bar fits ~60 characters of live speech, prefixing overflow
    with ``…`` as the person keeps speaking. Align each new window onto the
    tail of what was already heard so earlier words stay visible and ASR
    self-corrections at the trailing edge are preserved.
    """
    ellipsized, body = _strip_leading_ellipsis(incoming)
    if not body:
        return accumulated
    if not accumulated:
        return body
    if not ellipsized:
        # Before the status row overflows, the client sends the whole live line
        # from word 1. Replace short text outright when it is a direct revision
        # or prefix growth; once accumulated text is long, fall through so a
        # brief mid-paragraph pause never discards earlier sentences.
        if (
            len(accumulated) <= len(body) + 25
            or accumulated[:12].casefold() == body[:12].casefold()
        ):
            return body

    window_start = max(0, len(accumulated) - max(len(body) * 2, 140))
    tail = accumulated[window_start:]
    tail_low = tail.casefold()
    body_low = body.casefold()

    min_prefix = min(len(body_low), 6)
    for k in range(len(body_low), min_prefix - 1, -1):
        pos = tail_low.rfind(body_low[:k])
        if pos != -1 and len(tail) - (pos + k) <= max(35, len(body) // 2):
            return accumulated[: window_start + pos] + body

    matcher = difflib.SequenceMatcher(None, tail_low, body_low, autojunk=False)
    best = max(matcher.get_matching_blocks(), key=lambda block: block.size)
    if best.size >= 8 and best.b <= len(body) // 2:
        splice = max(0, best.a - best.b)
        if best.b > 0 and splice > 0 and not tail[splice - 1].isspace():
            space = tail.rfind(" ", 0, splice)
            if space != -1 and splice - space <= 15:
                splice = space + 1
        prefix = accumulated[: window_start + splice].rstrip()
        return f"{prefix} {body}".strip() if prefix else body

    return f"{accumulated.rstrip()} {body}".strip()


def _combine_said_and_heard(said: str, heard: str) -> str:
    """Combine a committed partial user line with live status-row continuation."""
    if not heard:
        return said
    if not said:
        return heard
    if heard.casefold().startswith(said.casefold()):
        return heard
    if said.casefold().startswith(heard.casefold()):
        return said
    # Try stitching heard onto the end of said (handles ellipsized or overlapping continuations).
    window_start = max(0, len(said) - max(len(heard) * 2, 140))
    tail_low = said[window_start:].casefold()
    heard_low = heard.casefold()
    min_prefix = min(len(heard_low), 8)
    for k in range(len(heard_low), min_prefix - 1, -1):
        pos = tail_low.rfind(heard_low[:k])
        if pos != -1 and len(tail_low) - (pos + k) <= max(35, len(heard) // 2):
            return said[: window_start + pos] + heard
    return f"{said.rstrip()} {heard}".strip()


def _matches_said_tail(body_low: str, said_low: str, *, ellipsized: bool) -> bool:
    """True when ``body_low`` matches the trailing words of ``said_low``."""
    body_words = [w for w in re.findall(r"\w+", body_low) if len(w) >= 2]
    said_words = [w for w in re.findall(r"\w+", said_low) if len(w) >= 2]
    if not body_words or not said_words:
        return False
    if len(body_words) <= len(said_words) and said_words[-len(body_words) :] == body_words:
        return True
    if not ellipsized or len(body_words) < 3:
        return False
    tail_words = set(re.findall(r"\w+", said_low[-max(len(body_low) * 2, 160) :]))
    matched = sum(1 for w in body_words if w in tail_words)
    return matched / len(body_words) >= 0.6


def _heard_is_stale_tail(
    heard: str, said: str, stale_heard: str, *, can_linger: bool = False,
) -> bool:
    """True when ``heard`` is merely the status row lingering from ``said``."""
    clean_heard = " ".join(heard.split())
    if not clean_heard or (stale_heard and clean_heard == stale_heard):
        return True
    ellipsized, body = _strip_leading_ellipsis(clean_heard)
    if not body:
        return True
    said_low = said.casefold()
    body_low = body.casefold()
    if body_low == said_low or (ellipsized and body_low in said_low):
        return True
    if (ellipsized or can_linger) and said_low:
        return _matches_said_tail(body_low, said_low, ellipsized=ellipsized)
    return False


def _word_spans(text: str) -> list[tuple[int, float, float]]:
    """Return ``(char_end, start_weight, end_weight)`` for each word in ``text``."""
    matches = list(_WORD_RE.finditer(text))
    spans: list[tuple[int, float, float]] = []
    acc = 0.0
    last_idx = len(matches) - 1
    for idx, match in enumerate(matches):
        token = match.group()
        start_w = acc
        acc += max(2, len(token))
        if idx < last_idx:
            tail = token[-1]
            if tail in ".!?":
                acc += _SENTENCE_PAUSE_WEIGHT
            elif tail in ",;:":
                acc += _CLAUSE_PAUSE_WEIGHT
        spans.append((match.end(), start_w, acc))
    return spans


def _best_sentence_end(text: str, expected_weight: float) -> int | None:
    """Find the sentence-ending char index in ``text`` closest to ``expected_weight``."""
    spans = _word_spans(text)
    candidates: list[tuple[float, int]] = []
    for end_idx, _start_w, end_w in spans:
        if end_idx < len(text) and text[end_idx - 1] in ".!?":
            candidates.append((abs(end_w - expected_weight), end_idx))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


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
        spans = _word_spans(text[anchor:])
        if not spans:
            return
        budget = seconds * self._rate
        end = 0
        for word_end, start_w, _end_w in spans:
            if start_w > budget:
                break
            end = word_end
        if end <= 0:
            return
        await self._move(_utf16_len(text[: anchor + end]))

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
            total_w = spans[-1][2]
            expected_w = audio_seconds * self._rate
            if total_w > expected_w * 1.45 + 16.0:
                sentence_end = _best_sentence_end(remaining, expected_w)
                if sentence_end is not None:
                    target = anchor + sentence_end
            else:
                observed = total_w / audio_seconds
                clamped = max(_MIN_WEIGHT_PER_S, min(_MAX_WEIGHT_PER_S, observed))
                self._rate = self._rate * 0.6 + clamped * 0.4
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
        self._shown[segment] = (revision, text, start_ms)
        now_ms = (time.time_ns() - self._began_ns) // 1_000_000
        await self._publish(VoiceTranscriptUpdated(
            session_id=self._call_id, segment_id=segment, role=role,  # type: ignore[arg-type]
            text=redact_secrets(text), start_ms=start_ms, end_ms=max(start_ms, now_ms),
            revision=revision, source_layer=_LAYER,
            estimated_spoken_chars=self._cursor if segment == self._tracking else None,
        ))
