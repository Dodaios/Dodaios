"""Tests for multi-command speech splitting, FIFO execution, and BrainManager hook."""

from __future__ import annotations

import pytest

from dodaios.voice.command_queue import (
    CommandStepResult,
    SpeechCommandQueue,
    format_queue_replies,
    split_spoken_commands,
)


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        (
            "what time is it and then open settings",
            ["what time is it", "open settings"],
        ),
        (
            "que horas são e depois abra configurações",
            ["que horas são", "abra configurações"],
        ),
        (
            "wie spät ist es und dann öffne einstellungen",  # i18n-allow
            ["wie spät ist es", "öffne einstellungen"],  # i18n-allow
        ),
        (
            "qué hora es y luego abre configuración",
            ["qué hora es", "abre configuración"],
        ),
        (
            "quelle heure est-il et puis ouvre les paramètres",
            ["quelle heure est-il", "ouvre les paramètres"],
        ),
        (
            "现在几点，然后打开设置",
            ["现在几点", "打开设置"],
        ),
        (
            "turn on bedroom lights; check my calendar; tell me the time",
            ["turn on bedroom lights", "check my calendar", "tell me the time"],
        ),
    ],
)
def test_split_spoken_commands_handles_multilingual_connectors(
    utterance: str, expected: list[str]
) -> None:
    assert split_spoken_commands(utterance) == expected


@pytest.mark.parametrize(
    "single_utterance",
    [
        "what is the date and time",
        "compare Python and Rust performance",
        'say "turn on light and then close it"',
        "run `echo a; echo b` in terminal",
        "open https://example.com/?a=1;b=2 please",
        "check status and then ok",
    ],
)
def test_split_spoken_commands_is_conservative_on_non_sequential_text(
    single_utterance: str,
) -> None:
    assert split_spoken_commands(single_utterance) == [single_utterance]


def test_split_spoken_commands_caps_without_dropping_tail() -> None:
    utterance = "cmd one a; cmd two b; cmd three c; cmd four d; cmd five e"
    parts = split_spoken_commands(utterance, max_commands=3)
    assert len(parts) == 3
    assert parts[0] == "cmd one a"
    assert parts[1] == "cmd two b"
    assert "cmd five e" in parts[2]


@pytest.mark.asyncio
async def test_speech_command_queue_executes_fifo_and_honours_stop() -> None:
    queue = SpeechCommandQueue()
    executed: list[str] = []
    stopped = False

    async def runner(cmd: str) -> str:
        nonlocal stopped
        executed.append(cmd)
        if len(executed) == 1:
            stopped = True
        return f"done:{cmd}"

    results = await queue.run(
        ["first command", "second command", "third command"],
        runner,
        is_stopped=lambda: stopped,
    )
    assert executed == ["first command"]
    assert results == [
        CommandStepResult(command="first command", reply="done:first command"),
        CommandStepResult(command="second command", reply="", cancelled=True),
    ]
    assert format_queue_replies(results) == "done:first command"


@pytest.mark.asyncio
async def test_turn_loop_spoken_queue_runs_voice_turns_only() -> None:
    from dodaios.brain.manager_parts.turn_loop import _TurnLoopMixin

    class _DummyBrain(_TurnLoopMixin):
        def __init__(self) -> None:
            self.seen: list[str] = []

        async def _turn_begin(self, t):  # type: ignore[override]
            self.seen.append(t.user_text)
            return f"ack({t.user_text})"

    brain = _DummyBrain()

    # Spoken voice turn splits and combines both replies in FIFO order.
    voice_reply = await brain._generate_untagged(
        "what time is it and then what day is today",
        source_layer="speech.pipeline",
    )
    assert brain.seen == ["what time is it", "what day is today"]
    assert voice_reply == "ack(what time is it) ack(what day is today)"

    # Regular written chat turn is NOT split.
    brain.seen.clear()
    chat_reply = await brain._generate_untagged(
        "what time is it and then what day is today",
        source_layer="web.chat",
    )
    assert brain.seen == ["what time is it and then what day is today"]
    assert chat_reply == "ack(what time is it and then what day is today)"


@pytest.mark.asyncio
async def test_turn_loop_spoken_queue_halts_tail_when_confirmation_is_pending() -> None:
    from dodaios.brain.manager_parts.turn_loop import _TurnLoopMixin

    class _DummyBrain(_TurnLoopMixin):
        def __init__(self) -> None:
            self.seen: list[str] = []
            self.confirm_pending = False

        def has_pending_voice_confirm(self) -> bool:
            return self.confirm_pending

        async def _turn_begin(self, t):  # type: ignore[override]
            self.seen.append(t.user_text)
            if t.user_text.startswith("delete"):
                self.confirm_pending = True
                return "Are you sure?"
            return f"ack({t.user_text})"

    brain = _DummyBrain()
    reply = await brain._generate_untagged(
        "delete the draft and then open settings",
        source_layer="speech.pipeline",
    )
    assert brain.seen == ["delete the draft"]
    assert reply == "Are you sure?"


@pytest.mark.asyncio
async def test_turn_loop_spoken_queue_does_not_split_over_an_existing_confirmation() -> None:
    from dodaios.brain.manager_parts.turn_loop import _TurnLoopMixin

    class _DummyBrain(_TurnLoopMixin):
        def __init__(self) -> None:
            self.seen: list[str] = []

        def has_pending_voice_confirm(self) -> bool:
            return True

        async def _turn_begin(self, t):  # type: ignore[override]
            self.seen.append(t.user_text)
            return "resumed"

    brain = _DummyBrain()
    utterance = "yes delete it and then open settings"
    reply = await brain._generate_untagged(utterance, source_layer="speech.pipeline")
    assert brain.seen == [utterance]
    assert reply == "resumed"


@pytest.mark.asyncio
async def test_turn_loop_spoken_queue_separates_streamed_step_replies() -> None:
    from dodaios.brain.manager_parts.turn_loop import _TurnLoopMixin

    class _DummyBrain(_TurnLoopMixin):
        async def _turn_begin(self, t):  # type: ignore[override]
            reply = f"ack({t.user_text})"
            if t.text_consumer is not None:
                t.text_consumer(reply)
            return reply

    brain = _DummyBrain()
    streamed: list[str] = []
    reply = await brain._generate_untagged(
        "what time is it and then what day is today",
        source_layer="speech.pipeline",
        text_consumer=streamed.append,
    )
    assert reply == "ack(what time is it) ack(what day is today)"
    assert "".join(streamed) == reply


@pytest.mark.asyncio
async def test_pipeline_adapter_marks_turns_as_spoken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.brain.manager import BrainManager

    seen = {}

    async def fake_generate(self, text: str, **kwargs):
        seen["text"] = text
        seen.update(kwargs)
        return "ok"

    monkeypatch.setattr(BrainManager, "generate", fake_generate)
    manager = object.__new__(BrainManager)
    assert await manager("what time is it") == "ok"
    assert seen["text"] == "what time is it"
    assert seen["source_layer"] == "speech.pipeline"


@pytest.mark.asyncio
async def test_pipeline_stream_marks_turns_as_spoken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.brain.manager import BrainManager

    seen = {}

    async def fake_generate(self, text: str, **kwargs):
        seen["text"] = text
        seen.update(kwargs)
        return "ok"

    monkeypatch.setattr(BrainManager, "generate", fake_generate)
    manager = object.__new__(BrainManager)
    chunks = [chunk async for chunk in manager.generate_stream("what time is it")]
    assert "".join(chunks) == "ok"
    assert seen["text"] == "what time is it"
    assert seen["source_layer"] == "speech.pipeline"
