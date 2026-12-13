"""Host-owned two-turn voice hang-up state for Google subscription calls."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from dodaios.core.turn_language import resolve_conversation_language
from dodaios.speech.google_call_captions import CallCaptions
from dodaios.speech.hangup import (
    HangupConfirmation,
    hangup_cancelled_reply,
    hangup_confirmation_question,
)

log = logging.getLogger(__name__)


class GoogleCallHangup:
    """Owns hang-up confirmation, prompt delivery and teardown signal for one Google call."""

    def __init__(self, pipe: Any, captions: CallCaptions, language: str) -> None:
        self._pipe = pipe
        self._captions = captions
        self.guard = HangupConfirmation()
        self.event = asyncio.Event()
        self.language = language
        self._last_observed: tuple[int, str] = (-1, "")
        self._armed_request = ""

    def note_armed(self, request_text: str) -> None:
        self._armed_request = " ".join(request_text.split())

    def bind_to(self, target: Any) -> None:
        if not hasattr(target, "bind_hangup"):
            return
        target.bind_hangup(
            hangup=self.guard,
            on_ask_hangup=self.present_prompt,
            on_confirm_hangup=self.confirm,
            on_cancel_hangup=self.present_prompt,
            on_hangup_armed=self.note_armed,
            language=self.language,
        )

    def tool_kwargs(self) -> dict[str, Any]:
        return {
            "hangup": self.guard,
            "on_ask_hangup": self.present_prompt,
            "on_confirm_hangup": self.confirm,
            "on_cancel_hangup": self.present_prompt,
            "on_hangup_armed": self.note_armed,
        }

    async def present_prompt(self, text: str, *, turn_index: int | None = None) -> None:
        index = turn_index if turn_index is not None else max(0, len(self._captions._said) - 1)
        await self._captions.show_assistant(index, text)
        speaker = getattr(self._pipe, "_speak_hangup_prompt", None)
        if callable(speaker):
            try:
                await speaker(text, self.language)
            except Exception:  # broad-except: spoken prompt is optional, caption already shown
                log.warning("Google call hang-up prompt speech failed", exc_info=True)

    async def confirm(self) -> None:
        self.event.set()

    def _pin(self) -> str:
        pin = getattr(getattr(self._pipe, "_brain", None), "reply_language", None)
        if pin is None:
            pin = getattr(getattr(self._pipe._config, "brain", None), "reply_language", None)
        return str(pin or "auto")

    def _update_language(self, clean_line: str) -> None:
        resolved = resolve_conversation_language(
            self._pin(), None, clean_line, conversation_language=self.language,
        )
        if resolved != "unknown":
            self.language = resolved

    async def observe_words(
        self, heard: str, line: str, answer: str, *, desk: Any,
    ) -> None:
        """Process one caption update from the Google client with host hang-up control."""
        # A repaint of the same answer must not first simulate an empty
        # answer: that would open a new user turn on every streamed token.
        if self._same_answer(line, answer):
            if desk is None or not desk._suppress_answer:
                await self._captions.show(
                    heard, line, answer, timed=desk is not None and desk.carries,
                )
            return
        timed = desk is not None and desk.carries
        clean_line = " ".join(line.split())
        has_answer = bool(" ".join(answer.split()))
        if not clean_line:
            await self._captions.show(heard, line, answer, timed=timed)
            return
        turn_index = await self._captions.observe_user(heard, line, has_answer=has_answer)
        if (turn_index, clean_line) == self._last_observed:
            if has_answer and not (desk is not None and desk._suppress_answer):
                await self._captions.show_answer(turn_index, answer, timed=timed)
            if heard and self._captions._answered:
                await self._captions.show_heard(heard, said=clean_line)
            return
        self._last_observed = (turn_index, clean_line)
        if desk is not None:
            desk.unsuppress_answer()
        if not self.language:
            self._update_language(clean_line)
        if self._is_same_armed_request(clean_line):
            if has_answer:
                await self._captions.show_answer(turn_index, answer, timed=timed)
            if heard and self._captions._answered:
                await self._captions.show_heard(heard, said=clean_line)
            return
        turn_key = f"google-turn:{turn_index}"
        decision = self.guard.observe(clean_line, turn_key)
        if await self._apply_decision(decision, clean_line, turn_index, turn_key, desk=desk):
            return
        self._armed_request = ""
        self._update_language(clean_line)
        if has_answer:
            await self._captions.show_answer(turn_index, answer, timed=timed)
        if heard and self._captions._answered:
            await self._captions.show_heard(heard, said=clean_line)

    def _same_answer(self, line: str, answer: str) -> bool:
        return bool(
            answer.strip() and self._captions._answered and self._captions._said
            and self._last_observed == (len(self._captions._said) - 1, " ".join(line.split()))
        )

    def _is_same_armed_request(self, clean_line: str) -> bool:
        return (
            self.guard.is_pending
            and bool(self._armed_request)
            and clean_line.casefold() == self._armed_request.casefold()
        )

    async def _apply_decision(
        self, decision: str, clean_line: str, turn_index: int, turn_key: str, *, desk: Any,
    ) -> bool:
        if decision == "confirmed":
            self._armed_request = ""
            await self.confirm()
            return True
        if decision == "request":
            self._armed_request = clean_line
            if desk is not None:
                await desk.suppress_answer()
            await self.present_prompt(
                hangup_confirmation_question(self.language), turn_index=turn_index,
            )
            self.guard.arm(turn_key)
            return True
        if decision == "cancelled":
            self._armed_request = ""
            if desk is not None:
                await desk.suppress_answer()
            await self.present_prompt(
                hangup_cancelled_reply(self.language), turn_index=turn_index,
            )
            return True
        return False
