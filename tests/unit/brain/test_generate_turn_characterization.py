"""Characterization of `BrainManager._generate_untagged`, branch by branch.

These tests pin what one brain turn does today: which text it returns, which
events it publishes, which flags and dead-lists it sets, and which provider it
tries next. They were written against the single 1,800-line function and have
to pass unchanged on the phase methods that replaced it.

Each test drives the real `generate()` with scripted `FakeBrain`s and a pinned
fallback chain; nothing in the turn loop itself is patched.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from dodaios.brain import manager as brain_manager
from dodaios.brain.action_honesty import action_not_started_phrase
from dodaios.brain.evidence_gate import EvidenceVerdict
from dodaios.brain.manager import BrainManager
from dodaios.brain.turn_override import TurnOverride
from dodaios.core.bus import EventBus
from dodaios.core.config import BrainProviderConfig, JarvisConfig, SafetyConfig
from dodaios.core.events import (
    BrainProviderSwitched,
    BrainTurnCompleted,
    BrainTurnStarted,
    ResponseGenerated,
)
from dodaios.core.protocols import BrainDelta, ExecutionContext, ToolResult
from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
from tests.fixtures.brain.fake_brain import FakeBrain, tool_call_delta

A = ("prov-a", "model-a")
B = ("prov-b", "model-b")
A2 = ("prov-a", "model-a2")


class _Tool:
    """A benign read tool."""

    name = "wiki-recall"
    description = "Fake wiki recall"
    risk_tier = "safe"
    schema: dict = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    }

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def execute(self, args: dict, ctx: ExecutionContext) -> ToolResult:
        self.calls.append(args)
        return ToolResult(success=True, output="wiki says: ok")


class _Meter:
    """A cost meter that answers the three pre-call gate questions."""

    def __init__(self, *, cooldown: bool = False, task: bool = False, day: bool = False):
        self._flags = (cooldown, task, day)
        self.started: list[Any] = []
        self.records: list[Any] = []

    def is_in_cooldown(self) -> bool:
        return self._flags[0]

    def over_task_budget(self, trace_id: Any) -> bool:
        return self._flags[1]

    def over_daily_budget(self) -> bool:
        return self._flags[2]

    def start(self, trace_id: Any, provider: str, model: str) -> None:
        self.started.append((provider, model))

    def add(self, record: Any) -> None:
        self.records.append(record)


class _Curator:
    def __init__(self) -> None:
        self.turns: list[tuple[str, str]] = []

    async def process_turn(self, user_text: str, response_text: str) -> None:
        self.turns.append((user_text, response_text))


class _Rig:
    """A manager with a pinned chain, scripted brains and an event log."""

    def __init__(self, *, tools: dict | None = None, **manager_kwargs: Any) -> None:
        self.bus = EventBus()
        self.events: list[Any] = []

        async def _log(event: Any) -> None:
            self.events.append(event)

        self.bus.subscribe_all(_log)
        config = JarvisConfig()
        config.brain.primary = A[0]
        config.brain.providers[A[0]] = BrainProviderConfig(model=A[1])
        executor = ToolExecutor(
            self.bus, RiskTierEvaluator(SafetyConfig()), ApprovalWorkflow(self.bus)
        )
        self.mgr = BrainManager(
            config=config, bus=self.bus, tools=tools or {}, tool_executor=executor,
            **manager_kwargs,
        )
        self.mgr._registry._loaded = True
        self.brains: dict[tuple[str, str | None], Any] = {}
        self.get_brain_calls: list[tuple[str, str | None, Any]] = []

    def chain(self, *entries: tuple[str, str | None]) -> None:
        pinned = list(entries)
        self.mgr._build_fallback_chain = lambda level: list(pinned)  # type: ignore[method-assign]

        def _get_brain(prov: str, model: str | None, scope: Any = None) -> Any:
            self.get_brain_calls.append((prov, model, scope))
            got = self.brains[(prov, model)]
            if isinstance(got, BaseException):
                raise got
            return got

        self.mgr._get_brain = _get_brain  # type: ignore[method-assign]

    def of(self, kind: type) -> list[Any]:
        return [e for e in self.events if isinstance(e, kind)]


def _text(reply: str) -> FakeBrain:
    return FakeBrain(text_response=reply)


class _Boom(FakeBrain):
    """A brain whose stream raises the given error on the first call."""

    def __init__(self, message: str) -> None:
        super().__init__()
        self._message = message

    async def complete(self, req: Any):  # type: ignore[override]
        self.calls.append(req)
        raise RuntimeError(self._message)
        yield  # pragma: no cover - makes this an async generator


RATE_LIMIT = "429 Too Many Requests: rate limit exceeded, retry later"
NO_KEY = "no api key configured for this provider"
BILLING = "insufficient_quota: your credit balance is depleted"


def test_the_error_messages_used_below_classify_as_intended() -> None:
    classify = brain_manager._classify_provider_error
    assert classify(RATE_LIMIT, default="call_fail") == "rate_limit"
    assert classify(NO_KEY, default="init_fail") == "missing_key"
    assert classify(BILLING, default="call_fail") == "account_blocked"


# ---------------------------------------------------------------------------
# Pre-call budget gate
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("flags", "prefix"),
    [
        ({"cooldown": True}, "Cost cooldown"),
        ({"task": True}, "The task budget"),
        ({"day": True}, "The daily budget"),
    ],
)
async def test_budget_gate_answers_before_any_brain_is_built(flags, prefix) -> None:
    rig = _Rig()
    rig.mgr._cost_meter = _Meter(**flags)  # type: ignore[assignment]
    rig.brains[A] = _text("must not run")
    rig.chain(A)

    reply = await rig.mgr.generate("tell me something", use_history=True)

    assert reply.startswith(prefix)
    assert rig.get_brain_calls == []
    assert rig.mgr._history == [], "a budget refusal is not recorded in history"
    assert rig.of(ResponseGenerated) == []
    assert rig.mgr._last_turn_all_failed is False


# ---------------------------------------------------------------------------
# Chain: empty, init failure, call failure, fall-through
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_empty_chain_speaks_the_provider_down_apology() -> None:
    rig = _Rig()
    rig.chain()

    reply = await rig.mgr.generate("hello", use_history=True)

    assert reply.strip()
    assert rig.mgr._last_turn_all_failed is True
    assert [e.text for e in rig.of(ResponseGenerated)] == [reply]
    assert rig.mgr._history == [], "the apology never enters conversation history"
    assert rig.of(BrainTurnCompleted) == []


@pytest.mark.asyncio
async def test_missing_key_at_init_dead_lists_the_provider_and_falls_through() -> None:
    rig = _Rig()
    rig.brains[A] = RuntimeError(NO_KEY)
    rig.brains[B] = _text("answer from b")
    rig.chain(A, B)

    reply = await rig.mgr.generate("hello", use_history=True)

    assert reply == "answer from b"
    assert A[0] in rig.mgr._dead_providers
    assert rig.mgr._last_turn_all_failed is False
    completed = rig.of(BrainTurnCompleted)
    assert [(e.provider, e.model) for e in completed] == [B]
    assert [(e.provider, e.model) for e in rig.of(BrainTurnStarted)] == [B]
    assert rig.mgr._active_turn_identity_last == B
    assert [m.content for m in rig.mgr._history] == ["hello", "answer from b"]


@pytest.mark.asyncio
async def test_dead_listed_provider_is_skipped_without_building_its_brain() -> None:
    rig = _Rig()
    rig.mgr._dead_providers.add(A[0])
    rig.brains[A] = _text("must not run")
    rig.brains[B] = _text("answer from b")
    rig.chain(A, B)

    assert await rig.mgr.generate("hello", use_history=False) == "answer from b"
    assert [c[:2] for c in rig.get_brain_calls] == [B]


@pytest.mark.asyncio
async def test_a_model_that_took_a_billing_rejection_is_skipped_this_turn() -> None:
    rig = _Rig()
    rig.mgr._dead_provider_models.add(A)
    rig.brains[A] = _text("must not run")
    rig.brains[B] = _text("answer from b")
    rig.chain(A, B)

    assert await rig.mgr.generate("hello", use_history=False) == "answer from b"
    assert [c[:2] for c in rig.get_brain_calls] == [B]


@pytest.mark.asyncio
async def test_a_rate_limited_provider_is_skipped_and_its_cooldown_is_kept() -> None:
    rig = _Rig()
    rig.mgr._rate_tracker.mark_rate_limited(*A)
    rig.brains[A] = _text("must not run")
    rig.brains[B] = _text("answer from b")
    rig.chain(A, B)

    assert await rig.mgr.generate("hello", use_history=False) == "answer from b"
    assert [c[:2] for c in rig.get_brain_calls] == [B]


@pytest.mark.asyncio
async def test_rate_limit_during_the_call_starts_a_cooldown_and_falls_through() -> None:
    rig = _Rig()
    boom = _Boom(RATE_LIMIT)
    rig.brains[A] = boom
    rig.brains[B] = _text("answer from b")
    rig.chain(A, B)

    reply = await rig.mgr.generate("hello", use_history=False)

    assert reply == "answer from b"
    assert len(boom.calls) == 1
    assert rig.mgr._rate_tracker.is_available(*A) is False
    assert A[0] not in rig.mgr._dead_providers


@pytest.mark.asyncio
async def test_billing_rejection_with_another_model_left_is_model_scoped() -> None:
    rig = _Rig()
    rig.brains[A] = _Boom(BILLING)
    rig.brains[A2] = _text("answer from a2")
    rig.chain(A, A2)

    reply = await rig.mgr.generate("hello", use_history=False)

    assert reply == "answer from a2"
    assert A in rig.mgr._dead_provider_models
    assert A[0] not in rig.mgr._dead_providers


@pytest.mark.asyncio
async def test_billing_rejection_with_no_model_left_dead_lists_the_provider() -> None:
    rig = _Rig()
    rig.brains[A] = _Boom(BILLING)
    rig.brains[B] = _text("answer from b")
    rig.chain(A, B)

    reply = await rig.mgr.generate("hello", use_history=False)

    assert reply == "answer from b"
    assert A[0] in rig.mgr._dead_providers
    assert A not in rig.mgr._dead_provider_models


@pytest.mark.asyncio
async def test_an_empty_answer_falls_through_to_the_next_provider() -> None:
    rig = _Rig()
    empty = _text("   ")
    rig.brains[A] = empty
    rig.brains[B] = _text("answer from b")
    rig.chain(A, B)

    reply = await rig.mgr.generate("hello", use_history=False)

    assert reply == "answer from b"
    assert len(empty.calls) == 1
    assert [e.provider for e in rig.of(BrainTurnCompleted)] == [B[0]]


@pytest.mark.asyncio
async def test_every_provider_failing_flags_the_turn_and_speaks_the_apology() -> None:
    rig = _Rig()
    rig.brains[A] = _Boom("connection reset by peer")
    rig.brains[B] = RuntimeError(NO_KEY)
    rig.chain(A, B)

    reply = await rig.mgr.generate("hello", use_history=True)

    assert reply.strip()
    assert rig.mgr._last_turn_all_failed is True
    assert [e.text for e in rig.of(ResponseGenerated)] == [reply]
    assert rig.mgr._history == []
    assert rig.of(BrainTurnCompleted) == []


@pytest.mark.asyncio
async def test_a_picked_turn_that_fails_marks_the_receipt_and_keeps_dead_lists_clean() -> None:
    rig = _Rig()
    rig.brains[A] = _Boom(BILLING)
    rig.chain(A)
    pick = TurnOverride(provider=A[0], model=A[1], credential_scope="chat-1")

    reply = await rig.mgr.generate("hello", use_history=False, turn_override=pick)

    assert reply.strip()
    assert pick.receipt.provider_down is True
    assert pick.receipt.provider_down_cause == "account_blocked"
    assert rig.mgr._dead_providers == set()
    assert rig.get_brain_calls == [(A[0], A[1], "chat-1")], (
        "an overridden turn asks for its own credential scope"
    )


@pytest.mark.asyncio
async def test_a_picked_turn_fills_its_receipt_and_skips_the_dead_lists() -> None:
    rig = _Rig()
    rig.mgr._dead_providers.add(A[0])
    rig.brains[A] = _text("picked answer")
    rig.chain(A)
    pick = TurnOverride(provider=A[0], model=A[1])

    reply = await rig.mgr.generate("hello", use_history=False, turn_override=pick)

    assert reply == "picked answer"
    assert (pick.receipt.provider, pick.receipt.model) == A
    assert pick.receipt.finish_reason
    assert pick.receipt.guard_failure is False


@pytest.mark.asyncio
async def test_a_fallback_win_counts_the_skipped_entries_and_keeps_the_chain_order() -> None:
    rig = _Rig()
    rig.brains[A] = _Boom("connection reset by peer")
    rig.brains[B] = _text("answer from b")
    rig.chain(A, B)

    assert await rig.mgr.generate("hello", use_history=False) == "answer from b"
    assert [c[:2] for c in rig.get_brain_calls] == [A, B]
    assert rig.of(BrainProviderSwitched) == [], "only a screen turn announces a switch"


@pytest.mark.asyncio
async def test_a_known_dead_fallback_is_not_re_walked_but_the_first_entry_always_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig()
    seen: list[tuple[str, str | None]] = []

    def _dead(prov: str, model: str | None) -> bool:
        seen.append((prov, model))
        return True

    monkeypatch.setattr("dodaios.brain.seat_health.fallback_is_known_dead", _dead)
    first = _Boom("connection reset by peer")
    rig.brains[A] = first
    rig.brains[B] = _text("must not run")
    rig.chain(A, B)

    reply = await rig.mgr.generate("hello", use_history=False)

    assert reply.strip()
    assert len(first.calls) == 1
    assert seen == [B]
    assert [c[:2] for c in rig.get_brain_calls] == [A]
    assert rig.mgr._last_turn_all_failed is True


# ---------------------------------------------------------------------------
# After the chain: history, curator, honesty guards
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_history_is_trimmed_to_forty_messages() -> None:
    rig = _Rig()
    rig.brains[A] = _text("ok")
    rig.chain(A)
    from dodaios.core.protocols import BrainMessage

    rig.mgr._history = [
        BrainMessage(role="user" if i % 2 == 0 else "assistant", content=f"m{i}")
        for i in range(40)
    ]

    assert await rig.mgr.generate("one more", use_history=True) == "ok"

    assert len(rig.mgr._history) == 40
    assert [m.content for m in rig.mgr._history[-2:]] == ["one more", "ok"]
    assert rig.mgr._history[0].content == "m2"


@pytest.mark.asyncio
async def test_a_turn_without_history_leaves_the_buffer_alone() -> None:
    rig = _Rig()
    rig.brains[A] = _text("ok")
    rig.chain(A)

    assert await rig.mgr.generate("hi", use_history=False) == "ok"
    assert rig.mgr._history == []


@pytest.mark.asyncio
async def test_the_curator_gets_the_finished_turn_in_a_background_task() -> None:
    curator = _Curator()
    rig = _Rig()
    rig.mgr._curator = curator  # type: ignore[assignment]
    rig.brains[A] = _text("noted")
    rig.chain(A)

    assert await rig.mgr.generate("my cat is called Mo", use_history=False) == "noted"
    for _ in range(5):
        await asyncio.sleep(0)

    assert curator.turns == [("my cat is called Mo", "noted")]


@pytest.mark.asyncio
async def test_a_society_turn_is_not_handed_to_the_curator() -> None:
    curator = _Curator()
    rig = _Rig()
    rig.mgr._curator = curator  # type: ignore[assignment]
    rig.brains[A] = _text("noted")
    rig.chain(A)
    pick = TurnOverride(provider=A[0], model=A[1], tool_context={"tool_origin": "society"})

    assert await rig.mgr.generate("x", use_history=False, turn_override=pick) == "noted"
    for _ in range(5):
        await asyncio.sleep(0)

    assert curator.turns == []


@pytest.mark.asyncio
async def test_publish_response_false_keeps_the_public_event_back() -> None:
    rig = _Rig()
    rig.brains[A] = _text("quiet")
    rig.chain(A)

    assert await rig.mgr.generate("x", use_history=False, publish_response=False) == "quiet"
    assert rig.of(ResponseGenerated) == []


@pytest.mark.asyncio
async def test_a_mandated_tool_that_never_ran_replaces_the_answer_and_flags_the_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(tools={"wiki-recall": _Tool()})
    rig.brains[A] = _text(
        "You have 3 meetings tomorrow: 9:00 team sync, 11:30 review and 14:00 planning."
    )
    rig.chain(A)
    monkeypatch.setattr(
        rig.mgr,
        "_run_evidence_gate",
        lambda text: EvidenceVerdict(
            kind="require_tool", domain="wiki", tool_name="wiki-recall", directive="USE IT"
        ),
    )
    pick = TurnOverride(provider=A[0], model=A[1])

    reply = await rig.mgr.generate("what do I know about Mo", use_history=False,
                                   turn_override=pick)

    assert "9:00" not in reply
    assert reply.strip()
    assert pick.receipt.guard_failure is True
    assert pick.receipt.failure_reason == "mandated_tool_unfulfilled"


@pytest.mark.asyncio
async def test_a_mandated_tool_that_ran_keeps_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = _Tool()
    rig = _Rig(tools={"wiki-recall": tool})
    rig.brains[A] = FakeBrain(script=[
        [tool_call_delta("wiki-recall", {"query": "Mo"}, call_id="c1")],
        [BrainDelta(content="Mo is a cat.", finish_reason="stop")],
    ])
    rig.chain(A)
    monkeypatch.setattr(
        rig.mgr,
        "_run_evidence_gate",
        lambda text: EvidenceVerdict(
            kind="require_tool", domain="wiki", tool_name="wiki-recall", directive="USE IT"
        ),
    )

    reply = await rig.mgr.generate("what do I know about Mo", use_history=False)

    assert reply == "Mo is a cat."
    assert len(tool.calls) == 1


@pytest.mark.asyncio
async def test_an_honest_refusal_from_the_evidence_gate_ends_the_turn_before_any_brain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)
    monkeypatch.setattr(
        rig.mgr,
        "_run_evidence_gate",
        lambda text: EvidenceVerdict(kind="honest_refusal", refusal_text="I cannot see that."),
    )

    reply = await rig.mgr.generate("what is on my calendar", use_history=True)

    assert reply == "I cannot see that."
    assert rig.get_brain_calls == []
    assert [m.content for m in rig.mgr._history] == ["what is on my calendar", reply]


@pytest.mark.asyncio
async def test_a_typed_tool_marker_for_a_search_that_never_ran_is_replaced() -> None:
    rig = _Rig()
    rig.brains[A] = _text("[used tool search_web] The 9:15 train is on time.")
    rig.chain(A)
    pick = TurnOverride(provider=A[0], model=A[1])

    reply = await rig.mgr.generate("is my train on time", use_history=False,
                                   turn_override=pick)

    assert "9:15" not in reply
    assert reply.strip()
    assert pick.receipt.guard_failure is True
    assert pick.receipt.failure_reason == "unbacked_action_claim"


@pytest.mark.asyncio
async def test_a_typed_marker_for_another_tool_is_dropped_but_the_text_stays() -> None:
    rig = _Rig()
    rig.brains[A] = _text("[used tool wiki-recall] Mo is a cat.")
    rig.chain(A)

    reply = await rig.mgr.generate("who is Mo", use_history=False)

    assert "used tool" not in reply
    assert "Mo is a cat." in reply


@pytest.mark.asyncio
async def test_an_action_promise_without_execution_is_replaced_by_the_honest_line() -> None:
    rig = _Rig()
    rig.brains[A] = _text("I've just sent the email.")
    rig.chain(A)
    pick = TurnOverride(provider=A[0], model=A[1])

    reply = await rig.mgr.generate("send the email", use_history=False,
                                   turn_override=pick)

    assert reply == action_not_started_phrase("en")
    assert pick.receipt.guard_failure is True


# ---------------------------------------------------------------------------
# Early intercepts that answer before any provider is built
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_cancel_phrase_answers_and_records_the_turn() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)

    reply = await rig.mgr.generate("stop everything", use_history=True)

    assert rig.get_brain_calls == []
    assert [m.content for m in rig.mgr._history] == ["stop everything", reply]


@pytest.mark.asyncio
async def test_a_depth_override_sets_the_forced_level_and_answers() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)
    rig.mgr._detect_depth_override = lambda text: "deep"  # type: ignore[method-assign]

    reply = await rig.mgr.generate("think harder", use_history=True)

    assert rig.mgr._force_level == "deep"
    assert rig.get_brain_calls == []
    assert [m.content for m in rig.mgr._history] == ["think harder", reply]


@pytest.mark.asyncio
async def test_a_provider_switch_phrase_is_applied_and_answered() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)
    applied: list[str] = []

    async def _apply(word: str) -> str:
        applied.append(word)
        return "switched"

    rig.mgr._detect_switch_intent = lambda text: "gemini"  # type: ignore[method-assign]
    rig.mgr._apply_main_provider_switch = _apply  # type: ignore[method-assign]

    assert await rig.mgr.generate("switch to gemini", use_history=True) == "switched"
    assert applied == ["gemini"]
    assert rig.get_brain_calls == []


@pytest.mark.asyncio
async def test_an_empty_switch_confirmation_lets_the_turn_carry_on() -> None:
    rig = _Rig()
    rig.brains[A] = _text("normal answer")
    rig.chain(A)

    async def _apply(word: str) -> str:
        return ""

    rig.mgr._detect_switch_intent = lambda text: "gemini"  # type: ignore[method-assign]
    rig.mgr._apply_main_provider_switch = _apply  # type: ignore[method-assign]

    assert await rig.mgr.generate("switch to gemini", use_history=False) == "normal answer"


@pytest.mark.asyncio
async def test_a_language_switch_phrase_is_applied_and_answered() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)
    rig.mgr._detect_language_switch_intent = lambda text: "en"  # type: ignore[method-assign]
    rig.mgr._apply_reply_language_switch = lambda code: f"now {code}"  # type: ignore[method-assign]

    assert await rig.mgr.generate("speak English", use_history=False) == "now en"
    assert rig.get_brain_calls == []


@pytest.mark.asyncio
async def test_a_subagent_switch_phrase_is_applied_and_answered() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)

    async def _apply(word: str) -> str:
        return f"sub {word}"

    rig.mgr._detect_subagent_switch_intent = lambda text: "codex"  # type: ignore[method-assign]
    rig.mgr._apply_subagent_provider_switch = _apply  # type: ignore[method-assign]

    assert await rig.mgr.generate("sub-agent provider codex", use_history=False) == "sub codex"


@pytest.mark.asyncio
async def test_an_addressed_agentic_ide_pane_outranks_every_switch_gate() -> None:
    rig = _Rig()
    rig.brains[A] = _text("normal answer")
    rig.chain(A)
    rig.mgr._agentic_ide_owns_turn = lambda text: True  # type: ignore[method-assign]
    rig.mgr._detect_switch_intent = lambda text: "gemini"  # type: ignore[method-assign]
    rig.mgr._detect_language_switch_intent = lambda text: "en"  # type: ignore[method-assign]
    rig.mgr._detect_subagent_switch_intent = lambda text: "codex"  # type: ignore[method-assign]
    rig.mgr._detect_depth_override = lambda text: "deep"  # type: ignore[method-assign]

    assert await rig.mgr.generate("tell Kai to look", use_history=False) == "normal answer"
    assert rig.mgr._force_level is None


@pytest.mark.asyncio
async def test_a_mission_status_question_goes_to_the_registered_handler() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)
    asked: list[str | None] = []

    async def _status(mission_id: str | None) -> str:
        asked.append(mission_id)
        return "still running"

    async def _cancel(mission_id: str | None) -> str:
        return "cancelled"

    rig.mgr.set_mission_command_handlers(status_fn=_status, cancel_fn=_cancel)

    reply = await rig.mgr.generate("is it still running", use_history=True)

    assert reply == "still running"
    assert len(asked) == 1
    assert [m.content for m in rig.mgr._history] == ["is it still running", reply]


@pytest.mark.asyncio
async def test_a_society_inventory_answer_is_recorded_and_returned() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)

    async def _fast(text: str, *, trace_id: Any) -> str:
        return "three agents"

    rig.mgr._run_society_inventory_fast_path = _fast  # type: ignore[method-assign]

    assert await rig.mgr.generate("who is on the team", use_history=True) == "three agents"
    assert rig.get_brain_calls == []


@pytest.mark.asyncio
async def test_a_navigation_fast_path_answer_ends_the_turn() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)

    async def _nav(text: str, *, trace_id: Any) -> str:
        return "opened it"

    rig.mgr._run_navigation_fast_path = _nav  # type: ignore[method-assign]

    assert await rig.mgr.generate("go to settings", use_history=True) == "opened it"
    assert rig.get_brain_calls == []


@pytest.mark.asyncio
async def test_a_force_spawn_answer_ends_the_turn_and_is_remembered() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)

    async def _spawn(text: str, *, trace_id: Any, source_layer: Any) -> str:
        return "I started a worker."

    rig.mgr._force_spawn_worker = _spawn  # type: ignore[method-assign]

    reply = await rig.mgr.generate("research the market in depth", use_history=True)

    assert reply == "I started a worker."
    assert rig.get_brain_calls == []
    assert [m.content for m in rig.mgr._history] == ["research the market in depth", reply]


@pytest.mark.asyncio
async def test_an_unsupported_intent_refusal_ends_the_turn() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)
    rig.mgr._check_unsupported_intent = lambda text: "I cannot do that."  # type: ignore[method-assign]

    assert await rig.mgr.generate("fly me to the moon", use_history=True) == "I cannot do that."
    assert rig.get_brain_calls == []


@pytest.mark.asyncio
async def test_a_pending_voice_confirmation_is_resumed_before_everything_else() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)
    from dodaios.brain.manager import _PendingVoiceConfirm

    resumed: list[str] = []

    async def _resume(text: str) -> str:
        resumed.append(text)
        return "done, it is sent"

    rig.mgr._pending_voice_confirm = object.__new__(_PendingVoiceConfirm)
    rig.mgr._resume_voice_confirm = _resume  # type: ignore[method-assign]

    # Only a caller that can ask for a yes can give one (tests/unit/brain/test_channel_turns.py).
    reply = await rig.mgr.generate("ja", use_history=True, allow_voice_confirm=True)
    assert reply == "done, it is sent"
    assert resumed == ["ja"]
    assert rig.get_brain_calls == []


# ---------------------------------------------------------------------------
# Per-turn state
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_turn_resets_the_per_turn_flags_it_does_not_set() -> None:
    rig = _Rig()
    rig.mgr._last_turn_all_failed = True
    rig.mgr._last_turn_suppressed = True
    rig.mgr._last_turn_executed_action_tool = True
    rig.brains[A] = _text("fine")
    rig.chain(A)

    assert await rig.mgr.generate("hello", use_history=False) == "fine"

    assert rig.mgr._last_turn_all_failed is False
    assert rig.mgr._last_turn_suppressed is False
    assert rig.mgr._last_turn_executed_action_tool is False


@pytest.mark.asyncio
async def test_a_tool_round_runs_the_tool_once_and_meters_the_usage() -> None:
    tool = _Tool()
    meter = _Meter()
    rig = _Rig(tools={"wiki-recall": tool})
    rig.mgr._cost_meter = meter  # type: ignore[assignment]
    rig.brains[A] = FakeBrain(script=[
        [tool_call_delta("wiki-recall", {"query": "x"}, call_id="c1")],
        [BrainDelta(content="all done", finish_reason="stop")],
    ])
    rig.chain(A)

    assert await rig.mgr.generate("look it up", use_history=False) == "all done"

    assert len(tool.calls) == 1
    assert meter.started == [A]


# ---------------------------------------------------------------------------
# Mandates, surfaces and the remaining fast paths
# ---------------------------------------------------------------------------


class _Stub:
    """A benign tool with a given name."""

    description = "stub"
    risk_tier = "safe"
    schema: dict = {"type": "object", "properties": {}}

    def __init__(self, name: str) -> None:
        self.name = name

    async def execute(self, args: dict, ctx: ExecutionContext) -> ToolResult:
        return ToolResult(success=True, output="ok")


def _stubs(*names: str) -> dict[str, _Stub]:
    return {n: _Stub(n) for n in names}


def _watch_dispatch(rig: _Rig) -> dict[str, Any]:
    """Record the per-turn evidence state and tool surface at dispatcher build time."""
    seen: dict[str, Any] = {}
    original = rig.mgr._build_dispatcher

    def _build(brain: Any, **kwargs: Any) -> Any:
        seen["tool"] = rig.mgr._evidence_required_tool
        seen["directive"] = rig.mgr._evidence_directive
        seen["is_write"] = rig.mgr._evidence_required_is_write
        seen["domain"] = rig.mgr._evidence_required_domain
        seen["tools"] = sorted(kwargs.get("tools_override") or {})
        seen["kwargs"] = {k: v for k, v in kwargs.items() if k != "tools_override"}
        return original(brain, **kwargs)

    rig.mgr._build_dispatcher = _build  # type: ignore[method-assign]
    return seen


@pytest.mark.asyncio
async def test_an_ide_close_fast_path_answer_ends_the_turn() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)

    async def _close(text: str, *, trace_id: Any) -> str:
        return "closed three terminals"

    rig.mgr._run_agentic_ide_close_fast_path = _close  # type: ignore[method-assign]

    assert await rig.mgr.generate("close all terminals", use_history=True) == (
        "closed three terminals"
    )
    assert rig.get_brain_calls == []
    assert [m.content for m in rig.mgr._history][-1] == "closed three terminals"


@pytest.mark.asyncio
async def test_an_ide_spawn_fast_path_answer_ends_the_turn() -> None:
    rig = _Rig()
    rig.brains[A] = _text("must not run")
    rig.chain(A)

    async def _spawn(text: str, *, trace_id: Any) -> str:
        return "opened five panes"

    rig.mgr._run_agentic_ide_spawn_fast_path = _spawn  # type: ignore[method-assign]

    assert await rig.mgr.generate("spawn five terminals", use_history=True) == (
        "opened five panes"
    )
    assert rig.get_brain_calls == []


@pytest.mark.asyncio
async def test_a_conversational_turn_does_not_force_the_read_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(tools=_stubs("wiki-recall"))
    rig.brains[A] = _text("Sounds like a plan.")
    rig.chain(A)
    seen = _watch_dispatch(rig)
    monkeypatch.setattr(
        rig.mgr, "_run_evidence_gate",
        lambda text: EvidenceVerdict(
            kind="require_tool", domain="wiki", tool_name="wiki-recall", directive="USE IT"
        ),
    )
    monkeypatch.setattr(brain_manager, "_is_opinion_advice_question", lambda text: True)

    assert await rig.mgr.generate("what do you think", use_history=False) == (
        "Sounds like a plan."
    )
    assert seen["tool"] == ""
    assert seen["directive"] == ""


@pytest.mark.asyncio
async def test_a_required_read_tool_is_mandated_for_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(tools=_stubs("wiki-recall"))
    rig.brains[A] = _text("anything")
    rig.chain(A)
    seen = _watch_dispatch(rig)
    monkeypatch.setattr(
        rig.mgr, "_run_evidence_gate",
        lambda text: EvidenceVerdict(
            kind="require_tool", domain="wiki", tool_name="wiki-recall", directive="USE IT"
        ),
    )
    monkeypatch.setattr(brain_manager, "_is_opinion_advice_question", lambda text: False)

    await rig.mgr.generate("show my notes", use_history=False)

    assert (seen["tool"], seen["directive"], seen["domain"]) == ("wiki-recall", "USE IT", "wiki")
    assert seen["is_write"] is False


@pytest.mark.asyncio
async def test_a_save_request_mandates_the_write_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig(tools=_stubs("remember"))
    rig.brains[A] = _text("Saved.")
    rig.chain(A)
    seen = _watch_dispatch(rig)
    monkeypatch.setattr(
        "dodaios.brain.contact_intent.resolve_save_mandate",
        lambda text: ("remember", "SAVE IT"),
    )

    await rig.mgr.generate("remember that Mo is a cat", use_history=False)

    assert (seen["tool"], seen["directive"], seen["is_write"]) == ("remember", "SAVE IT", True)


@pytest.mark.asyncio
async def test_a_local_outcome_request_mandates_the_shell_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(tools=_stubs("run_shell"))
    rig.brains[A] = _text("Done.")
    rig.chain(A)
    seen = _watch_dispatch(rig)
    monkeypatch.setattr(
        "dodaios.brain.local_outcome_gate.resolve_local_outcome_mandate",
        lambda text: ("run_shell", "RUN IT"),
    )

    await rig.mgr.generate("make a folder on the desktop", use_history=False)

    assert (seen["tool"], seen["directive"], seen["is_write"]) == ("run_shell", "RUN IT", True)


@pytest.mark.asyncio
async def test_a_routine_creation_request_mandates_the_society_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(tools=_stubs("society_propose_change"))
    rig.brains[A] = _text("Saved the routine.")
    rig.chain(A)
    seen = _watch_dispatch(rig)
    monkeypatch.setattr(rig.mgr, "_live_tool_names", lambda: ("society_propose_change",))
    monkeypatch.setattr("dodaios.society.routine_intent.requests_routine_creation",
                        lambda text: True)

    await rig.mgr.generate("create the routine as agreed", use_history=False)

    assert seen["tool"] == "society_propose_change"
    assert seen["domain"] == "routine"
    assert seen["is_write"] is True
    assert seen["directive"].startswith("MANDATORY THIS TURN: read society_routines")


@pytest.mark.asyncio
async def test_recurring_agent_work_mandates_the_routine_command_and_hides_create_skill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(tools=_stubs("society-create-routine", "create-skill", "wiki-recall"))
    rig.brains[A] = _text("Scheduled.")
    rig.chain(A)
    seen = _watch_dispatch(rig)
    monkeypatch.setattr(rig.mgr, "_live_tool_names", lambda: ("society-create-routine",))
    monkeypatch.setattr("dodaios.society.routine_intent.wants_agent_routine", lambda text: True)

    await rig.mgr.generate("a briefing every day at 8", use_history=False)

    assert seen["tool"] == "society-create-routine"
    assert seen["domain"] == "routine"
    assert "create-skill" not in seen["tools"]
    assert "society-create-routine" in seen["tools"]


@pytest.mark.asyncio
async def test_contextual_live_tools_keep_the_spawn_vehicles_off_the_surface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(tools=_stubs("spawn_worker", "wiki-recall"))
    rig.brains[A] = _text("inline answer")
    rig.chain(A)
    seen = _watch_dispatch(rig)
    monkeypatch.setattr(
        rig.mgr, "_contextual_routing_state",
        lambda text, *, use_history: (text, ("wiki-recall",)),
    )
    monkeypatch.setattr(rig.mgr, "_is_explicit_heavy_request", lambda text: False)
    monkeypatch.setattr(rig.mgr, "_research_wants_artifact", lambda text: False)

    assert await rig.mgr.generate("and the other one", use_history=False) == "inline answer"
    assert "spawn_worker" not in seen["tools"]
    assert "wiki-recall" in seen["tools"]


@pytest.mark.asyncio
async def test_delegated_voice_turns_get_hard_loop_bounds_and_the_tool_model_first() -> None:
    rig = _Rig()
    rig.brains[A] = _text("A")
    rig.brains[B] = _text("B")
    rig.chain(A, B)
    seen = _watch_dispatch(rig)
    hoisted: list[list[tuple[str, str | None]]] = []

    def _hoist(chain: list[tuple[str, str | None]]) -> list[tuple[str, str | None]]:
        hoisted.append(list(chain))
        return [B, A]

    rig.mgr._hoist_tool_model = _hoist  # type: ignore[method-assign]

    assert await rig.mgr.generate("do it", use_history=False, prefer_tool_model=True) == "B"
    assert hoisted == [[A, B]]
    assert seen["kwargs"]["delegated_voice"] is True
    assert seen["kwargs"]["max_turns"] == brain_manager._DELEGATE_MAX_TURNS
    assert seen["kwargs"]["deadline_s"] == brain_manager._DELEGATE_DEADLINE_S


@pytest.mark.asyncio
async def test_an_empty_chain_with_dead_providers_still_apologises() -> None:
    rig = _Rig()
    rig.mgr._dead_providers.add("prov-x")
    rig.chain()

    reply = await rig.mgr.generate("hello", use_history=False)

    assert reply.strip()
    assert rig.mgr._last_turn_all_failed is True


@pytest.mark.asyncio
async def test_recalled_memories_ride_along_for_this_turn_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig()
    rig.brains[A] = _text("ok")
    rig.chain(A)
    seen: dict[str, Any] = {}

    async def _recall(text: str) -> str:
        return "MEMORY: Mo is a cat"

    original = rig.mgr._build_turn_context

    def _ctx() -> str:
        seen["suffix"] = rig.mgr._memory_context_suffix
        return original()

    monkeypatch.setattr(rig.mgr, "_vault_recall", _recall)
    monkeypatch.setattr(rig.mgr, "_build_turn_context", _ctx)

    assert await rig.mgr.generate("who is Mo", use_history=False) == "ok"
    assert "MEMORY: Mo is a cat" in seen["suffix"]
    assert rig.mgr._memory_context_suffix == "", "the suffix is cleared after the chain"


@pytest.mark.asyncio
async def test_a_skill_candidate_hint_rides_on_the_turn_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig()
    brain = _text("ok")
    rig.brains[A] = brain
    rig.chain(A)
    monkeypatch.setattr(rig.mgr, "_render_skill_turn_injection", lambda text: "")
    monkeypatch.setattr(rig.mgr, "_render_skill_candidate_hint", lambda text="": "HINT: skill x")

    assert await rig.mgr.generate("run my morning thing", use_history=False) == "ok"
    sent = "\n".join(str(m.content) for m in brain.calls[0].messages)
    assert "HINT: skill x" in sent


@pytest.mark.asyncio
async def test_a_failing_pointer_lookup_never_crashes_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig()
    rig.brains[A] = _text("ok")
    rig.chain(A)

    async def _boom() -> tuple[str, None]:
        raise RuntimeError("pointer probe failed")

    monkeypatch.setattr(
        rig.mgr, "_start_pointer_task",
        lambda text, smalltalk: asyncio.ensure_future(_boom()),
    )

    assert await rig.mgr.generate("hello", use_history=False) == "ok"


@pytest.mark.asyncio
async def test_a_billing_error_at_init_dead_lists_the_provider() -> None:
    rig = _Rig()
    rig.brains[A] = RuntimeError(BILLING)
    rig.brains[B] = _text("answer from b")
    rig.chain(A, B)

    assert await rig.mgr.generate("hello", use_history=False) == "answer from b"
    assert A[0] in rig.mgr._dead_providers


@pytest.mark.asyncio
async def test_usage_of_the_winning_call_is_metered() -> None:
    meter = _Meter()
    rig = _Rig()
    rig.mgr._cost_meter = meter  # type: ignore[assignment]
    rig.brains[A] = FakeBrain(script=[[
        BrainDelta(content="hi", finish_reason="stop",
                   usage={"input_tokens": 10, "output_tokens": 5, "cache_hit_tokens": 2}),
    ]])
    rig.chain(A)

    assert await rig.mgr.generate("hello", use_history=False) == "hi"

    assert len(meter.records) == 1
    record = meter.records[0]
    assert (record.provider, record.model) == A
    assert (record.tokens_in, record.tokens_out, record.tokens_cache_hit) == (10, 5, 2)
    done = rig.of(BrainTurnCompleted)[0]
    assert (done.tokens_in, done.tokens_out, done.tokens_cached) == (10, 5, 2)


class _DeferredAgg:
    text = "Shall I send it?"
    tool_calls: list = []
    finish_reason = "voice_confirm_pending"
    usage = None
    executed_tool_names: set = set()
    voice_confirm = {"tool": "send", "args": {}}


@pytest.mark.asyncio
async def test_a_deferred_consequential_tool_arms_the_confirmation_and_asks() -> None:
    rig = _Rig()
    rig.brains[A] = _text("unused")
    rig.chain(A)
    armed: list[tuple[Any, str]] = []

    class _Disp:
        async def dispatch(self, *args: Any, **kwargs: Any) -> _DeferredAgg:
            return _DeferredAgg()

    rig.mgr._build_dispatcher = lambda brain, **kw: _Disp()  # type: ignore[method-assign]
    rig.mgr._arm_voice_confirm = lambda d, text: armed.append((d, text))  # type: ignore[method-assign]

    reply = await rig.mgr.generate("send the mail", use_history=True, allow_voice_confirm=True)

    assert reply == "Shall I send it?"
    assert armed == [({"tool": "send", "args": {}}, "send the mail")]
    assert [m.content for m in rig.mgr._history] == ["send the mail", reply]


@pytest.mark.asyncio
async def test_a_prefetched_search_backs_a_typed_search_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(tools=_stubs("search_web"))
    rig.brains[A] = _text("[used tool search_web] The 9:15 train is on time.")
    rig.chain(A)
    monkeypatch.setattr(
        "dodaios.brain.public_fact_gate.public_fact_search_directive",
        lambda *a, **k: "SEARCH FIRST",
    )
    monkeypatch.setattr(
        "dodaios.brain.public_fact_gate.public_fact_search_query", lambda *a, **k: "train 9:15"
    )

    async def _prefetch(query: str, *, trace_id: Any) -> dict:
        return {"query": query, "results": [{"title": "t", "snippet": "s"}]}

    monkeypatch.setattr("dodaios.brain.public_fact_gate.prefetch_public_fact_evidence", _prefetch)
    monkeypatch.setattr(
        "dodaios.brain.public_fact_gate.public_fact_evidence_directive", lambda ev: "EVIDENCE"
    )

    reply = await rig.mgr.generate("is my train on time", use_history=False)

    assert "9:15 train is on time" in reply
    assert "used tool" not in reply


@pytest.mark.asyncio
@pytest.mark.parametrize(("stand_downs_allowed", "dispatches"), [(False, 0), (True, 1)])
async def test_an_inferred_skill_match_yields_to_any_local_action_plan(
    monkeypatch: pytest.MonkeyPatch, stand_downs_allowed: bool, dispatches: int
) -> None:
    from types import SimpleNamespace

    from dodaios.brain.local_action_gate import LocalActionMode

    rig = _Rig()
    rig.brains[A] = _text("brain answer")
    rig.chain(A)
    dispatched: list[str] = []

    async def _mission(text: str, *, trace_id: Any) -> None:
        dispatched.append(text)

    async def _no_local(text: str, *, trace_id: Any) -> None:
        return None

    monkeypatch.setattr(rig.mgr, "_match_skill_for_turn", lambda text: SimpleNamespace(name="s"))
    monkeypatch.setattr(rig.mgr, "_skill_stand_downs_allowed", lambda: stand_downs_allowed)
    monkeypatch.setattr(rig.mgr, "_maybe_dispatch_skill_mission", _mission)
    monkeypatch.setattr(rig.mgr, "_run_local_action_fast_path", _no_local)
    monkeypatch.setattr(rig.mgr, "_is_explicit_heavy_request", lambda text: False)
    monkeypatch.setattr(
        brain_manager, "match_local_action",
        lambda *a, **k: SimpleNamespace(mode=LocalActionMode.UNSUPPORTED),
    )

    assert await rig.mgr.generate("open discord", use_history=False) == "brain answer"
    assert len(dispatched) == dispatches


# ---------------------------------------------------------------------------
# Cancellation: hanging up is a hard stop
# ---------------------------------------------------------------------------


class _Hang(FakeBrain):
    """A brain whose stream signals it has started, then never finishes."""

    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()

    async def complete(self, req: Any):  # type: ignore[override]
        self.calls.append(req)
        self.started.set()
        await asyncio.Event().wait()
        yield BrainDelta(content="never")  # pragma: no cover


def _ledger_spy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    from dodaios.brain import provider_health_ledger as ledger

    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(ledger, "record_failure", lambda *a, **k: calls.append(("fail", a[0])))
    monkeypatch.setattr(ledger, "record_success", lambda *a, **k: calls.append(("ok", a[0])))
    return calls


@pytest.mark.asyncio
async def test_cancelling_a_running_dispatch_is_a_hard_stop_and_the_manager_stays_usable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger_calls = _ledger_spy(monkeypatch)
    rig = _Rig()
    first = _Hang()
    second = _text("must not run")
    rig.brains[A] = first
    rig.brains[B] = second
    rig.chain(A, B)

    task = asyncio.create_task(rig.mgr.generate("hello", use_history=True))
    await asyncio.wait_for(first.started.wait(), timeout=30)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert len(first.calls) == 1
    assert second.calls == []
    assert [c[:2] for c in rig.get_brain_calls] == [A]
    assert rig.mgr._history == []
    assert rig.of(ResponseGenerated) == []
    assert rig.of(BrainTurnCompleted) == []
    assert ledger_calls == []
    assert rig.mgr._dead_providers == set()
    assert rig.mgr._dead_provider_models == set()
    assert rig.mgr._rate_tracker.is_available(*A) is True
    assert rig.mgr._last_turn_all_failed is False

    # A normal turn on the same manager carries nothing over from the cancelled one.
    rig.events.clear()
    rig.get_brain_calls.clear()
    rig.brains[A] = _text("fresh answer")
    assert await rig.mgr.generate("again", use_history=True) == "fresh answer"
    assert [m.content for m in rig.mgr._history] == ["again", "fresh answer"]
    assert [e.text for e in rig.of(ResponseGenerated)] == ["fresh answer"]
    assert [(e.provider, e.model) for e in rig.of(BrainTurnCompleted)] == [A]
    assert [c[:2] for c in rig.get_brain_calls] == [A]
    assert second.calls == []
    assert ledger_calls == [("ok", A[0])]
    assert rig.mgr._last_turn_all_failed is False


@pytest.mark.asyncio
async def test_cancelling_before_the_provider_chain_starts_calls_no_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger_calls = _ledger_spy(monkeypatch)
    entered = asyncio.Event()

    async def _stuck_refresh(manager: Any) -> None:
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("dodaios.brain.tool_surface.reconcile_tool_surface_async", _stuck_refresh)
    rig = _Rig()
    brain = _text("must not run")
    rig.brains[A] = brain
    rig.chain(A)

    task = asyncio.create_task(rig.mgr.generate("hello", use_history=True))
    await asyncio.wait_for(entered.wait(), timeout=30)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert brain.calls == []
    assert rig.get_brain_calls == []
    assert rig.mgr._history == []
    assert rig.of(ResponseGenerated) == []
    assert ledger_calls == []
