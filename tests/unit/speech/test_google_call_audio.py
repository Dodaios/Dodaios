"""A call on the Google subscription with the app's own microphone and speaker."""
from __future__ import annotations

import asyncio

import pytest

from dodaios.live import client_audio
from dodaios.speech import google_call_audio
from dodaios.speech.google_call_audio import CallAudio
from tests.fakes.fake_call_audio import ACCEPTED, FakeCallClient, FakeCallPipe, tone

VOICE = b"\x10\x00" * 2400


async def until(check, seconds: float = 3.0) -> None:
    async with asyncio.timeout(seconds):
        while not check():  # noqa: ASYNC110 - the fakes record in plain lists
            await asyncio.sleep(0.01)


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(client_audio, "_HELLO_WAIT", 0.05)
    monkeypatch.setattr(client_audio, "_ANSWER_GAP", 0.1)
    monkeypatch.setattr(google_call_audio, "_ECHO_TAIL_S", 0.05)


async def opened(pipe: FakeCallPipe, *, interruptions: bool = True):
    desk = CallAudio(pipe, interruptions=interruptions)
    client = FakeCallClient(await desk.start())
    await client.open_microphone()
    assert await client.open_speaker() == ACCEPTED
    await asyncio.wait_for(desk.server.taken.wait(), 2)
    return desk, client


async def closed(desk: CallAudio, client: FakeCallClient) -> None:
    await client.close()
    await desk.stop()
    await desk.server.close()


async def test_the_client_hears_the_person_once_the_line_is_open(quick):
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        # The client still starts: what is said now would be answered minutes late.
        pipe.microphone.say(tone(0.02, 1000))
        await asyncio.sleep(0.1)
        desk.open = True
        pipe.microphone.say(tone(0.02, 2000))

        assert await client.heard_voice() == tone(0.01, 2000)
    finally:
        await closed(desk, client)


async def test_words_said_before_the_client_hears_reach_it_first_and_faster(quick):
    """A client held ready shows the call open while its voice still starts: what
    the person says meanwhile is kept and handed on when the client hears,
    four times faster than it was said (understood whole by the real client)."""
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        # The listening cue sounds first: the microphone hears it, it is not kept.
        desk.keep_words(after_s=0.15)
        pipe.microphone.say(tone(0.02, 500))
        await asyncio.sleep(0.25)
        pipe.microphone.say(tone(0.02, 1000))
        pipe.microphone.say(tone(0.02, 1100))
        await asyncio.sleep(0.1)
        desk.open = True
        pipe.microphone.say(tone(0.02, 2000))

        # The first sound the client gets is the kept sentence, not the cue.
        assert await client.heard_voice() == tone(0.01, 1000)
        assert await client.heard(960) == tone(0.01, 1000) + tone(0.02, 1100)
    finally:
        await closed(desk, client)


async def test_open_line_before_the_microphone_handshake_keeps_first_words(quick):
    pipe = FakeCallPipe()
    desk = CallAudio(pipe, interruptions=True)
    client = FakeCallClient(await desk.start())
    try:
        desk.open = True
        first = tone(0.1, 1000)
        pipe.microphone.say(first)
        await until(lambda: desk._backlog == first)
        await client.open_microphone()
        await asyncio.wait_for(desk.server.taken.wait(), 2)
        last = tone(0.1, 2000)
        pipe.microphone.say(last)
        assert await client.heard(len(first + last)) == first + last
    finally:
        await closed(desk, client)


async def test_mute_and_a_dictation_beside_the_call_reach_the_client_as_silence(quick):
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        desk.open = True
        pipe._muted = True
        pipe.microphone.say(tone(0.02, 1000))
        await asyncio.sleep(0.1)
        pipe._muted, desk.held = False, True
        pipe.microphone.say(tone(0.02, 2000))
        await asyncio.sleep(0.1)
        desk.held = False
        pipe.microphone.say(tone(0.02, 3000))

        assert await client.heard_voice() == tone(0.01, 3000)
    finally:
        await closed(desk, client)


async def test_the_call_opens_a_microphone_of_its_own(quick):
    """The stream the wake word listened on is released for the call, and empty."""
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        assert pipe.microphone.buffers == [None]
    finally:
        await closed(desk, client)


async def test_the_log_tells_a_deaf_microphone_from_words_nobody_understood(quick, caplog):
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    desk.open = True
    pipe.microphone.say(tone(1.0, 1000))
    await client.heard_voice()
    await client.say(VOICE)
    await until(lambda: pipe._player.pcm == VOICE)

    with caplog.at_level("INFO", logger="dodaios.speech.google_call_audio"):
        await closed(desk, client)

    assert (
        "Google call: 1 s of microphone handed to the client (loudest sample 1000 of 32767), "
        "0 s of its voice played"
    ) in caplog.text


async def test_the_voice_plays_on_the_apps_speaker_at_the_clients_rate(quick):
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        desk.open = True
        await client.say(VOICE)
        await client.say(VOICE)

        await until(lambda: pipe._player.pcm == VOICE + VOICE)
        assert {chunk.sample_rate for chunk in pipe._player.chunks} == {24_000}
    finally:
        await closed(desk, client)


OTHER = b"\x20\x00" * 2400


async def test_what_the_voice_says_before_the_line_is_open_is_never_played(quick):
    """The voice reads the answer to the opening message aloud in some calls and
    not in others; every call starts the same way, with the listening cue."""
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        await client.say(VOICE)
        await until(lambda: desk._unheard)
        # The line opens in the middle of those words: their rest stays unheard too.
        desk.open = True
        await client.say(VOICE)
        await asyncio.sleep(0.3)
        assert pipe._player.pcm == b""

        # The pause after them ends them: the first answer to the person plays.
        await client.say(OTHER)
        await until(lambda: pipe._player.pcm == OTHER)
    finally:
        await closed(desk, client)


async def test_talking_over_the_unheard_words_ends_them_at_once(quick):
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        await client.say(VOICE)
        await until(lambda: desk._unheard)
        desk.open = True
        await client.clear()
        await client.say(OTHER)

        await until(lambda: pipe._player.pcm == OTHER)
    finally:
        await closed(desk, client)


async def test_talking_over_the_answer_stops_the_speaker_at_once(quick):
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        desk.open = True
        await client.say(VOICE)
        await client.clear()

        await until(lambda: pipe._player.stopped >= 1)
    finally:
        await closed(desk, client)


async def test_without_interruptions_the_call_does_not_hear_its_own_voice(quick):
    """The client reopens its ear before the speaker has finished the answer."""
    pipe = FakeCallPipe()
    desk, client = await opened(pipe, interruptions=False)
    try:
        desk.open = True
        await client.say(VOICE)
        await until(lambda: desk._talking)
        pipe.microphone.say(tone(0.02, 1000))
        # The answer ends, and the room is quiet again a moment later.
        await until(lambda: not desk._talking)
        await asyncio.sleep(0.2)
        pipe.microphone.say(tone(0.02, 2000))

        assert await client.heard_voice() == tone(0.01, 2000)
    finally:
        await closed(desk, client)


async def test_with_interruptions_the_person_is_heard_while_the_voice_plays(quick):
    pipe = FakeCallPipe()
    desk, client = await opened(pipe, interruptions=True)
    try:
        desk.open = True
        await client.say(VOICE)
        await until(lambda: desk._talking)
        pipe.microphone.say(tone(0.02, 1000))

        assert await client.heard_voice() == tone(0.01, 1000)
    finally:
        await closed(desk, client)


async def test_a_muted_speaker_plays_nothing_and_closes_no_ear(quick):
    pipe = FakeCallPipe()
    pipe._player.output_muted = True
    desk, client = await opened(pipe, interruptions=False)
    try:
        desk.open = True
        await client.say(VOICE)
        await until(lambda: desk._talking)
        pipe.microphone.say(tone(0.02, 1000))

        assert await client.heard_voice() == tone(0.01, 1000)
        assert pipe._player.pcm == b""
    finally:
        await closed(desk, client)


async def test_a_speaker_fault_does_not_cut_the_line(quick, caplog):
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        desk.open = True
        pipe._player.fail = RuntimeError("no output device")
        await client.say(VOICE)
        await until(lambda: any("the speaker failed" in r.getMessage() for r in caplog.records))
        await until(lambda: not desk._talking)
        pipe._player.fail = None

        await client.say(VOICE)

        await until(lambda: pipe._player.pcm == VOICE)
        assert not await client.voice_closed(0.05)
    finally:
        await closed(desk, client)


@pytest.mark.parametrize("ending", ["fails", "ends"])
async def test_a_microphone_that_stops_is_reported(quick, ending):
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        if ending == "fails":
            pipe.microphone.fail(RuntimeError("permission taken away"))
        else:
            pipe.microphone.end()

        await asyncio.wait_for(desk.lost.wait(), 2)
    finally:
        await closed(desk, client)


async def test_a_client_with_its_own_devices_gets_the_apps_devices_back(quick):
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        desk.release()

        await until(lambda: pipe.microphone.closed == 1)
        assert not desk.lost.is_set()
        assert desk.open is False
    finally:
        await closed(desk, client)


async def test_after_the_call_nothing_plays_and_the_microphone_is_closed(quick):
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    try:
        await desk.stop()
        await client.say(VOICE)
        await asyncio.sleep(0.3)

        assert pipe._player.pcm == b""
        assert pipe.microphone.closed == 1
        assert not desk.lost.is_set()
    finally:
        await closed(desk, client)


async def test_a_real_pipeline_gives_the_call_a_live_microphone(quick, monkeypatch):
    """The stream a call on the subscription is offered at its start is released
    and empty: a call that read from it would stay deaf. The call opens its own."""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    import dodaios.speech.pipeline as pipeline_mod
    from dodaios.core import google_access
    from dodaios.core.protocols import AudioChunk
    from dodaios.live import antigravity_handoff
    from dodaios.speech import google_subscription_call
    from dodaios.speech.realtime_session_runner import RealtimeSessionRunner
    from tests.fakes.fake_call_audio import FakePlayer
    from tests.unit.speech.test_realtime_mode import _pipe

    said: asyncio.Queue[bytes] = asyncio.Queue()
    captures: list[dict] = []
    closed: list[str] = []

    class Capture:
        """The microphone class of the pipeline, without a device."""

        def __init__(self, **options) -> None:
            captures.append(options)

        async def __aenter__(self) -> Capture:
            return self

        async def __aexit__(self, *_exc) -> None:
            closed.append("microphone")

        async def stream(self):
            while True:
                yield AudioChunk(pcm=await said.get(), sample_rate=16_000, timestamp_ns=0)

    @asynccontextmanager
    async def tools(*_a, **_kw):
        yield object()

    heard: list[bytes] = []
    listening = asyncio.Event()

    async def client(_manager, _executable, report, **options) -> None:
        line = FakeCallClient(options["audio"].address)
        await line.open_microphone()
        await line.open_speaker()
        await options["audio"].taken.wait()
        options["controls"](SimpleNamespace(own_audio=True))
        await report("active")
        listening.set()
        try:
            heard.append(await line.heard_voice())
            await line.say(VOICE)
            await asyncio.Event().wait()
        finally:
            await line.close()

    monkeypatch.delenv("ANTIGRAVITY_MIC", raising=False)
    monkeypatch.setattr(pipeline_mod, "MicrophoneCapture", Capture)
    monkeypatch.setattr(google_access, "subscription_selected", lambda _cfg: True)
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: "/usr/bin/agy")
    monkeypatch.setattr(google_subscription_call.GoogleVoiceTools, "open", tools)
    monkeypatch.setattr(antigravity_handoff, "run_voice_client", client)
    pipe = _pipe()
    pipe._config.google = SimpleNamespace(live_access="subscription", live_interruptions=True)
    pipe._player = FakePlayer()
    # What the wake word hands a subscription call: a buffer nothing fills.
    offered = pipeline_mod._SessionInputBuffer()  # noqa: SLF001

    call = asyncio.create_task(RealtimeSessionRunner(pipe, offered).run())
    await asyncio.wait_for(listening.wait(), 3)
    said.put_nowait(tone(0.02, 2000))

    await until(lambda: heard == [tone(0.01, 2000)])
    await until(lambda: pipe._player.pcm == VOICE)
    # The same microphone choice as every other call of the app.
    assert captures == [{
        "device": pipe._input_device,
        "max_queue_chunks": pipeline_mod.REALTIME_QUEUE_CHUNKS,
        "device_priority": pipe._input_priority,
    }]
    pipe._hangup_event.set()
    assert await asyncio.wait_for(call, 3) == pipeline_mod.HANGUP_HOTKEY
    assert closed == ["microphone"]


async def test_the_call_speaks_with_the_first_played_piece_and_listens_once_it_was_heard(quick):
    """The client's status row says "speaking" and "listening" half a second early
    or late; the Dodaios Bar flickered between its looks. What is played decides."""
    pipe = FakeCallPipe()
    desk, client = await opened(pipe)
    turns: list[tuple[str, bytes]] = []

    async def turn(state: str) -> None:
        # What had reached the speaker when the state changed.
        turns.append((state, pipe._player.pcm))

    desk.turn = turn
    desk.open = True
    try:
        await client.say(VOICE)
        await until(lambda: len(turns) == 2)
        # "speaking" before any of it was played, "listening" after all of it.
        assert turns == [("speaking", b""), ("listening", VOICE)]
    finally:
        await closed(desk, client)


async def test_the_bar_shows_the_persons_level_only_for_what_the_client_hears(quick):
    """The call's own voice in the microphone moved the person's bars."""
    from dodaios.audio import mic_level

    pipe = FakeCallPipe()
    levels: list[float] = []
    unsubscribe = mic_level.subscribe(levels.append)
    desk, client = await opened(pipe)
    try:
        # The line is not open yet: nothing reaches the client, the bars stay still.
        pipe.microphone.say(tone(0.2, 8000))
        await asyncio.sleep(0.15)
        assert levels == []
        # Something else feeding the meter the old way is not shown during the call.
        mic_level.feed(0.5)
        assert levels == []
        desk.open = True
        pipe.microphone.say(tone(0.2, 8000))
        await until(lambda: any(level > 0 for level in levels))
        await closed(desk, client)
        # After the call the meter is free again.
        before = len(levels)
        mic_level.feed(0.5)
        assert len(levels) == before + 1
    finally:
        await closed(desk, client)
        unsubscribe()
