"""A scripted realtime voice session for the phone-call bridge (``dodaios.telephony.call``).

It has the surface a :class:`~dodaios.telephony.call.PhoneCall` uses on every
realtime session class: ``handle_control`` / ``handle_audio_frame`` / ``end`` /
``speak_line`` / ``app_speech`` / ``failed``, and it talks back through the same
``send_binary`` / ``send_json`` callbacks a real session gets. A test plays
the provider's side with :meth:`answer` and :meth:`emit`.

No network, provider, key or audio device is involved.
"""

from __future__ import annotations

from typing import Any

from dodaios.core.protocols import AudioChunk


class FakePhoneSession:
    """One realtime session as the phone bridge sees it; every input is recorded."""

    def __init__(
        self,
        *,
        send_binary: Any,
        send_json: Any,
        call_brief: str = "",
        output_sample_rate: int = 24_000,
        start_error: BaseException | None = None,
        lines_accepted_after: int = 0,
        has_app_voice: bool = True,
    ) -> None:
        self._send_binary = send_binary
        self._send_json = send_json
        self.call_brief = call_brief
        self.output_sample_rate = output_sample_rate
        self.start_error = start_error
        # How many speak_line offers are refused (model busy) before one is taken.
        self.lines_accepted_after = lines_accepted_after
        # Whether the app can say a line itself (``app_speech``).
        self.has_app_voice = has_app_voice
        self.owner_on_line = True
        self.bridge_reads_answers = False
        self.ready_for_report = True
        self.answer_silence_s = 0.02
        self.approval_answers: list[tuple[str, str | None, str]] = []
        self.controls: list[dict[str, Any]] = []
        self.audio_in: list[bytes] = []
        self.line_offers: list[tuple[str, str]] = []
        self.spoken: list[tuple[str, str]] = []
        self.ended_with: str | None = None
        self.failed = False
        self.failure_detail = ""

    async def handle_control(self, message: dict[str, Any]) -> None:
        self.controls.append(message)
        if message.get("type") != "audio_start":
            return
        if self.start_error is not None:
            raise self.start_error
        await self._send_json(
            {
                "type": "audio_ready",
                "input_sample_rate": 16_000,
                "output_sample_rate": self.output_sample_rate,
            }
        )

    async def handle_audio_frame(self, pcm: bytes) -> None:
        self.audio_in.append(pcm)

    async def speak_line(self, text: str, *, kind: str = "announcement") -> bool:
        self.line_offers.append((kind, text))
        if len(self.line_offers) <= self.lines_accepted_after:
            return False
        self.spoken.append((kind, text))
        return True

    async def app_speech(self, text: str, *, language: str = "") -> Any:
        """100 ms of sound for a line the app says itself."""
        if not self.has_app_voice:
            raise RuntimeError("no voice for a fixed line")
        self.spoken.append(("call_decision", text))
        yield AudioChunk(pcm=b"\x00\x10" * 2_400, sample_rate=24_000, timestamp_ns=0)

    async def answer_approval(
        self, approval_id: str, answer: str | None, words: str, *, hung_up: bool = False,
    ) -> None:
        self.approval_answers.append((approval_id, answer, words))

    async def end(self, *, reason: str = "") -> None:
        if self.ended_with is not None:
            return
        self.ended_with = reason
        await self._send_json({"type": "audio_closed"})

    # -- the provider's side -------------------------------------------------

    async def answer(self, pcm: bytes) -> None:
        """The model speaks: PCM16 at ``output_sample_rate`` reaches the bridge."""
        await self._send_binary(pcm)

    async def emit(self, message: dict[str, Any]) -> None:
        """A status message the session sends its surface."""
        await self._send_json(message)


__all__ = ["FakePhoneSession"]
