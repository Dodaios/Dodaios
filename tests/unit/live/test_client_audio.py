"""The app's microphone and speaker as Google's client reaches them."""
from __future__ import annotations

import asyncio
import os
import socket

import pytest

from dodaios.live import client_audio
from dodaios.live.client_audio import ClientAudio
from tests.fakes.fake_call_audio import ACCEPTED, FakeCallClient, tone


class Speaker:
    """What the server hands on of the client's voice, in order."""

    def __init__(self) -> None:
        self.events: list[tuple] = []

    async def play(self, pcm: bytes, rate: int) -> None:
        self.events.append(("play", pcm, rate))

    async def finish(self) -> None:
        self.events.append(("finish",))

    async def clear(self) -> None:
        self.events.append(("clear",))

    async def until(self, *kinds: str) -> None:
        async with asyncio.timeout(3):
            while [event[0] for event in self.events] != list(kinds):  # noqa: ASYNC110
                await asyncio.sleep(0.01)


@pytest.fixture
async def served(monkeypatch):
    monkeypatch.setattr(client_audio, "_HELLO_WAIT", 0.05)
    monkeypatch.setattr(client_audio, "_ANSWER_GAP", 0.1)
    speaker = Speaker()
    audio = ClientAudio(speaker.play, speaker.finish, speaker.clear)
    client = FakeCallClient(await audio.start())
    yield audio, speaker, client
    await client.close()
    await audio.close()


@pytest.fixture
def dialled(monkeypatch):
    """Set once the server has seen a connection whose side it does not know yet."""
    seen = asyncio.Event()
    real = ClientAudio._opening

    async def opening(self, reader, writer):
        seen.set()
        return await real(self, reader, writer)

    monkeypatch.setattr(ClientAudio, "_opening", opening)
    return seen


async def test_a_connection_that_says_nothing_reads_the_microphone(served):
    audio, _speaker, client = served
    await client.open_microphone()
    await asyncio.wait_for(audio.taken.wait(), 2)

    audio.feed(tone(0.02, 1000))
    audio.feed(tone(0.02, 2000))

    # Plain PCM in the order it was recorded: no header, no framing.
    first = await client.heard_voice()
    rest = await client.heard(960)
    assert first + rest == tone(0.02, 1000) + tone(0.02, 2000)


async def test_a_call_that_asks_too_early_waits_for_the_answer(served, dialled):
    """The microphone side says nothing, so it is known only after a moment.

    A call that took the client for one with devices of its own in that moment
    would close its microphone: the client would hear silence for the whole call.
    """
    audio, _speaker, client = served
    assert await audio.settled() is False  # nobody dialled: the client has its own devices

    await client.open_microphone()
    await asyncio.wait_for(dialled.wait(), 2)  # dialled; its side is known a moment later

    assert await asyncio.wait_for(audio.settled(), 2) is True


async def test_a_stranger_does_not_count_as_the_client(served, dialled, monkeypatch):
    audio, _speaker, client = served
    monkeypatch.setattr(client_audio, "_holds_connection", lambda *_a: False)
    audio.owned_by(4242)

    await client.open_microphone()
    await asyncio.wait_for(dialled.wait(), 2)

    assert await asyncio.wait_for(audio.settled(), 2) is False


async def test_the_voice_side_alone_is_not_a_microphone(served):
    audio, _speaker, client = served

    assert await client.open_speaker() == ACCEPTED

    assert await asyncio.wait_for(audio.settled(), 2) is False


async def test_a_side_that_stays_unknown_does_not_hold_the_call(served, dialled, monkeypatch):
    monkeypatch.setattr(client_audio, "_HELLO_WAIT", 5.0)
    monkeypatch.setattr(client_audio, "_SETTLE_WAIT", 0.05)
    audio, _speaker, client = served

    await client.open_microphone()
    await asyncio.wait_for(dialled.wait(), 2)

    assert await asyncio.wait_for(audio.settled(), 2) is False


async def test_the_line_carries_silence_while_nothing_is_recorded(served):
    """A muted or reopening microphone sends nothing; the client's stream must not stall."""
    audio, _speaker, client = served
    await client.open_microphone()

    assert await client.heard(3200) == bytes(3200)
    assert await client.heard(3200) == bytes(3200)


async def test_what_was_recorded_before_the_client_listened_is_not_kept(served):
    audio, _speaker, client = served
    audio.feed(tone(0.02, 1000))
    await client.open_microphone()
    await asyncio.wait_for(audio.taken.wait(), 2)

    audio.feed(tone(0.02, 2000))

    assert await client.heard_voice() == tone(0.01, 2000)


async def test_a_capture_callback_ready_with_the_timeout_precedes_silence(served, monkeypatch):
    audio, _speaker, _client = served
    queue = asyncio.Queue()
    audio._mic = queue
    monkeypatch.setattr(client_audio, "_MIC_GAP", 0)
    frame = tone(0.01, 1000)
    pending = asyncio.create_task(audio._next_microphone_frame(queue))
    await asyncio.sleep(0)
    asyncio.get_running_loop().call_soon(audio.feed, frame)
    assert await pending == frame
    assert audio._queued_bytes == 0
    assert await audio._next_microphone_frame(queue) == bytes(3200)


async def test_one_second_of_desktop_frames_survives_a_busy_reader(served):
    audio, _speaker, client = served
    await client.open_microphone()
    await asyncio.wait_for(audio.taken.wait(), 2)
    frames = [tone(0.01, i) for i in range(1, 101)]
    for frame in frames:
        audio.feed(frame)
    assert await client.heard(32_000) == b"".join(frames)


async def test_catch_up_frames_are_bounded_by_duration(served):
    audio, _speaker, client = served
    await client.open_microphone()
    await asyncio.wait_for(audio.taken.wait(), 2)
    frames = [tone(0.04, i) for i in range(1, 61)]
    for frame in frames:
        audio.feed(frame)
    assert await client.heard(64_000) == b"".join(frames[-50:])


async def test_a_reader_that_falls_behind_loses_the_oldest_audio(served, monkeypatch):
    monkeypatch.setattr(client_audio, "_MIC_QUEUE", 2)
    audio, _speaker, client = served
    await client.open_microphone()
    await asyncio.wait_for(audio.taken.wait(), 2)

    for value in (1000, 2000, 3000, 4000):
        audio.feed(tone(0.02, value))

    assert await client.heard_voice() == tone(0.01, 3000)


async def test_the_voice_arrives_in_frames_and_a_pause_ends_the_answer(served):
    audio, speaker, client = served
    assert await client.open_speaker() == ACCEPTED
    assert audio.heard.is_set()

    await client.say(b"\x01\x00" * 40)
    await client.say(b"")
    await client.say(b"\x02\x00" * 40)

    # The client sends nothing at the end of an answer: the pause is the end.
    await speaker.until("play", "play", "finish")
    assert speaker.events[:2] == [
        ("play", b"\x01\x00" * 40, 24_000), ("play", b"\x02\x00" * 40, 24_000),
    ]


async def test_the_clients_own_rate_is_handed_on(served):
    _audio, speaker, client = served
    assert await client.open_speaker(rate=16_000) == ACCEPTED

    await client.say(b"\x01\x00" * 40)

    await speaker.until("play", "finish")
    assert speaker.events[0] == ("play", b"\x01\x00" * 40, 16_000)


async def test_talking_over_the_answer_drops_the_rest_of_it(served):
    _audio, speaker, client = served
    await client.open_speaker()

    await client.say(b"\x01\x00" * 40)
    await client.clear()

    await speaker.until("play", "clear")
    # Nothing is left to finish once the answer was dropped.
    await asyncio.sleep(0.3)
    assert [event[0] for event in speaker.events] == ["play", "clear"]


async def test_barge_in_clear_is_not_blocked_while_previous_answer_drains(monkeypatch):
    """A ``C`` frame arriving while ``finish`` drains the speaker must run at once."""
    monkeypatch.setattr(client_audio, "_HELLO_WAIT", 0.05)
    monkeypatch.setattr(client_audio, "_ANSWER_GAP", 0.08)
    finish_started = asyncio.Event()
    release_finish = asyncio.Event()
    clear_seen = asyncio.Event()
    events: list[str] = []

    async def play(_pcm: bytes, _rate: int) -> None:
        events.append("play")

    async def finish() -> None:
        events.append("finish:start")
        finish_started.set()
        await release_finish.wait()
        events.append("finish:end")

    async def clear() -> None:
        events.append("clear")
        clear_seen.set()
        release_finish.set()

    audio = ClientAudio(play, finish, clear)
    client = FakeCallClient(await audio.start())
    try:
        assert await client.open_speaker() == ACCEPTED
        await client.say(b"\x01\x00" * 40)
        await asyncio.wait_for(finish_started.wait(), 2)
        await client.clear()
        await asyncio.wait_for(clear_seen.wait(), 1)
        assert "clear" in events
        assert events.index("clear") > events.index("finish:start")
    finally:
        release_finish.set()
        await client.close()
        await audio.close()


def test_default_answer_gap_tolerates_brief_mid_sentence_pauses() -> None:
    """Natural phrasing pauses (< 1 s) must not prematurely end an answer."""
    assert client_audio._ANSWER_GAP >= 1.0


async def test_frames_of_a_kind_the_app_does_not_know_are_skipped(served):
    _audio, speaker, client = served
    await client.open_speaker()

    await client.frame(b"Z", b"something newer")
    await client.say(b"\x01\x00" * 40)

    await speaker.until("play", "finish")
    assert speaker.events[0] == ("play", b"\x01\x00" * 40, 24_000)


@pytest.mark.parametrize(
    "hello",
    [
        b"GET / HTTP/1.1\n",
        b"JETSKI-AUDIO/1 speaker rate=999999\n",
        b"JETSKI-AUDIO/2 speaker rate=24000\n",
    ],
)
async def test_an_opening_the_app_does_not_know_is_refused(served, hello):
    audio, speaker, client = served

    answer = await client.open_speaker(hello=hello)

    assert answer.startswith(b"JETSKI-AUDIO/1 ERR")
    assert await client.voice_closed()
    assert not audio.heard.is_set()
    assert speaker.events == []


async def test_a_frame_too_large_to_be_voice_ends_the_connection(served, monkeypatch):
    monkeypatch.setattr(client_audio, "_MAX_FRAME", 16)
    _audio, speaker, client = served
    await client.open_speaker()

    assert client.voice is not None
    client.voice.write(b"A" + (1000).to_bytes(4, "little"))
    await client.voice.drain()

    assert await client.voice_closed()
    assert speaker.events == []


async def test_another_program_on_this_computer_gets_no_audio(served, monkeypatch):
    """The address is local, yet any local program could dial it for the microphone."""
    audio, speaker, client = served
    asked: list[tuple[int, int]] = []

    def stranger(owner: int, _port: int, own_port: int) -> bool:
        asked.append((owner, own_port))
        return False

    monkeypatch.setattr(client_audio, "_holds_connection", stranger)
    audio.owned_by(4242)
    audio.feed(tone(0.02, 1000))

    await client.open_microphone()
    assert client.mic is not None
    assert await asyncio.wait_for(client.mic.read(1), 3) == b""
    assert await client.open_speaker() == b""

    assert not audio.taken.is_set()
    assert not audio.heard.is_set()
    assert speaker.events == []
    assert asked == [(4242, client.port), (4242, client.port)]


async def test_where_the_system_cannot_say_whose_connection_it_is_the_client_gets_in(
    served, monkeypatch,
):
    audio, _speaker, client = served
    monkeypatch.setattr(client_audio, "_holds_connection", lambda *_a: None)
    audio.owned_by(4242)

    await client.open_microphone()

    await asyncio.wait_for(audio.taken.wait(), 2)


async def test_a_process_is_recognised_by_the_connection_it_holds(served):
    """Against the real system: this test process is the one that dialled."""
    pytest.importorskip("psutil")
    _audio, _speaker, client = served
    with socket.create_connection((client.host, client.port)) as dialled:
        own_port = dialled.getsockname()[1]
        verdict = await asyncio.to_thread(
            client_audio._holds_connection, os.getpid(), own_port, client.port,
        )
        other = await asyncio.to_thread(
            client_audio._holds_connection, os.getpid(), own_port, client.port + 1,
        )
    if verdict is None:
        pytest.skip("this system does not show a process its own connections")
    assert verdict is True
    assert other is False


def test_a_client_that_is_gone_cannot_be_told_apart():
    pytest.importorskip("psutil")
    # No process has this id; the caller then lets the connection in.
    assert client_audio._holds_connection(2**31 - 7, 1, 2) is None


async def test_the_server_knows_how_long_ago_the_voice_last_spoke(served):
    """The client's own state said "speaking" for 100 s after its last word."""
    audio, speaker, client = served
    assert await client.open_speaker() == ACCEPTED
    # Nothing was ever said: longer ago than any wait.
    assert audio.voice_quiet_for() > 3600

    await client.say(b"\x01\x00" * 40)
    await speaker.until("play")
    assert audio.voice_quiet_for() < 1.0
    await asyncio.sleep(0.3)
    # (A timer may fire a clock tick early, 16 ms on Windows.)
    assert 0.25 <= audio.voice_quiet_for() < 2.0
    # Talking over the answer is no voice: the clock is not wound back.
    await client.clear()
    await speaker.until("play", "finish", "clear")
    assert audio.voice_quiet_for() >= 0.25


async def test_a_side_the_client_closes_in_a_call_is_named_in_the_log(served, caplog):
    """A dead microphone or voice connection was invisible: the call just went quiet."""
    import logging

    audio, _speaker, client = served
    await client.open_microphone()
    await client.open_speaker()
    await asyncio.wait_for(audio.taken.wait(), 2)

    with caplog.at_level(logging.INFO, logger=client_audio.__name__):
        await client.close()
        async with asyncio.timeout(3):
            while "voice connection" not in caplog.text:  # noqa: ASYNC110
                await asyncio.sleep(0.01)
    assert "the client closed its voice connection" in caplog.text


async def test_closing_ends_both_connections(served):
    audio, _speaker, client = served
    await client.open_microphone()
    await client.open_speaker()
    await asyncio.wait_for(audio.taken.wait(), 2)

    await audio.close()

    assert await client.voice_closed()
    assert client.mic is not None
    async with asyncio.timeout(3):
        while await client.mic.read(4096):
            pass
    assert audio.address  # the address stays readable for the log


async def test_the_address_is_on_this_computer_only(served):
    audio, _speaker, _client = served
    host, _, port = audio.address.rpartition(":")
    assert host == "127.0.0.1"
    assert 0 < int(port) < 65536
