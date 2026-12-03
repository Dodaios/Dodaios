"""Both ends of a call's audio, without a device and without Google's client.

``FakeCallClient`` does on the wire what the client does when
``ANTIGRAVITY_MIC`` names a microphone server (measured against the real one
in December 2026): it dials twice. Once it says nothing and reads the
microphone as plain 16 kHz PCM. Once it says ``JETSKI-AUDIO/1 speaker
rate=24000``, waits for the answer and sends its voice in frames of one kind
byte, a little-endian length and the payload.

``FakePlayer`` and ``FakeMicrophone`` stand in for the app's own speaker and
microphone: the pieces a pipeline hands to a call.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from dodaios.core.protocols import AudioChunk

HELLO = b"JETSKI-AUDIO/1 speaker rate=%d\n"
ACCEPTED = b"JETSKI-AUDIO/1 OK\n"


def tone(seconds: float, value: int = 1000, rate: int = 16_000) -> bytes:
    """Flat PCM of one sample value: enough to tell audio from silence."""
    return int(value).to_bytes(2, "little", signed=True) * int(seconds * rate)


class FakeCallClient:
    """The audio side of the client: a microphone reader and a voice sender."""

    def __init__(self, address: str) -> None:
        host, _, port = address.rpartition(":")
        self.host, self.port = host, int(port)
        self.mic: asyncio.StreamReader | None = None
        self._mic_writer: asyncio.StreamWriter | None = None
        self._voice_reader: asyncio.StreamReader | None = None
        self.voice: asyncio.StreamWriter | None = None

    async def open_microphone(self) -> None:
        self.mic, self._mic_writer = await asyncio.open_connection(self.host, self.port)

    async def heard(self, size: int, within: float = 3.0) -> bytes:
        """The next ``size`` bytes of microphone audio the app sent."""
        assert self.mic is not None
        return await asyncio.wait_for(self.mic.readexactly(size), within)

    async def heard_voice(self, within: float = 3.0) -> bytes:
        """The first block of microphone audio that is not silence."""
        async with asyncio.timeout(within):
            while True:
                block = await self.heard(320)
                if any(block):
                    return block

    async def open_speaker(self, rate: int = 24_000, hello: bytes | None = None) -> bytes:
        """Say hello as the voice sender; returns the server's answer line."""
        self._voice_reader, self.voice = await asyncio.open_connection(self.host, self.port)
        try:
            self.voice.write(hello if hello is not None else HELLO % rate)
            await self.voice.drain()
            return await asyncio.wait_for(self._voice_reader.readline(), 3.0)
        except ConnectionError:
            # Closed with our hello unread: some systems report that as a reset.
            return b""

    async def frame(self, kind: bytes, payload: bytes = b"") -> None:
        assert self.voice is not None
        self.voice.write(kind + len(payload).to_bytes(4, "little") + payload)
        await self.voice.drain()

    async def say(self, pcm: bytes) -> None:
        await self.frame(b"A", pcm)

    async def clear(self) -> None:
        await self.frame(b"C")

    async def voice_closed(self, within: float = 3.0) -> bool:
        """Whether the app ended the voice connection."""
        assert self._voice_reader is not None
        try:
            return await asyncio.wait_for(self._voice_reader.read(1), within) == b""
        except TimeoutError:
            return False
        except ConnectionError:
            return True

    async def close(self) -> None:
        for writer in (self._mic_writer, self.voice):
            if writer is not None:
                writer.close()
        self._mic_writer = self.voice = None


class FakePlayer:
    """The app's speaker: keeps what it was given to play."""

    def __init__(self) -> None:
        self.chunks: list[AudioChunk] = []
        self.stopped = 0
        self.output_muted = False
        self.output_generation = 0
        self.output_latency_s = 0.0
        self.fail: Exception | None = None

    async def play_chunks(self, chunks: AsyncIterator[AudioChunk], **_kw: Any) -> bool:
        async for chunk in chunks:
            if self.fail is not None:
                raise self.fail
            self.chunks.append(chunk)
        return bool(self.chunks)

    def stop(self) -> None:
        self.stopped += 1

    @property
    def pcm(self) -> bytes:
        return b"".join(chunk.pcm for chunk in self.chunks)


class FakeMicrophone:
    """The app's microphone: yields what a test says into it."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[AudioChunk | Exception | None] = asyncio.Queue()
        self.opened = 0
        self.closed = 0
        #: What ``_session_input_source`` was given: the capture a call takes over.
        self.buffers: list[Any] = []

    def say(self, pcm: bytes) -> None:
        self._queue.put_nowait(AudioChunk(pcm=pcm, sample_rate=16_000, timestamp_ns=0))

    def fail(self, error: Exception) -> None:
        self._queue.put_nowait(error)

    def end(self) -> None:
        self._queue.put_nowait(None)

    @asynccontextmanager
    async def source(self, input_buffer: Any = None, **_kw: Any) -> AsyncIterator[Any]:
        self.opened += 1
        self.buffers.append(input_buffer)
        try:
            yield self._stream()
        finally:
            self.closed += 1

    async def _stream(self) -> AsyncIterator[AudioChunk]:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            if isinstance(item, Exception):
                raise item
            yield item


class FakeCallPipe:
    """What a call needs of the speech pipeline for its own audio."""

    def __init__(self) -> None:
        self.microphone = FakeMicrophone()
        self._player = FakePlayer()
        self._muted = False
        self._session_input_source = self.microphone.source

    async def _session_input_stream(
        self, chunks: AsyncIterator[AudioChunk],
    ) -> AsyncIterator[AudioChunk]:
        async for chunk in chunks:
            if not self._muted:
                yield chunk
