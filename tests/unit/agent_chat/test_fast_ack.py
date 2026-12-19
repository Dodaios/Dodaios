"""Unit tests for fast AI-generated confirmation messages in Dodaios Chat."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.fast_ack import (
    FAST_ACK_MAX_TOKENS,
    FastAckGuard,
    build_fast_ack_prompt,
    compose_fast_ack_line,
    sanitize_fast_ack,
    should_fast_ack,
)
from dodaios.agent_chat.side_threads import (
    _live,
    _outcome,
    _sibling_running_block,
    _Side,
    context_note,
)
from dodaios.core.protocols import BrainDelta, BrainRequest


class _FakeStreamingBrain:
    """Minimal Brain fake implementing streaming ``complete(BrainRequest)``."""

    def __init__(
        self,
        chunks: list[str],
        *,
        delay_s: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        self._chunks = chunks
        self._delay_s = delay_s
        self._error = error
        self.requests: list[BrainRequest] = []
        self.cancelled = False

    async def complete(self, req: BrainRequest) -> AsyncIterator[BrainDelta]:
        self.requests.append(req)
        try:
            if self._delay_s > 0:
                await asyncio.sleep(self._delay_s)
            if self._error is not None:
                raise self._error
            for chunk in self._chunks:
                yield BrainDelta(content=chunk)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


class _FakeAckProvider:
    """Minimal AbstractAckProvider fake implementing ``run(...)``."""

    def __init__(self, reply: str | None = None, *, error: Exception | None = None) -> None:
        self._reply = reply
        self._error = error
        self.calls: list[tuple[str, str, str]] = []

    async def run(
        self, utterance: str, language: str, *, persona_prompt: str
    ) -> str | None:
        self.calls.append((utterance, language, persona_prompt))
        if self._error is not None:
            raise self._error
        return self._reply


class _FakeBreaker:
    def __init__(self, *, is_open: bool = False) -> None:
        self._open = is_open
        self.successes = 0
        self.failures = 0

    async def is_open(self) -> bool:
        return self._open

    async def record_success(self) -> None:
        self.successes += 1

    async def record_failure(self) -> None:
        self.failures += 1


def test_should_fast_ack_skips_trivial_and_slash_commands() -> None:
    assert not should_fast_ack("")
    assert not should_fast_ack("   ")
    assert not should_fast_ack("/clear")
    assert not should_fast_ack("ok")
    assert not should_fast_ack("Thanks!")
    assert not should_fast_ack("Hi")
    assert should_fast_ack("Tell all interrupted agents to continue working.")
    assert should_fast_ack("Check my calendar for tomorrow morning.")


def test_sanitize_fast_ack_normalizes_and_rejects_unsafe_outputs() -> None:
    assert (
        sanitize_fast_ack('  "Checking app.py and the pet animation settings now."  ')
        == "Checking app.py and the pet animation settings now."
    )
    assert (
        sanitize_fast_ack("- Checking your calendar for tomorrow. Let me know if you need more.")
        == "Checking your calendar for tomorrow."
    )
    assert sanitize_fast_ack("アニメーションの設定を確認しています。少しお待ちください。") == (
        "アニメーションの設定を確認しています。"
    )
    assert sanitize_fast_ack("Should I check your calendar?") == ""
    assert sanitize_fast_ack("```json\n{}\n```") == ""
    assert sanitize_fast_ack('{"ack": "checking"}') == ""
    assert sanitize_fast_ack("Traceback in stdout while starting.") == ""
    assert sanitize_fast_ack("...") == ""
    assert sanitize_fast_ack("word " * 40) == ""


def test_build_fast_ack_prompt_supports_known_and_arbitrary_languages() -> None:
    de_prompt = build_fast_ack_prompt(language="de", agent_brand="Dodaios")
    assert "German" in de_prompt
    assert "Dodaios" in de_prompt

    ja_prompt = build_fast_ack_prompt(language="ja", agent_brand="Dodaios")
    assert "Japanese" in ja_prompt

    auto_prompt = build_fast_ack_prompt(language="", agent_brand="Dodaios")
    assert "exact same language as the user's message" in auto_prompt


@pytest.mark.asyncio
async def test_compose_fast_ack_line_uses_fast_low_token_non_reasoning_brain() -> None:
    fake_brain = _FakeStreamingBrain(
        ["Ich prüfe die beiden ", "Pet-Animationen jetzt."]  # i18n-allow
    )
    line = await compose_fast_ack_line(
        "Bitte gleiche die beiden Pet-Animationen an.",  # i18n-allow
        language="de",
        brain=fake_brain,
        agent_brand="Dodaios",
    )
    assert line == "Ich prüfe die beiden Pet-Animationen jetzt."  # i18n-allow
    assert len(fake_brain.requests) == 1
    req = fake_brain.requests[0]
    assert req.max_tokens == FAST_ACK_MAX_TOKENS
    assert req.reasoning_effort == "none"
    assert req.stream is True
    assert req.system is not None and "German" in req.system


@pytest.mark.asyncio
async def test_compose_fast_ack_line_handles_multiple_languages_without_phrase_tables() -> None:
    seen_prompts: list[tuple[str, str]] = []

    async def _gen(request: str, language: str, system_prompt: str) -> str:
        seen_prompts.append((language, system_prompt))
        if language == "ja":
            return "明日のカレンダーを確認しています。"
        if language == "fr":
            return "Je vérifie votre agenda pour demain matin."
        return "Checking your calendar for tomorrow morning."

    ja_line = await compose_fast_ack_line(
        "明日の朝の予定を確認して。", language="ja", ai_generate=_gen
    )
    fr_line = await compose_fast_ack_line(
        "Vérifie mon agenda pour demain matin.", language="fr", ai_generate=_gen
    )
    en_line = await compose_fast_ack_line(
        "Check my calendar for tomorrow morning.", language="en", ai_generate=_gen
    )

    assert ja_line == "明日のカレンダーを確認しています。"
    assert fr_line == "Je vérifie votre agenda pour demain matin."
    assert en_line == "Checking your calendar for tomorrow morning."
    assert "Japanese" in seen_prompts[0][1]
    assert "French" in seen_prompts[1][1]
    assert "English" in seen_prompts[2][1]


@pytest.mark.asyncio
async def test_compose_fast_ack_line_returns_empty_when_unavailable_or_error_or_timeout() -> None:
    # No brain configured -> graceful silence (no hardcoded template).
    assert (
        await compose_fast_ack_line(
            "Spawn an agent to sync the pet animations.", language="de", brain=None
        )
        == ""
    )

    # Erroring AI provider -> graceful silence.
    failing = _FakeStreamingBrain([], error=RuntimeError("provider down"))
    assert (
        await compose_fast_ack_line(
            "Spawn an agent to sync the pet animations.", language="de", brain=failing
        )
        == ""
    )

    # Slow AI provider exceeding tight budget -> graceful silence.
    slow = _FakeStreamingBrain(["Too late."], delay_s=0.4)
    assert (
        await compose_fast_ack_line(
            "Spawn an agent to sync the pet animations.",
            language="en",
            brain=slow,
            budget_ms=60,
        )
        == ""
    )


@pytest.mark.asyncio
async def test_compose_fast_ack_line_picks_fastest_api_provider_and_skips_cli() -> None:
    gemini_brain = _FakeStreamingBrain(["Checking your build pipeline logs now."])
    created: list[tuple[str, str | None, str | None]] = []

    cfg = SimpleNamespace(
        brain=SimpleNamespace(
            primary="claude-cli",
            router=SimpleNamespace(provider="gemini", model="gemini-3-flash-preview"),
            providers={"gemini": SimpleNamespace(model="gemini-3.1-pro-preview")},
            realtime=None,
        ),
        ack_brain=SimpleNamespace(
            provider="follow_brain",
            fallback_provider=None,
            providers=SimpleNamespace(gemini=SimpleNamespace(model="gemini-flash-latest")),
        ),
    )

    class _FakeManager:
        _config = cfg
        _dead_providers: set[str] = set()
        _dead_provider_models: set[tuple[str, str | None]] = set()
        _rate_tracker = None
        _readback_composer = None

        def available_providers(self) -> list[str]:
            return ["claude-cli", "codex", "gemini"]

        def _tool_model_credential_ready(self, provider: str) -> bool:
            return provider == "gemini"

        def _get_brain(
            self, provider: str, model: str | None = None, *, scope: str | None = None
        ) -> Any:
            created.append((provider, model, scope))
            assert provider == "gemini"
            return gemini_brain

    line = await compose_fast_ack_line(
        "Inspect the failing build pipeline logs.", language="en", brain=_FakeManager()
    )
    assert line == "Checking your build pipeline logs now."
    assert created == [("gemini", "gemini-flash-latest", "fast-ack")]


@pytest.mark.asyncio
async def test_compose_fast_ack_line_falls_over_to_second_provider_or_composer_adapter() -> None:
    failing_first = _FakeStreamingBrain([], error=RuntimeError("429"))
    working_second = _FakeStreamingBrain(["Looking into the deployment config now."])

    cfg = SimpleNamespace(
        brain=SimpleNamespace(
            primary="openai",
            router=SimpleNamespace(provider="gemini", model=""),
            providers={},
            realtime=None,
        ),
        ack_brain=SimpleNamespace(
            provider="follow_brain",
            fallback_provider="openai",
            providers=SimpleNamespace(
                gemini=SimpleNamespace(model="gemini-flash-latest"),
                openai=SimpleNamespace(model="gpt-5-mini"),
            ),
        ),
    )

    class _FakeManager:
        _config = cfg
        _dead_providers: set[str] = set()
        _dead_provider_models: set[tuple[str, str | None]] = set()
        _rate_tracker = None
        _readback_composer = None

        def available_providers(self) -> list[str]:
            return ["gemini", "openai"]

        def _tool_model_credential_ready(self, provider: str) -> bool:
            return True

        def _get_brain(
            self, provider: str, model: str | None = None, *, scope: str | None = None
        ) -> Any:
            return failing_first if provider == "gemini" else working_second

    assert (
        await compose_fast_ack_line(
            "Check the deployment config.", language="en", brain=_FakeManager()
        )
        == "Looking into the deployment config now."
    )

    # Also falls back to wired ReadbackComposer flash adapter when _get_brain is absent.
    breaker = _FakeBreaker()
    adapter = _FakeAckProvider("Reviewing the deployment config right now.")
    stub_brain = SimpleNamespace(
        _readback_composer=SimpleNamespace(
            _provider=adapter,
            _breaker=breaker,
            _fallback_provider=None,
            _fallback_breaker=None,
        )
    )
    assert (
        await compose_fast_ack_line(
            "Check the deployment config.", language="en", brain=stub_brain
        )
        == "Reviewing the deployment config right now."
    )
    assert breaker.successes == 1
    assert len(adapter.calls) == 1


@pytest.mark.asyncio
async def test_fast_ack_emits_ai_line_after_delay_when_turn_is_quiet() -> None:
    emitted: list[str] = []
    fake_brain = _FakeStreamingBrain(
        ["Ich prüfe den Status der unterbrochenen Agenten."]  # i18n-allow
    )

    async def _emit(line: str) -> None:
        emitted.append(line)

    guard = FastAckGuard(
        text="Bitte prüfe die unterbrochenen Agenten.",  # i18n-allow
        language="de",
        emit_ack=_emit,
        brain=fake_brain,
        delay_s=0.02,
    )
    guard.start()
    await asyncio.sleep(0.08)
    await guard.close()

    assert emitted == ["Ich prüfe den Status der unterbrochenen Agenten."]  # i18n-allow
    assert guard.emitted is True


@pytest.mark.asyncio
async def test_fast_ack_emits_nothing_when_no_ai_backend_is_available() -> None:
    emitted: list[str] = []

    async def _emit(line: str) -> None:
        emitted.append(line)

    guard = FastAckGuard(
        text="Spawn an agent for the pet animation sync.",
        language="de",
        emit_ack=_emit,
        brain=None,
        delay_s=0.01,
    )
    guard.start()
    await asyncio.sleep(0.06)
    await guard.close()

    assert emitted == []
    assert guard.emitted is False


@pytest.mark.asyncio
async def test_fast_ack_suppressed_when_main_turn_emits_first_token_before_delay() -> None:
    emitted: list[str] = []
    fake_brain = _FakeStreamingBrain(["Checking the job status now."])

    async def _emit(line: str) -> None:
        emitted.append(line)

    guard = FastAckGuard(
        text="Check the status of the running job.",
        language="en",
        emit_ack=_emit,
        brain=fake_brain,
        delay_s=0.15,
    )
    guard.start()
    await asyncio.sleep(0.02)
    guard.on_event({"kind": "text_delta", "payload": {"text": "Already"}})
    await asyncio.sleep(0.2)
    await guard.close()

    assert emitted == []
    assert guard.emitted is False
    assert fake_brain.requests == []


@pytest.mark.asyncio
async def test_fast_ack_cancelled_mid_flight_when_main_turn_wins_race() -> None:
    emitted: list[str] = []
    slow_ack_brain = _FakeStreamingBrain(["Checking your calendar now."], delay_s=0.3)

    async def _emit(line: str) -> None:
        emitted.append(line)

    guard = FastAckGuard(
        text="Check my calendar for tomorrow.",
        language="en",
        emit_ack=_emit,
        brain=slow_ack_brain,
        delay_s=0.01,
        budget_ms=1000,
    )
    guard.start()
    # Let the fast-ack AI call start, then simulate the main lead emitting its first token.
    await asyncio.sleep(0.05)
    assert len(slow_ack_brain.requests) == 1
    guard.on_event({"kind": "text_delta", "payload": {"text": "Tomorrow you have..."}})
    await asyncio.sleep(0.05)
    await guard.close()

    assert emitted == []
    assert guard.emitted is False
    assert slow_ack_brain.cancelled is True


@pytest.mark.asyncio
async def test_fast_ack_ignores_reasoning_and_subagent_deltas() -> None:
    emitted: list[str] = []
    fake_brain = _FakeStreamingBrain(["Inspecting the animation mismatch now."])

    async def _emit(line: str) -> None:
        emitted.append(line)

    guard = FastAckGuard(
        text="Fix the animation mismatch.",
        language="en",
        emit_ack=_emit,
        brain=fake_brain,
        delay_s=0.03,
    )
    guard.start()
    guard.on_event({"kind": "reasoning_started", "payload": {"turn_id": "t1"}})
    guard.on_event({"kind": "reasoning_delta", "payload": {"text": "Thinking..."}})
    guard.on_event(
        {"kind": "text_delta", "payload": {"text": "Subagent log", "agent_id": "sub-1"}}
    )
    await asyncio.sleep(0.09)
    await guard.close()

    assert emitted == ["Inspecting the animation mismatch now."]
    assert guard.emitted is True


@pytest.mark.asyncio
async def test_fast_ack_suppressed_on_cancel_event_mid_flight() -> None:
    emitted: list[str] = []
    cancel = asyncio.Event()
    slow_ack_brain = _FakeStreamingBrain(["Searching flights for tomorrow."], delay_s=0.5)

    async def _emit(line: str) -> None:
        emitted.append(line)

    guard = FastAckGuard(
        text="Search for flights tomorrow.",
        language="en",
        emit_ack=_emit,
        cancel_event=cancel,
        brain=slow_ack_brain,
        delay_s=0.01,
        budget_ms=1500,
    )
    guard.start()
    await asyncio.sleep(0.04)
    cancel.set()
    await asyncio.sleep(0.05)
    await guard.close()

    assert emitted == []
    assert guard.emitted is False
    assert slow_ack_brain.cancelled is True


def test_side_thread_outcome_keeps_fast_ack_in_messages_but_not_final_answer() -> None:
    events = [
        {
            "kind": "assistant_text",
            "ts_ms": 1000,
            "payload": {"text": "Checking the five interrupted agents now.", "fast_ack": True},
        },
        {
            "kind": "assistant_text",
            "ts_ms": 5000,
            "payload": {"text": "All five agents are running again."},
        },
        {
            "kind": "turn_finished",
            "ts_ms": 5100,
            "payload": {"status": "done"},
        },
    ]
    status, answer, error, messages, times = _outcome(events)
    assert status == "done"
    assert error == ""
    assert answer == "All five agents are running again."
    assert messages == [
        "Checking the five interrupted agents now.",
        "All five agents are running again.",
    ]
    assert times == [1000, 5000]


def test_sibling_running_block_includes_parallel_side_threads_and_excludes_self() -> None:
    class _FakeStore:
        def side_threads(self, parent_id: str, *, running: bool = False):
            assert parent_id == "main-1"
            assert running is True
            return [
                {"session_id": "side-a", "request": "Restart the crashed agents"},
                {"session_id": "side-b", "request": "Check calendar for tomorrow"},
            ]

        def list_events(self, session_id: str, *, tail: int = 40):
            if session_id == "side-a":
                return [
                    {
                        "kind": "assistant_text",
                        "ts_ms": 100,
                        "payload": {"text": "Restarted 5 agents."},
                    },
                ]
            return []

    class _FakeSvc:
        store = _FakeStore()

    block = _sibling_running_block(_FakeSvc(), "main-1", exclude_side_id="side-b")
    assert "Restart the crashed agents" in block
    assert "Restarted 5 agents." in block
    assert "Check calendar for tomorrow" not in block


def test_side_thread_context_note_grounds_reply_in_shared_dodaios_chat() -> None:
    class _FakeSvc:
        pass

    svc = _FakeSvc()
    _live(svc)["side-1"] = _Side(
        parent="main-1",
        text="Check status",
        attachments=None,
        tool_choices=None,
        brief="Recent chat summary.",
        started=0.0,
    )
    note = context_note(svc, "side-1")
    assert "one Dodaios Chat" in note
    assert "cannot open a side thread separately" in note
    assert "Recent chat summary." in note


async def test_subscription_ack_is_one_request_and_splits_the_public_caption(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.agent_chat.fast_ack import subscription_ack
    from dodaios.agent_chat.progress_caption import split_ack
    from dodaios.brain.task_seats import subscription_seats

    manager = SimpleNamespace(_config=SimpleNamespace())
    fake = _FakeStreamingBrain(["[[progress:Compare fares]] I am checking the rail fares."])

    async def resolve(config: Any, seat: Any, *, caller: str) -> Any:
        assert config is manager._config
        assert seat.model == "selected"
        assert caller == "chat-fast-ack"
        return fake

    monkeypatch.setattr("dodaios.society.seat_brain.seat_brain", resolve)
    provider, runner = next(iter(subscription_seats().values()))
    assert subscription_ack(manager, provider, "selected", "api") is None
    generate = subscription_ack(manager, provider, "selected", runner)
    assert generate is not None
    line = await compose_fast_ack_line(
        "Compare rail fares", language="en", brain=manager, ai_generate=generate
    )
    assert split_ack(line, "en") == ("Compare fares", "I am checking the rail fares.")
    assert len(fake.requests) == 1
    assert "[[progress:" in (fake.requests[0].system or "")
    assert not fake.requests[0].tools
    assert split_ack("[[progress:input_token=abcd]] On it.", "en") == ("", "On it.")
    assert split_ack("[[progress:unfinished", "en") == ("", "")
    assert split_ack("Just a message.", "en") == ("", "Just a message.")


async def test_action_suppresses_late_opening_caption() -> None:
    calls: list[str] = []
    guard = FastAckGuard(
        text="Find the event",
        emit_ack=lambda message: asyncio.sleep(0, result=calls.append(message)),
        delay_s=0.01,
        brain=_FakeStreamingBrain(["[[progress:Find event]] On it."]),
    )
    guard.start()
    guard.on_event({"kind": "tool_call", "payload": {"name": "lookup"}})
    await asyncio.sleep(0.03)
    await guard.close()
    assert not calls
