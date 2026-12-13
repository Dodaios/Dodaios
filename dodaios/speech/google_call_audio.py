"""A call on the Google subscription, heard and played by the app's own devices.

Google's client used to record and play by itself. It always takes the
computer's default input, and what it recorded there did not always reach
Google as words: on a Mac with a headset in the jack every call saw speech
start and end and never one sentence, while the same microphone worked for
dictation and for every other call (December 2026). Nothing in the client
chooses another input or says what went wrong.

So the call takes the microphone the person chose in this app and plays on the
app's own speaker, exactly like the other live calls, and hands both to the
client over its microphone-server protocol (``dodaios.live.client_audio``).
Mute, speaker mute and volume then work where they work everywhere else, and
nothing is typed into the client for them. A client that does not take the
app's audio keeps its own devices (``release``).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

#: The client's voice arrives at this rate unless it says otherwise.
_VOICE_RATE = 24_000
#: A room still carries the voice for a moment after its last sample.
_ECHO_TAIL_S = 0.25
#: What the person says before the client hears them is kept, up to this long.
_BACKLOG_S = 12.0
#: Kept words reach the client this many times faster than they were said.
#: Four times was understood whole and answered in full (measured in December
#: 2026 with the real client).
_CATCH_UP = 4


class CallAudio:
    """One call's microphone and speaker, on the app's own devices."""

    def __init__(self, pipe: Any, *, interruptions: bool, server: Any = None) -> None:
        from dodaios.live.client_audio import ClientAudio

        self.pipe = pipe
        #: Whether the person may talk over the answer (their choice for calls).
        self.interruptions = interruptions
        if server is None:
            server = ClientAudio(self._play, self._finish, self._clear)
        else:
            # The address of a client that was started before this call.
            server.rebind(self._play, self._finish, self._clear)
        self.server = server
        #: The client hears the person: set while the line is open.
        self.open = False
        #: A dictation beside the call has the microphone.
        self.held = False
        #: Set when the microphone ended although the call still runs.
        self.lost = asyncio.Event()
        self._playback: Any = None
        self._rate = _VOICE_RATE
        self._pump: asyncio.Task[None] | None = None
        self._stopped = False
        self._talking = False
        #: Suppress the client's spoken reply for a turn taken over by host hang-up control.
        self._suppress_answer = False
        #: The voice began to speak before the line was open; see ``_play``.
        self._unheard = False
        self._quiet_until = 0.0
        self._speaker_warned = False
        #: What the call carried, for the one log line that tells a deaf
        #: microphone from words Google did not understand.
        self._heard_bytes = 0
        self._loudest = 0
        self._played_bytes = 0
        self._unheard_bytes = 0
        self._utterance_audio_s = 0.0
        #: Exact audio duration of the most recently drained utterance, in seconds.
        self.last_utterance_seconds = 0.0
        #: Monotonic counter bumped whenever a new spoken utterance starts playing.
        self.utterance_id = 0
        #: What the person said while the call already showed "listening" but
        #: the client did not hear yet (see ``keep_words``).
        self._backlog = bytearray()
        self._keeping_from = float("inf")
        #: Sets the call's turn from what is really played: "speaking" with the
        #: first piece of an answer, "listening" once it has been heard. The
        #: client's own status row says so half a second early or late, and the
        #: Dodaios Bar flickered between its looks (December 2026).
        self.turn: Callable[[str], Awaitable[None]] | None = None
        #: The person's level on the Dodaios Bar comes from what reaches the
        #: client only: the call's own voice in the microphone moved it too.
        self.completed: Callable[[], Awaitable[None]] | None = None
        self._meter = f"google-call-{id(self)}"

    async def start(self) -> str:
        """Open the microphone and the address the client connects to."""
        from dodaios.realtime.desktop import DesktopRealtimePlayback

        self._playback = DesktopRealtimePlayback(self.pipe._player, sample_rate=self._rate)
        address = self.server.address or await self.server.start()
        from dodaios.audio import mic_level

        mic_level.claim_external(self._meter)
        self._pump = asyncio.create_task(self._record(), name="google-call-microphone")
        self._pump.add_done_callback(self._recorded)
        return address

    async def renew(self) -> str:
        """A fresh address for a fresh client; the one held ready gave up."""
        from dodaios.live.client_audio import ClientAudio

        old, self.server = self.server, ClientAudio(self._play, self._finish, self._clear)
        await old.close()
        return await self.server.start()

    def keep_words(self, after_s: float = 0.0) -> None:
        """Keep what the person says from ``after_s`` on, until the client hears.

        A client held ready shows the call open at once, while its voice still
        takes three to four seconds to start. The person may speak straight
        away: their words reach the client when it hears, faster than they were
        said. ``after_s`` skips the listening cue's own sound.
        """
        self._keeping_from = time.monotonic() + max(0.0, after_s)

    @property
    def talking(self) -> bool:
        """Whether an answer is being played right now."""
        return self._talking

    @property
    def carries(self) -> bool:
        """Whether the app's devices carry the open call (not given back)."""
        return self.open and not self._stopped

    def release(self) -> None:
        """Give the devices back: this client records and plays by itself."""
        from dodaios.audio import mic_level

        mic_level.release_external(self._meter)
        self.open = False
        self._stopped = True
        if self._pump is not None:
            self._pump.cancel()

    async def stop(self) -> None:
        """Silence at once and close the microphone; the call is over."""
        from dodaios.live.client_audio import MIC_RATE

        if self._pump is not None and (self._heard_bytes or self._played_bytes):
            log.info(
                "Google call: %.0f s of microphone handed to the client (loudest sample "
                "%d of 32767), %.0f s of its voice played, %.0f s of greeting not played",
                self._heard_bytes / (2 * MIC_RATE), self._loudest,
                self._played_bytes / (2 * self._rate),
                self._unheard_bytes / (2 * self._rate),
            )
        self.release()
        pump, self._pump = self._pump, None
        if pump is not None:
            await asyncio.gather(pump, return_exceptions=True)
        playback, self._playback = self._playback, None
        if playback is not None:
            self._speaker_warned = False
            await self._on_speaker(playback.close)

    async def _record(self) -> None:
        from dodaios.live.client_audio import MIC_RATE

        pipe = self.pipe
        most = int(_BACKLOG_S * MIC_RATE) * 2
        # A capture of this call's own: the stream the wake word listened on was
        # released for the call, and a client that records by itself needs the
        # device free again (``release``).
        async with pipe._session_input_source(None) as chunks:
            async for chunk in pipe._session_input_stream(chunks):
                if self.held or self._hears_itself():
                    continue
                # The status row can open before the microphone handshake.
                # Keep the first syllables until there is an actual reader.
                if self.open and self.server.taken.is_set():
                    pcm = self._caught_up(chunk.pcm)
                    self._heard(pcm)
                    self.server.feed(pcm)
                elif self.open or time.monotonic() >= self._keeping_from:
                    self._backlog += chunk.pcm
                    del self._backlog[: max(0, len(self._backlog) - most)]
                else:
                    continue
                self._level(chunk.pcm)

    def _level(self, pcm: bytes) -> None:
        from dodaios.audio import mic_level

        if mic_level.has_subscribers():
            samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2")
            if samples.size:
                rms = float(np.sqrt(np.mean(np.square(samples.astype(np.float32) / 32768.0))))
                mic_level.feed_as(rms, self._meter)

    def _caught_up(self, pcm: bytes) -> bytes:
        """The next piece for the client: kept words first, several at a time."""
        if not self._backlog:
            return pcm
        self._backlog += pcm
        part = bytes(self._backlog[: len(pcm) * _CATCH_UP])
        del self._backlog[: len(part)]
        return part

    def _heard(self, pcm: bytes) -> None:
        if not self.server.taken.is_set():
            return
        self._heard_bytes += len(pcm)
        samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2")
        if samples.size:
            self._loudest = max(self._loudest, int(np.abs(samples.astype(np.int32)).max()))

    def _recorded(self, task: asyncio.Task[None]) -> None:
        if task.cancelled() or self._stopped:
            return
        error = task.exception()
        log.warning(
            "Google call: the microphone ended (%s)",
            f"{type(error).__name__}: {error}" if error is not None else "no more audio",
        )
        self.lost.set()

    def _hears_itself(self) -> bool:
        """Whether the microphone would pick up the call's own voice now.

        Only without interruptions: the client then closes its ear while it
        sends an answer, but it sends about half a second ahead of the speaker,
        so the end of each answer would come back as the person's next words.
        With interruptions on, everything is passed on (the option says that
        this needs headphones).
        """
        if self.interruptions or getattr(self.pipe._player, "output_muted", False):
            return False
        return self._talking or time.monotonic() < self._quiet_until

    def _answer_over(self) -> None:
        self._unheard = False
        self._utterance_audio_s = 0.0
        if self._talking:
            self._talking = False
            latency = float(getattr(self.pipe._player, "output_latency_s", 0.0) or 0.0)
            self._quiet_until = time.monotonic() + _ECHO_TAIL_S + max(0.0, min(latency, 1.0))
        self._speaker_warned = False

    @property
    def played_seconds(self) -> float:
        return self._playback.played_seconds if self._playback else 0.0

    async def _on_speaker(self, step: Callable[[], Awaitable[object]]) -> object:
        """One step on the app's speaker. A fault there never cuts the line:
        the person is still heard, and the next answer opens the speaker anew."""
        try:
            return await step()
        except Exception as exc:  # broad-except: an audio backend's faults share no type; logged
            if not self._speaker_warned:
                # Once per answer: the frames of one answer fail the same way.
                self._speaker_warned = True
                log.warning("Google call: the speaker failed (%s: %s)", type(exc).__name__, exc)

        return None

    async def suppress_answer(self) -> None:
        """Silence and drop the client's reply for a host-owned hang-up turn."""
        self._suppress_answer = True
        await self._clear()

    def unsuppress_answer(self) -> None:
        """Allow client audio again on the next user turn."""
        self._suppress_answer = False

    async def _play(self, pcm: bytes, rate: int) -> None:
        playback = self._playback
        if playback is None or self._suppress_answer:
            return
        if not self.open or self._unheard:
            # Before the line is open the voice reads the answer to the opening
            # message aloud, in some calls and not in others: whichever of the
            # two was up first decides. Those words are not played, and neither
            # is their rest when the line opens in the middle of them: every
            # call starts the same way, with the listening cue.
            self._unheard = True
            self._unheard_bytes += len(pcm)
            return
        if not self._talking:
            self.utterance_id += 1
            self._utterance_audio_s = 0.0
            if self.turn is not None:
                # Before the first piece reaches the speaker: the Bar's speaking
                # look waits for this state (``AudioOutFirst`` comes after it).
                await self.turn("speaking")
        self._talking = True
        self._played_bytes += len(pcm)
        if rate > 0:
            self._utterance_audio_s += len(pcm) / (2 * rate)

        async def send() -> None:
            if rate != self._rate:
                playback.set_sample_rate(rate)
                self._rate = rate
            await playback.send_binary(pcm)

        await self._on_speaker(send)

    async def _finish(self) -> None:
        playback = self._playback
        if playback is not None:
            # Returns once the answer has been played out.
            drained = await self._on_speaker(playback.finish_turn)
            if drained and self._talking and self.completed and not self.pipe._player.output_muted:
                self.last_utterance_seconds = self._utterance_audio_s
                await self.completed()
        await self._heard_out()

    async def _clear(self) -> None:
        playback = self._playback
        if playback is not None:
            await self._on_speaker(playback.cancel)
        await self._heard_out()

    async def _heard_out(self) -> None:
        talked = self._talking
        self._answer_over()
        if talked and self.carries and self.turn is not None:
            await self.turn("listening")
