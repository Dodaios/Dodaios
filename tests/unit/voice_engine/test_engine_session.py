"""The conversation loop with fake models: turns, answers, tools, barge-in."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pytest

from dodaios.voice_engine import protocol as p
from dodaios.voice_engine.audio import to_pcm16
from dodaios.voice_engine.engine import ConversationSession, EngineConfig, EngineModels

RATE = 16_000


class FakeVad:
    def __call__(self, frame: np.ndarray) -> float:
        return 0.9 if float(np.sqrt(np.mean(frame**2))) > 0.05 else 0.02

    def reset(self) -> None:
        """Stateless fake."""


@dataclass
class FakeTurn:
    value: float = 0.95

    def probability(self, audio16k: np.ndarray) -> float:
        return self.value


@dataclass
class FakeStt:
    texts: list[str] = field(default_factory=lambda: ["what time is it"])
    calls: int = 0

    def transcribe(self, audio: np.ndarray, rate: int = RATE) -> str:
        self.calls += 1
        return self.texts[min(self.calls - 1, len(self.texts) - 1)]


class FakeTts:
    name = "fake"
    sample_rate = 24_000

    def __init__(self, chunks: int = 2, chunk_s: float = 0.1, pause_s: float = 0.0) -> None:
        self.chunks, self.chunk_s, self.pause_s = chunks, chunk_s, pause_s

    def stream(self, text: str, *, stop: threading.Event | None = None) -> Iterator[np.ndarray]:
        for _ in range(self.chunks):
            if stop is not None and stop.is_set():
                return
            if self.pause_s:
                time.sleep(self.pause_s)
            yield np.full(int(self.sample_rate * self.chunk_s), 0.1, dtype=np.float32)


@dataclass
class FakeResult:
    text: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    t_first_clause: float | None = 0.05
    error: str = ""


class FakeLlm:
    """Each chat() call plays the next scripted reply: (clauses, tool_calls)."""

    def __init__(self, script: list[tuple[list[str], list[dict[str, Any]]]]) -> None:
        self.script = script
        self.calls: list[list[dict[str, Any]]] = []

    def chat(self, messages: list[dict[str, Any]], *, on_clause: Callable[[str, float], None]
             | None = None, stop: threading.Event | None = None, **_: Any) -> FakeResult:
        self.calls.append([dict(m) for m in messages])
        clauses, calls = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        for clause in clauses:
            if stop is not None and stop.is_set():
                break
            if on_clause is not None:
                on_clause(clause, 0.05)
        return FakeResult(text=" ".join(clauses), tool_calls=calls)


class Collector:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.audio_frames = 0
        self.heard_audio = asyncio.Event()

    def json(self, message: dict[str, Any]) -> None:
        self.messages.append(message)

    def audio(self, slot: int, seq: int, pcm16: bytes) -> None:
        self.audio_frames += 1
        self.heard_audio.set()

    def types(self) -> list[str]:
        return [m["type"] for m in self.messages]

    async def wait(self, kind: str, count: int = 1, within: float = 5.0) -> dict[str, Any]:
        deadline = time.monotonic() + within
        while time.monotonic() < deadline:
            matches = [m for m in self.messages if m["type"] == kind]
            if len(matches) >= count:
                return matches[count - 1]
            await asyncio.sleep(0.01)
        raise AssertionError(f"no {kind} #{count}; got {self.types()}")


def _speech(seconds: float) -> bytes:
    t = np.arange(int(seconds * RATE)) / RATE
    return to_pcm16(0.3 * np.sin(2 * np.pi * 220 * t).astype(np.float32))


def _silence(seconds: float) -> bytes:
    return to_pcm16(np.zeros(int(seconds * RATE), dtype=np.float32))


def _session(llm: FakeLlm, *, stt: FakeStt | None = None, tts: FakeTts | None = None,
             turn: float = 0.95) -> tuple[ConversationSession, Collector, FakeStt]:
    stt = stt or FakeStt()
    tts = tts or FakeTts()
    models = EngineModels(vad_factory=FakeVad, turn=FakeTurn(turn), stt=stt,
                          tts_for=lambda _lang: tts, llm=llm)
    collector = Collector()
    session = ConversationSession(
        slot=1, session_id="s1", models=models, emit=collector, loop=asyncio.get_running_loop(),
        config=EngineConfig(incomplete_wait_ms=200), instructions="You are Jarvis.",
        language="en", tools=[{"name": "set_timer", "description": "Start a timer.",
                               "parameters": {"type": "object", "properties": {}}}],
    )
    return session, collector, stt


async def _say(session: ConversationSession, seconds: float = 0.8, tail: float = 0.4) -> None:
    session.on_audio(_speech(seconds))
    session.on_audio(_silence(tail))


@pytest.mark.asyncio
async def test_a_finished_turn_is_transcribed_and_answered() -> None:
    llm = FakeLlm([(["It is noon.", "Anything else?"], [])])
    session, out, _ = _session(llm)
    await _say(session)
    final = await out.wait(p.TRANSCRIPT_INPUT)
    assert final["text"] == "what time is it" and final["final"] is True
    assert out.types()[0] == p.SPEECH_STARTED
    session.on_response_request("en")
    done = await out.wait(p.RESPONSE_DONE)
    assert done["status"] == "completed"
    spoken = [m["delta"].strip() for m in out.messages if m["type"] == p.TRANSCRIPT_OUTPUT]
    assert spoken == ["It is noon.", "Anything else?"]
    assert out.audio_frames > 0
    metrics = (await out.wait(p.METRICS))["turn"]
    assert metrics["status"] == "completed" and metrics["turn"] == 1
    assert "speech_end_to_first_audio_ms" in metrics
    system = llm.calls[0][0]["content"]
    assert "Reply in English" in system


@pytest.mark.asyncio
async def test_tool_calls_round_trip_through_the_app() -> None:
    llm = FakeLlm([
        ([], [{"name": "set_timer", "arguments": {"minutes": 10}}]),
        (["Your timer is running."], []),
    ])
    session, out, _ = _session(llm)
    await _say(session)
    await out.wait(p.TRANSCRIPT_INPUT)
    session.on_response_request("en")
    call = await out.wait(p.TOOL_CALL)
    assert call["name"] == "set_timer" and call["arguments"] == {"minutes": 10}
    session.on_tool_result(call["call_id"], {"success": True, "output": "Timer started."})
    done = await out.wait(p.RESPONSE_DONE)
    assert done["status"] == "completed"
    second = llm.calls[1]
    assert second[-1]["role"] == "tool" and "Timer started." in second[-1]["content"]
    assert second[-2]["tool_calls"][0]["function"]["name"] == "set_timer"


@pytest.mark.asyncio
async def test_speaking_over_the_answer_stops_it() -> None:
    llm = FakeLlm([(["One.", "Two.", "Three.", "Four."], [])])
    session, out, _ = _session(llm, tts=FakeTts(chunks=10, chunk_s=0.05, pause_s=0.05))
    await _say(session)
    await out.wait(p.TRANSCRIPT_INPUT)
    session.on_response_request("en")
    await out.wait(p.TRANSCRIPT_OUTPUT)
    await asyncio.wait_for(out.heard_audio.wait(), 5.0)
    session.on_audio(_speech(0.5))
    interrupted = await out.wait(p.INTERRUPTED)
    assert interrupted["self_initiated"] is False
    done = await out.wait(p.RESPONSE_DONE)
    assert done["status"] == "cancelled"
    assert out.types().count(p.SPEECH_STARTED) == 2


@pytest.mark.asyncio
async def test_a_user_who_keeps_talking_gets_one_merged_turn() -> None:
    llm = FakeLlm([(["Done."], [])])
    stt = FakeStt(texts=["remind me", "to call mum"])
    session, out, _ = _session(llm, stt=stt)
    await _say(session)
    first = await out.wait(p.TRANSCRIPT_INPUT)
    assert first["text"] == "remind me"
    await _say(session)  # resumes before the app asked for an answer
    second = await out.wait(p.TRANSCRIPT_INPUT, count=2)
    assert second["text"] == "remind me to call mum"
    session.on_response_request("en")
    await out.wait(p.RESPONSE_DONE)
    assert llm.calls[0][-1] == {"role": "user", "content": "remind me to call mum"}


@pytest.mark.asyncio
async def test_an_incomplete_verdict_waits_before_finalising() -> None:
    llm = FakeLlm([(["Sure."], [])])
    session, out, _ = _session(llm, turn=0.1)
    started = time.monotonic()
    await _say(session)
    await out.wait(p.TRANSCRIPT_INPUT)
    # 200 ms wait; Windows timers may wake a tick early.
    assert time.monotonic() - started >= 0.15


@pytest.mark.asyncio
async def test_a_request_without_a_pending_turn_is_ignored() -> None:
    llm = FakeLlm([(["Hi."], [])])
    session, out, _ = _session(llm)
    session.on_response_request("en")
    await asyncio.sleep(0.1)
    assert llm.calls == [] and p.RESPONSE_DONE not in out.types()
    session.close()


class SilentEdgesTts(FakeTts):
    """A voice that pads every clause with 0.5 s of near-silence at both ends."""

    def stream(self, text: str, *, stop: threading.Event | None = None) -> Iterator[np.ndarray]:
        yield np.full(12_000, 0.001, dtype=np.float32)  # 0.5 s lead-in
        yield np.full(4_800, 0.2, dtype=np.float32)  # 0.2 s voice
        yield np.full(12_000, 0.001, dtype=np.float32)  # 0.5 s tail


@pytest.mark.asyncio
async def test_voice_silence_is_trimmed_and_clauses_get_a_set_pause() -> None:
    llm = FakeLlm([(["One.", "Two."], [])])
    session, out, _ = _session(llm, tts=SilentEdgesTts())
    await _say(session)
    await out.wait(p.TRANSCRIPT_INPUT)
    session.on_response_request("en")
    await out.wait(p.RESPONSE_DONE)
    metrics = (await out.wait(p.METRICS))["turn"]
    # Two clauses of 0.2 s voice (+20 ms onset/decay each) and one 250 ms
    # pause after the full stop; none of the 2 s of padding is played.
    assert 600 <= metrics["audio_ms"] <= 760


class CountingTurn(FakeTurn):
    def __init__(self, values: list[float]) -> None:
        super().__init__()
        self.values = values
        self.calls = 0

    def probability(self, audio16k: np.ndarray) -> float:
        self.calls += 1
        return self.values[min(self.calls - 1, len(self.values) - 1)]


@pytest.mark.asyncio
async def test_transcription_starts_early_and_is_reused() -> None:
    llm = FakeLlm([(["Fine."], [])])
    session, out, stt = _session(llm)
    await _say(session)
    await out.wait(p.TRANSCRIPT_INPUT)
    assert stt.calls == 1


@pytest.mark.asyncio
async def test_an_incomplete_verdict_is_rescored_instead_of_waited_out() -> None:
    llm = FakeLlm([(["Sure."], [])])
    stt = FakeStt()
    tts = FakeTts()
    turn = CountingTurn([0.1, 0.9])
    models = EngineModels(vad_factory=FakeVad, turn=turn, stt=stt, tts_for=lambda _l: tts,
                          llm=llm)
    out = Collector()
    session = ConversationSession(
        slot=1, session_id="s1", models=models, emit=out, loop=asyncio.get_running_loop(),
        config=EngineConfig(incomplete_wait_ms=3000, reevaluate_ms=100), language="en",
    )
    started = time.monotonic()
    await _say(session, tail=0.6)
    await out.wait(p.TRANSCRIPT_INPUT)
    assert time.monotonic() - started < 2.5
    assert turn.calls == 2


async def test_resumed_speech_retires_waiting_decodes_but_keeps_all_audio():
    entered, release = threading.Event(), threading.Event()
    sizes: list[int] = []

    class Slow(FakeStt):
        def transcribe(self, audio, rate=RATE):
            sizes.append(audio.size)
            if len(sizes) == 1:
                entered.set()
                assert release.wait(5)
                return "obsolete"
            return "full request"

    session, out, _ = _session(FakeLlm([]), stt=Slow())
    try:
        await _say(session, seconds=.384, tail=.128)
        assert await asyncio.to_thread(entered.wait, 2)
        for _ in range(5):
            await _say(session, seconds=.384, tail=.128)
            await asyncio.sleep(0)
        await _say(session, seconds=.384, tail=.384)
        release.set()
        final = await out.wait(p.TRANSCRIPT_INPUT)
        assert final["final"] and final["text"] == "full request"
        assert len(sizes) == 2
        assert sizes[1] > 7 * .384 * RATE
    finally:
        release.set()
        session.close()


async def test_long_turn_uses_disjoint_windows_and_never_acts_on_a_prefix():
    audio_seen = []

    class WindowStt(FakeStt):
        def transcribe(self, audio, rate=RATE):
            # Remove the recognizer's synthetic noise tail, then the injected
            # pause. Every sample of continuous speech must reach it once.
            audio_seen.append(audio[:-int(.15 * RATE)])
            return f"part{len(audio_seen)}"

    llm = FakeLlm([(["OK"], [])])
    session, out, _ = _session(llm, stt=WindowStt())
    session._config.max_utterance_s = .64
    # Distinct, nonzero frames so duplicated or missing audio cannot hide.
    frames = np.repeat(np.linspace(.1, .6, 48, dtype=np.float32), 512)
    pcm = to_pcm16(frames)
    session.on_audio(pcm)
    first = await out.wait(p.TRANSCRIPT_INPUT)
    assert not first["final"] and first["text"] == "part1"
    session.on_response_request("en")
    assert not llm.calls
    session.on_audio(_silence(.384))
    assert session._decision is not None
    await asyncio.wait_for(session._decision, 3)
    finals = [m for m in out.messages if m.get("final")]
    assert len(finals) == 1 and len(audio_seen) == 3
    assert finals[0]["text"] == "part1 part2 part3"
    seen = np.concatenate(audio_seen)
    assert np.allclose(seen[seen != 0], frames, atol=.0001)
    session.close()


async def test_pause_rescore_can_finish_while_the_recognizer_is_busy():
    rescored = threading.Event()

    class Turn(FakeTurn):
        def probability(self, audio):
            if self.value < .5:
                self.value = 1
                return .1
            rescored.set()
            return 1.

    class Blocked(FakeStt):
        def transcribe(self, audio, rate=RATE):
            assert rescored.wait(2)
            return "all done"

    session, out, _ = _session(FakeLlm([]), stt=Blocked())
    session._models.turn = Turn(.1)
    session._config.reevaluate_ms = 25
    await _say(session)
    assert (await out.wait(p.TRANSCRIPT_INPUT))["text"] == "all done"
    assert session._turn_metrics["waited_incomplete_ms"] == 25
    session.close()


async def test_failed_window_discards_the_suffix_and_allows_the_next_turn():
    class Failing(FakeStt):
        def transcribe(self, audio, rate=RATE):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("decoder unavailable")
            return "next utterance"

    session, out, _ = _session(FakeLlm([]), stt=Failing())
    session._config.max_utterance_s = .64
    await _say(session, seconds=.96)
    await out.wait(p.ERROR)
    assert p.TRANSCRIPT_INPUT not in out.types()
    await _say(session, seconds=.384)
    assert (await out.wait(p.TRANSCRIPT_INPUT))["text"] == "next utterance"
    session.close()


async def test_a_fixed_line_is_spoken_without_the_model_and_talking_over_it_changes_nothing():
    said = []

    class Slow(FakeTts):
        def stream(self, text, *, stop=None):
            said.append(text)
            return super().stream(text, stop=stop)

    llm = FakeLlm([(["Never."], [])])
    session, out, _ = _session(llm, stt=FakeStt(["yes"]), tts=Slow(chunks=6, pause_s=0.1))
    line = "Nova needs a decision from you: rm -rf *.tmp. Say yes to allow it."
    session.on_say("l1", line, "en")
    await out.wait(p.SAY_STARTED)
    await _say(session)  # the person talks into it and is heard
    assert (await out.wait(p.TRANSCRIPT_INPUT))["text"] == "yes"
    assert p.SAY_DONE not in out.types()
    done = await out.wait(p.SAY_DONE)
    assert done["ok"] and done["line"] == "l1" and out.audio_frames > 0
    assert " ".join(said) == line and llm.calls == []
    assert p.INTERRUPTED not in out.types() and p.RESPONSE_DONE not in out.types()
    await _say(session)  # the answer to it stands alone: nobody orders a model turn here
    assert (await out.wait(p.TRANSCRIPT_INPUT, 2))["text"] == "yes"
    session.close()


async def test_the_answer_to_a_fixed_line_is_no_part_of_the_next_order():
    llm = FakeLlm([(["It is sent."], [])])
    session, out, _ = _session(llm, stt=FakeStt(["yes", "what is the weather in Oslo"]))
    session.on_say("l1", "Say yes to allow it.", "en")
    await out.wait(p.SAY_DONE)
    await _say(session)
    assert (await out.wait(p.TRANSCRIPT_INPUT))["text"] == "yes"
    session.on_text("The user approved it. Tell them the outcome.")
    await out.wait(p.RESPONSE_DONE)
    await _say(session)
    assert (await out.wait(p.TRANSCRIPT_INPUT, 2))["text"] == "what is the weather in Oslo"
    session.close()


async def test_a_fixed_line_that_could_not_be_spoken_says_so():
    class Broken(FakeTts):
        def stream(self, text, *, stop=None):
            raise RuntimeError("voice gone")

    session, out, _ = _session(FakeLlm([]), tts=Broken())
    session.on_say("l1", "Say yes to allow it.")
    assert (await out.wait(p.SAY_DONE))["ok"] is False
    session.close()
