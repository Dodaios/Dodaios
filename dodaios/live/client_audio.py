"""The app's own microphone and speaker, served to Google's client for one call.

Left alone, the client records from the computer's default input and plays on
its default output. That input is not always the microphone the person talks
into: on a Mac with a headset in the jack the client's own recording reached
Google as sound without words, while the same microphone worked everywhere in
this app (measured in December 2026). The client also takes its audio from a
"microphone server" when ``ANTIGRAVITY_MIC`` names one; its own ``mic-serve``
command is such a server, made for a client that runs on another machine.

This module is that server for a call on this machine, so the call uses the
devices, the mute and the volume of every other call in the app:

* The client connects and reads the microphone: 16 kHz, 16 bit, mono, as it
  comes, without any framing.
* On a second connection it says ``JETSKI-AUDIO/1 speaker rate=24000``, waits
  for ``JETSKI-AUDIO/1 OK`` and then sends its voice in frames: one byte for
  the kind, four bytes for the length (little endian), then the payload. ``A``
  carries audio at the named rate; ``C`` carries nothing and means "drop what
  has not been played yet" (the person talked over the answer).

The client sends its voice about half a second ahead of the clock and nothing
at the end of an answer, so a pause in the frames ends the answer here.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger(__name__)

MIC_RATE = 16_000
_PROTOCOL = b"JETSKI-AUDIO/1"
_SPEAKER_HELLO = re.compile(rb"JETSKI-AUDIO/1 speaker rate=(\d{4,6})\s*")
#: The speaker side says hello at once; the microphone side says nothing.
_HELLO_WAIT = 0.5
#: How long a call waits to learn which side a connection just made is.
_SETTLE_WAIT = 2.0
#: The client sends a frame about every 0.18 s while it talks (measured).
#: Keep enough margin for natural phrasing pauses and network jitter so an
#: answer is never prematurely ended mid-sentence.
_ANSWER_GAP = 1.2
#: A muted or just reopening microphone sends nothing; the line stays open on silence.
_MIC_GAP = 0.1
_SILENCE = bytes(int(MIC_RATE * _MIC_GAP) * 2)
#: At the desktop's 10 ms cadence 64 frames held only 640 ms. Bound both
#: frame count and audio duration, including accelerated startup catch-up.
_MIC_QUEUE = 200
_MIC_BYTES = 2 * MIC_RATE * 2
#: One frame of voice was 0.18 s to 0.36 s (17,280 bytes at most, measured).
_MAX_FRAME = 4 * 1024 * 1024
_RATES = range(8_000, 48_001)


class ClientAudio:
    """One call's microphone and speaker, on a loopback address of its own.

    ``play`` gets each piece of the client's voice (PCM, its sample rate),
    ``finish`` is called when an answer has been sent completely and ``clear``
    when the rest of it must not be played. ``feed`` takes the microphone.
    """

    def __init__(
        self,
        play: Callable[[bytes, int], Awaitable[None]],
        finish: Callable[[], Awaitable[None]],
        clear: Callable[[], Awaitable[None]],
    ) -> None:
        self._play = play
        self._finish = finish
        self._clear = clear
        self._server: asyncio.Server | None = None
        self._port = 0
        self._owner = 0
        self._mic: asyncio.Queue[bytes] | None = None
        self._queued_bytes = 0
        self._dropped_bytes = 0
        self._links: set[asyncio.Task[None]] = set()
        self._unknown: set[bytes] = set()
        #: Connections whose side (microphone or voice) is not known yet.
        self._dialling = 0
        self._decided = asyncio.Event()
        #: Set once the client reads the microphone from here.
        self.taken = asyncio.Event()
        #: Set once the client sends its voice here.
        self.heard = asyncio.Event()
        #: When the last piece of the client's voice arrived (monotonic clock).
        self._voice_at = float("-inf")

    def rebind(
        self,
        play: Callable[[bytes, int], Awaitable[None]],
        finish: Callable[[], Awaitable[None]],
        clear: Callable[[], Awaitable[None]],
    ) -> None:
        """Send the voice to another call's speaker from now on.

        A client held ready for the next call gets its address when it starts,
        long before anybody calls; the call that takes it over plays its voice.
        """
        self._play, self._finish, self._clear = play, finish, clear

    def voice_quiet_for(self) -> float:
        """Seconds since the client last sent a piece of its voice."""
        return time.monotonic() - self._voice_at

    @property
    def address(self) -> str:
        """Where the client finds this server; "" before :meth:`start`."""
        return f"127.0.0.1:{self._port}" if self._port else ""

    async def start(self) -> str:
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        self._port = int(self._server.sockets[0].getsockname()[1])
        return self.address

    def owned_by(self, pid: int) -> None:
        """Name the client's process: only it and its children may connect."""
        self._owner = int(pid)

    async def settled(self) -> bool:
        """Whether the client reads the microphone from here.

        The microphone side says nothing, so it is known only a moment after
        it dialled. A call that asks in that moment waits for the answer: taken
        for a client with devices of its own, it would be left without a
        microphone.
        """
        if self._dialling and not self.taken.is_set():
            try:
                await asyncio.wait_for(self._decided.wait(), _SETTLE_WAIT)
            except TimeoutError:
                # Still unknown after the wait: ``taken`` says what is known.
                log.warning("Call audio: a connection's side is still unknown")
        return self.taken.is_set()

    def feed(self, pcm: bytes) -> None:
        """Hand on microphone audio (16 kHz, 16 bit, mono); dropped while nobody reads."""
        queue = self._mic
        if queue is None or not pcm:
            return
        if len(pcm) > _MIC_BYTES:
            self._dropped_bytes += len(pcm) - _MIC_BYTES
            pcm = pcm[-_MIC_BYTES:]
        while queue.full() or (not queue.empty() and self._queued_bytes + len(pcm) > _MIC_BYTES):
            size = len(queue.get_nowait())
            self._queued_bytes -= size
            self._dropped_bytes += size
        self._queued_bytes += len(pcm)
        queue.put_nowait(pcm)

    async def close(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
        links = tuple(self._links)
        for link in links:
            link.cancel()
        await asyncio.gather(*links, return_exceptions=True)
        self._mic = None
        self.taken.clear()
        if self._dropped_bytes:
            log.warning("Call audio: slow reader dropped %.3f s of microphone audio",
                        self._dropped_bytes / (2 * MIC_RATE))
            self._dropped_bytes = 0

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._links.add(task)
        side = "new"
        try:
            hello = await self._opening(reader, writer)
            if hello is None:
                log.warning("Call audio: refused a connection that is not the client's")
            elif not hello:
                side = "microphone"
                await self._serve_microphone(writer)
            elif (match := _SPEAKER_HELLO.fullmatch(hello)) and int(match.group(1)) in _RATES:
                side = "voice"
                writer.write(_PROTOCOL + b" OK\n")
                await writer.drain()
                await self._serve_speaker(reader, int(match.group(1)))
            else:
                log.warning("Call audio: the client opened with something unknown")
                writer.write(_PROTOCOL + b" ERR unsupported\n")
                await writer.drain()
        except (
            ConnectionError, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError,
        ) as exc:
            # The client closed its side: the call is ending or it reconnects.
            # Said aloud: in the middle of a call it is why one side went dead.
            log.info("Call audio: the client closed its %s connection (%s)",
                     side, type(exc).__name__)
        finally:
            if task is not None:
                self._links.discard(task)
            writer.close()

    async def _opening(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
    ) -> bytes | None:
        """What the connection opens with: b"" for the microphone side, None for a stranger."""
        self._dialling += 1
        self._decided.clear()
        try:
            if await self._stranger(writer):
                return None
            try:
                return await asyncio.wait_for(reader.readuntil(b"\n"), _HELLO_WAIT)
            except TimeoutError:
                # Silence is the microphone side's whole opening.
                return b""
        finally:
            self._dialling -= 1
            if not self._dialling:
                # The caller goes on without a pause, so ``taken`` is set
                # before anybody waiting here wakes up.
                self._decided.set()

    async def _stranger(self, writer: asyncio.StreamWriter) -> bool:
        """Whether the other end is some other program on this computer.

        The address is loopback only, yet any local program could dial it and
        would get the microphone. Where the system cannot say whose connection
        it is, the client is taken at its word.
        """
        if not self._owner:
            return False
        peer = writer.get_extra_info("peername")
        port = int(peer[1]) if peer else 0
        verdict = await asyncio.to_thread(_holds_connection, self._owner, port, self._port)
        return verdict is False

    async def _next_microphone_frame(self, queue: asyncio.Queue[bytes]) -> bytes:
        try:
            async with asyncio.timeout(_MIC_GAP):
                pcm = await queue.get()
        except TimeoutError:
            # A busy loop can wake the timeout and capture together. Give
            # pending capture callbacks a turn before inserting 100 ms of
            # synthetic silence in the middle of continuous speech.
            await asyncio.sleep(0)
            if queue.empty():
                return _SILENCE
            pcm = queue.get_nowait()
        if self._mic is queue:
            self._queued_bytes -= len(pcm)
        return pcm

    async def _serve_microphone(self, writer: asyncio.StreamWriter) -> None:
        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=_MIC_QUEUE)
        self._mic = queue
        self._queued_bytes = 0
        self.taken.set()
        log.info("Call audio: the client takes the microphone from the app")
        try:
            while True:
                pcm = await self._next_microphone_frame(queue)
                writer.write(pcm)
                await writer.drain()
        finally:
            if self._mic is queue:
                self._mic = None
                self.taken.clear()

    async def _serve_speaker(self, reader: asyncio.StreamReader, rate: int) -> None:
        self.heard.set()
        log.info("Call audio: the client sends its voice to the app at %d Hz", rate)
        talking = False
        finishing: asyncio.Task[None] | None = None

        async def _finish_when_idle() -> None:
            try:
                await self._finish()
            except asyncio.CancelledError:
                raise
            except Exception:  # broad-except: finish callback errors must not break the reader
                log.debug("Call audio: finish callback failed", exc_info=True)

        async def _await_finishing() -> None:
            nonlocal finishing
            task, finishing = finishing, None
            if task is not None:
                await asyncio.gather(task, return_exceptions=True)

        try:
            while True:
                try:
                    head = await asyncio.wait_for(reader.readexactly(5), _ANSWER_GAP)
                except TimeoutError:  # a pause in the frames is the end of an answer
                    if talking:
                        talking = False
                        # Drain in the background so the socket stays live for
                        # immediate barge-in (``C``) or late continuation frames.
                        finishing = asyncio.create_task(
                            _finish_when_idle(), name="client-audio-finish",
                        )
                    continue
                kind, size = head[:1], int.from_bytes(head[1:], "little")
                if size > _MAX_FRAME:
                    log.warning("Call audio: a frame of %d bytes ends the voice connection", size)
                    return
                payload = await reader.readexactly(size) if size else b""
                if kind == b"A":
                    if payload:
                        if finishing is not None:
                            await _await_finishing()
                        talking = True
                        self._voice_at = time.monotonic()
                        await self._play(payload, rate)
                elif kind == b"C":
                    talking = False
                    await self._clear()
                    if finishing is not None:
                        await _await_finishing()
                elif kind not in self._unknown:
                    # A newer client may say more; what it says is skipped whole.
                    self._unknown.add(kind)
                    log.info("Call audio: skipping frames of an unknown kind %r", kind)
        finally:
            if talking:
                await self._finish()
            elif finishing is not None:
                await _await_finishing()


def _holds_connection(owner: int, port: int, own_port: int) -> bool | None:
    """Whether ``owner`` or one of its children dialled us from ``port``; None if unknown."""
    try:
        import psutil
    except ImportError:
        # Without it nothing can be told apart; the caller lets the client in.
        return None
    try:
        root = psutil.Process(owner)
        family = [root, *root.children(recursive=True)]
    except psutil.Error:
        # The client is gone or the system hides it: nothing can be told apart.
        return None
    seen = False
    for process in family:
        try:
            links: Any = process.net_connections(kind="tcp")
        except (psutil.Error, OSError, AttributeError):
            # This process cannot be read (rights, or it just ended).
            continue
        seen = True
        for link in links:
            if link.laddr and link.raddr and link.laddr[1] == port and link.raddr[1] == own_port:
                return True
    return False if seen else None
