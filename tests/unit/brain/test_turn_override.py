"""The per-turn override: a caller-picked brain that never moves the live one.

The typed chat picks provider / model / effort per chat. The first attempt at
that (2026-08-24, reverted) switched the manager's active brain for the pick,
so the voice changed provider as a side effect. These tests pin the contract
of the replacement (``dodaios/brain/turn_override.py``): the chain is exactly
the pick, the pick runs on its own cached instance, the effort and tool
context reach the request, and every piece of manager state a voice turn
reads is untouched afterwards.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.brain.manager import _TURN_OVERRIDE, BrainManager
from dodaios.brain.turn_override import TurnOverride, TurnReceipt
from dodaios.core.bus import EventBus
from dodaios.core.config import BrainProviderConfig, JarvisConfig
from tests.fixtures.brain.fake_brain import FakeBrain

TALKER = "openrouter"
TALKER_MODEL = "openrouter-model"
PICK = "openai"
PICK_MODEL = "gpt-x"


def _manager() -> BrainManager:
    cfg = JarvisConfig()
    cfg.brain.routing.intelligent_router = True
    cfg.brain.primary = TALKER
    cfg.brain.providers[TALKER] = BrainProviderConfig(model=TALKER_MODEL, deep_model=TALKER_MODEL)
    mgr = BrainManager(config=cfg, bus=EventBus(), tools={})
    mgr._registry._loaded = True
    return mgr


def _seed(
    mgr: BrainManager, *, scoped_text: str, unscoped_text: str = "WRONG_SEAT"
) -> tuple[FakeBrain, FakeBrain]:
    """The pick twice: the chat's scoped instance and the voice's unscoped one."""
    scoped = FakeBrain(text_response=scoped_text)
    unscoped = FakeBrain(text_response=unscoped_text)
    mgr._brain_cache[(f"{PICK}@agent", PICK_MODEL)] = scoped
    mgr._brain_cache[(PICK, PICK_MODEL)] = unscoped
    return scoped, unscoped


class _Tool:
    description = "Test-only tool; no tool execution is expected."
    def __init__(self, name: str, risk_tier: str = "safe") -> None:
        self.name = name
        self.risk_tier = risk_tier
        self.schema: dict[str, Any] = {}


class _FailingBrain(FakeBrain):
    """A brain whose failure carries the provider-shaped message under test."""

    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message

    async def complete(self, req: Any):  # type: ignore[no-untyped-def]
        self.calls.append(req)
        raise RuntimeError(self.message)
        yield  # pragma: no cover — makes this an async generator


# ------------------------------------------------------------------ chain


def test_override_chain_starts_with_the_pick_then_walks_spare_providers(monkeypatch) -> None:
    """A quota-refused pick is recovered, never immediately turned into a user error."""
    _no_stored_keys(monkeypatch)
    monkeypatch.setattr(
        "dodaios.brain.app_control.is_credential_present",
        lambda spec: spec.id in {"openai", "gemini"},
    )
    mgr = _manager()
    mgr._config.brain.providers[PICK] = BrainProviderConfig(
        model=PICK_MODEL, deep_model="gpt-deep"
    )
    mgr._config.brain.providers["gemini"] = BrainProviderConfig(
        model="gemini-flash", deep_model="gemini-pro"
    )
    mgr._registry._classes = {"openai": object, "gemini": object}  # type: ignore[attr-defined]
    _seed(mgr, scoped_text="x")
    mgr._turn_substantive = True
    token = _TURN_OVERRIDE.set(TurnOverride(provider=PICK, model=PICK_MODEL))
    try:
        chain = mgr._build_fallback_chain("deep")
    finally:
        _TURN_OVERRIDE.reset(token)
    assert chain == [
        (PICK, PICK_MODEL),
        (PICK, "gpt-deep"),
        ("gemini", "gemini-pro"),
    ]
    assert mgr._router_lead_key is None



def _no_stored_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dodaios.core.config.get_provider_secret", lambda _provider: None)
    monkeypatch.setattr("dodaios.core.config.get_jarvis_agent_secret", lambda _provider: None)


def test_override_chain_keeps_spares_lazy_until_the_pick_fails(monkeypatch) -> None:
    """Chain construction does not pay keyring or CLI probes before they are needed."""
    _no_stored_keys(monkeypatch)
    monkeypatch.setattr(
        "dodaios.brain.app_control.is_credential_present",
        lambda spec: spec.id == "gemini",
    )
    mgr = _manager()
    mgr._config.brain.providers[PICK] = BrainProviderConfig(model=PICK_MODEL)
    mgr._config.brain.providers["gemini"] = BrainProviderConfig(model="gemini-flash")
    mgr._config.brain.providers["openrouter"] = BrainProviderConfig(model="openrouter-fast")
    mgr._registry._classes = {  # type: ignore[attr-defined]
        "openai": object,
        "gemini": object,
        "openrouter": object,
    }
    token = _TURN_OVERRIDE.set(TurnOverride(provider=PICK, model=PICK_MODEL))
    try:
        chain = mgr._build_fallback_chain("fast")
    finally:
        _TURN_OVERRIDE.reset(token)
    assert (PICK, PICK_MODEL) in chain
    assert ("gemini", "gemini-flash") in chain
    # The unconfigured spare stays in the static plan; the lazy chain-entry
    # probe skips it only if the walk actually reaches it.
    assert ("openrouter", "openrouter-fast") in chain


@pytest.mark.asyncio
async def test_an_uncredentialled_spare_is_never_instantiated(monkeypatch) -> None:
    """The lazy skip is behavior, not just ordering: Vertex costs no client build."""
    _no_stored_keys(monkeypatch)
    monkeypatch.setattr(
        "dodaios.brain.app_control.is_credential_present",
        lambda spec: spec.id == "gemini",
    )
    mgr = _manager()
    mgr._config.brain.providers[PICK] = BrainProviderConfig(model=PICK_MODEL)
    mgr._config.brain.providers["vertex"] = BrainProviderConfig(model="vertex-flash")
    mgr._config.brain.providers["gemini"] = BrainProviderConfig(model="gemini-flash")
    mgr._registry._classes = {  # type: ignore[attr-defined]
        "openai": object,
        "vertex": object,
        "gemini": object,
    }
    refused = _FailingBrain("429 insufficient quota: usage limit reached")
    spare = FakeBrain(text_response="SPARE_ANSWER")
    mgr._brain_cache[(f"{PICK}@agent", PICK_MODEL)] = refused
    mgr._brain_cache[("gemini@agent", "gemini-flash")] = spare
    original_get = mgr._get_brain
    requested: list[str] = []

    def tracking_get(name: str, model: str | None = None, *, scope: str | None = None) -> Any:
        requested.append(name)
        return original_get(name, model, scope=scope)

    mgr._get_brain = tracking_get  # type: ignore[assignment]

    reply = await mgr.generate(
        "Erzähl mir bitte etwas über die Geschichte von Rom",  # i18n-allow: a substantive turn
        use_history=False,
        turn_override=TurnOverride(provider=PICK, model=PICK_MODEL),
    )

    assert "SPARE_ANSWER" in reply
    assert requested == [PICK, "gemini"]
    assert "vertex" not in requested


def test_a_subscription_pick_walks_other_subscriptions_before_metered_keys(monkeypatch) -> None:
    """A quota-exhausted plan is first replaced by another plan, not silent metered billing."""
    _no_stored_keys(monkeypatch)
    monkeypatch.setattr(
        "dodaios.brain.app_control.is_credential_present",
        lambda spec: spec.id in {"claude-cli", "codex", "openrouter"},
    )
    mgr = _manager()
    mgr._config.brain.providers["claude-cli"] = BrainProviderConfig(model="claude-plan")
    mgr._config.brain.providers["codex"] = BrainProviderConfig(model="codex-plan")
    mgr._config.brain.providers["openrouter"] = BrainProviderConfig(model="metered")
    mgr._registry._classes = {  # type: ignore[attr-defined]
        "claude-cli": object,
        "codex": object,
        "openrouter": object,
    }
    token = _TURN_OVERRIDE.set(TurnOverride(provider="claude-cli", model="claude-plan"))
    try:
        chain = mgr._build_fallback_chain("fast")
    finally:
        _TURN_OVERRIDE.reset(token)
    assert chain == [
        ("claude-cli", "claude-plan"),
        ("codex", "codex-plan"),
        ("openrouter", "metered"),
    ]

def test_override_on_a_tool_incapable_pick_adds_no_router_lead() -> None:
    mgr = _manager()
    scoped, unscoped = _seed(mgr, scoped_text="x")
    unscoped.supports_tools = False  # the capability probe reads the unscoped instance
    mgr._turn_substantive = True
    seen: dict[str, Any] = {}

    def _first(level: str, *, exclude: str | None = None) -> tuple[str, str | None]:
        seen["exclude"] = exclude
        return ("gemini", "gemini-flash")

    mgr._first_tool_capable_provider = _first  # type: ignore[assignment]
    token = _TURN_OVERRIDE.set(TurnOverride(provider=PICK, model=PICK_MODEL))
    try:
        chain = mgr._build_fallback_chain("deep")
    finally:
        _TURN_OVERRIDE.reset(token)
    assert chain == [(PICK, PICK_MODEL)]
    assert mgr._router_lead_key is None
    assert seen == {}, "fallbacks answer only after the pick itself fails"


def test_without_an_override_the_chain_is_the_classic_one() -> None:
    mgr = _manager()
    mgr._turn_substantive = False
    assert _TURN_OVERRIDE.get() is None
    chain = mgr._build_fallback_chain("fast")
    assert chain and chain[0][0] == TALKER


# --------------------------------------------------------------- generate


@pytest.mark.asyncio
async def test_override_never_moves_the_live_brain() -> None:
    """The regression that got the first attempt reverted: a chat pick changed the voice brain."""
    mgr = _manager()
    scoped, unscoped = _seed(mgr, scoped_text="PICK_ANSWER")
    active_before = mgr._active_name
    providers_before = {k: v.model for k, v in mgr._config.brain.providers.items()}
    dead_before = set(mgr._dead_providers)
    history_before = list(mgr._history)
    override = TurnOverride(provider=PICK, model=PICK_MODEL, reasoning_effort="xhigh")

    reply = await mgr.generate(
        "Erzähl mir bitte etwas über die Geschichte von Rom",  # i18n-allow: a substantive turn
        use_history=False,
        turn_override=override,
    )

    assert "PICK_ANSWER" in reply
    assert scoped.calls and unscoped.calls == [], "the answer came from the chat's own seat"
    assert scoped.calls[0].reasoning_effort == "xhigh"
    assert mgr._active_name == active_before
    assert {k: v.model for k, v in mgr._config.brain.providers.items()} == providers_before
    assert set(mgr._dead_providers) == dead_before
    assert list(mgr._history) == history_before
    assert _TURN_OVERRIDE.get() is None, "the override is reset after the turn"
    assert override.receipt.provider == PICK and override.receipt.model == PICK_MODEL
    assert override.receipt.finish_reason



@pytest.mark.asyncio
async def test_a_quota_refused_pick_is_answered_by_the_next_spare_provider(monkeypatch) -> None:
    _no_stored_keys(monkeypatch)
    monkeypatch.setattr(
        "dodaios.brain.app_control.is_credential_present",
        lambda spec: spec.id in {"openai", "gemini"},
    )
    mgr = _manager()
    mgr._config.brain.providers[PICK] = BrainProviderConfig(model=PICK_MODEL)
    mgr._config.brain.providers["gemini"] = BrainProviderConfig(model="gemini-flash")
    mgr._registry._classes = {"openai": object, "gemini": object}  # type: ignore[attr-defined]
    refused = _FailingBrain("429 insufficient quota: usage limit reached")
    spare = FakeBrain(text_response="SPARE_ANSWER")
    mgr._brain_cache[(f"{PICK}@agent", PICK_MODEL)] = refused
    mgr._brain_cache[("gemini@agent", "gemini-flash")] = spare
    override = TurnOverride(provider=PICK, model=PICK_MODEL)

    reply = await mgr.generate(
        "Erzähl mir bitte etwas über die Geschichte von Rom",  # i18n-allow: a substantive turn
        use_history=False,
        turn_override=override,
    )

    assert "SPARE_ANSWER" in reply
    assert refused.calls and spare.calls
    assert override.receipt.provider == "gemini"
    assert override.receipt.model == "gemini-flash"
    assert not override.receipt.provider_down

@pytest.mark.asyncio
async def test_a_schema_fault_in_the_pick_does_not_walk_to_another_provider(monkeypatch) -> None:
    """Deterministic prompt/schema faults stay honest; fallback is for seat exhaustion."""
    _no_stored_keys(monkeypatch)
    monkeypatch.setattr(
        "dodaios.brain.app_control.is_credential_present",
        lambda spec: spec.id in {"openai", "gemini"},
    )
    mgr = _manager()
    mgr._config.brain.providers[PICK] = BrainProviderConfig(model=PICK_MODEL)
    mgr._config.brain.providers["gemini"] = BrainProviderConfig(model="gemini-flash")
    mgr._registry._classes = {"openai": object, "gemini": object}  # type: ignore[attr-defined]
    refused = _FailingBrain("Provider returned malformed structured output")
    spare = FakeBrain(text_response="SPARE_ANSWER")
    mgr._brain_cache[(f"{PICK}@agent", PICK_MODEL)] = refused
    mgr._brain_cache[("gemini@agent", "gemini-flash")] = spare

    reply = await mgr.generate(
        "Erzähl mir bitte etwas über die Geschichte von Rom",  # i18n-allow: a substantive turn
        use_history=False,
        turn_override=TurnOverride(provider=PICK, model=PICK_MODEL),
    )

    assert "SPARE_ANSWER" not in reply
    assert refused.calls and not spare.calls


@pytest.mark.asyncio
async def test_a_dead_listed_provider_still_answers_under_an_override() -> None:
    mgr = _manager()
    scoped, _ = _seed(mgr, scoped_text="STILL_HERE")
    mgr._dead_providers.add(PICK)  # the voice's key for it failed earlier this session
    reply = await mgr.generate(
        "Erzähl mir bitte etwas über die Geschichte von Rom",  # i18n-allow: a substantive turn
        use_history=False,
        turn_override=TurnOverride(provider=PICK, model=PICK_MODEL),
    )
    assert "STILL_HERE" in reply
    assert PICK in mgr._dead_providers, "and the voice's dead-list is not rewritten either"


@pytest.mark.asyncio
async def test_a_failing_override_turn_does_not_dead_list_the_provider_for_the_voice() -> None:
    mgr = _manager()
    mgr._brain_cache[(f"{PICK}@agent", PICK_MODEL)] = FakeBrain(fail_on_call=0)
    mgr._brain_cache[(PICK, PICK_MODEL)] = FakeBrain(text_response="unused")
    await mgr.generate(
        "Erzähl mir bitte etwas über die Geschichte von Rom",  # i18n-allow: a substantive turn
        use_history=False,
        turn_override=TurnOverride(provider=PICK, model=PICK_MODEL),
    )
    assert PICK not in mgr._dead_providers
    assert (PICK, PICK_MODEL) not in mgr._dead_provider_models


class _RejectedKeyBrain(FakeBrain):
    """The chat seat's own key is rejected — with a real provider-shaped 401."""

    async def complete(self, req: Any):  # type: ignore[no-untyped-def]
        raise RuntimeError("Error code: 401 - invalid x-api-key")
        yield  # pragma: no cover — makes this an async generator


@pytest.mark.asyncio
@pytest.mark.parametrize("seat", ["answers", "rejects"])
async def test_an_override_turn_never_writes_the_brain_tabs_health(seat: str) -> None:
    """A chat runs on its own credential scope and model: its bad key must not
    paint the Brain tab red, and its good key must not erase a real bad_key."""
    from dodaios.brain import provider_health_ledger as ledger

    mgr = _manager()
    ledger.get_ledger().record(PICK, ledger.MODALITY_BRAIN, "bad_key")  # the voice's truth
    scoped = FakeBrain(text_response="CHAT") if seat == "answers" else _RejectedKeyBrain()
    mgr._brain_cache[(f"{PICK}@agent", PICK_MODEL)] = scoped
    mgr._brain_cache[(PICK, PICK_MODEL)] = FakeBrain(text_response="unused")

    await mgr.generate(
        "Erzähl mir bitte etwas über die Geschichte von Rom",  # i18n-allow: a substantive turn
        use_history=False,
        turn_override=TurnOverride(provider=PICK, model=PICK_MODEL),
    )

    outcome = ledger.get_ledger().get(PICK, ledger.MODALITY_BRAIN)
    assert outcome is not None and outcome.status == "bad_key"


@pytest.mark.asyncio
async def test_a_voice_turn_feeds_the_brain_tabs_health() -> None:
    from dodaios.brain import provider_health_ledger as ledger

    mgr = _manager()
    chain = mgr._build_fallback_chain("fast")
    for provider, model in chain:
        mgr._brain_cache[(provider, model)] = FakeBrain(text_response="VOICE")

    await mgr.generate("hallo", use_history=False)

    lead = chain[0][0]
    outcome = ledger.get_ledger().get(lead, ledger.MODALITY_BRAIN)
    assert outcome is not None and outcome.status == "ok"


@pytest.mark.asyncio
async def test_a_tool_incapable_pick_never_calls_or_announces_a_helper() -> None:
    """The selected seat answers without billing or announcing another provider."""
    from dodaios.core.events import BrainProviderSwitched

    mgr = _manager()
    scoped, unscoped = _seed(mgr, scoped_text="PICK_ANSWER")
    unscoped.supports_tools = False  # the pick cannot call tools -> a lead runs first
    lead = FakeBrain(text_response="LEAD_TALKED")  # picks no tool -> falls through
    # The lead runs under the chat's scope too (every instance of an overridden turn does).
    mgr._brain_cache[("gemini@agent", "gemini-flash")] = lead
    mgr._brain_cache[("gemini", "gemini-flash")] = FakeBrain(text_response="UNSCOPED_LEAD")
    mgr._first_tool_capable_provider = (  # type: ignore[assignment]
        lambda level, *, exclude=None: ("gemini", "gemini-flash")
    )
    switches: list[BrainProviderSwitched] = []

    async def _capture(event: BrainProviderSwitched) -> None:
        switches.append(event)

    mgr._bus.subscribe(BrainProviderSwitched, _capture)

    reply = await mgr.generate(
        "Erzähl mir bitte etwas über die Geschichte von Rom",  # i18n-allow: a substantive turn
        use_history=False,
        turn_override=TurnOverride(provider=PICK, model=PICK_MODEL),
    )

    assert "PICK_ANSWER" in reply and "LEAD_TALKED" not in reply
    assert not lead.calls and scoped.calls, "only the selected seat may answer"
    assert switches == [], "an explicit model pick leaves the active voice brain alone"
    assert mgr._active_name == TALKER


# ------------------------------------------------------- tools and kwargs


def test_override_tools_merge_after_the_gates_and_plan_filters_last() -> None:
    mgr = _manager()
    base = {"run_shell": _Tool("run_shell", "ask"), "wiki_recall": _Tool("wiki_recall")}
    extra = {"Read": _Tool("Read"), "Write": _Tool("Write", "ask")}
    merged = mgr._apply_turn_override_tools(base, TurnOverride(provider=PICK, tools_extra=extra))
    assert set(merged) == {"run_shell", "wiki_recall", "Read", "Write"}

    def read_only(tools: dict[str, Any]) -> dict[str, Any]:
        return {n: t for n, t in tools.items() if getattr(t, "risk_tier", "") == "safe"}

    planned = mgr._apply_turn_override_tools(
        base, TurnOverride(provider=PICK, tools_extra=extra, tool_filter=read_only)
    )
    assert set(planned) == {"wiki_recall", "Read"}
    # A None surface means "the manager's own tools" — the override adds to those.
    assert set(
        mgr._apply_turn_override_tools(None, TurnOverride(provider=PICK, tools_extra=extra))
    ) == set(extra)


def test_override_dispatch_kwargs_carry_effort_context_and_ceiling() -> None:
    assert BrainManager._override_dispatch_kwargs(None) == {}
    plain = TurnOverride(provider=PICK)
    assert BrainManager._override_dispatch_kwargs(plain) == {}
    full = TurnOverride(
        provider=PICK,
        reasoning_effort="low",
        tool_context={"approval_surface": "interactive", "cwd": "/work"},
        max_turns=7,
    )
    assert BrainManager._override_dispatch_kwargs(full) == {
        "reasoning_effort": "low",
        "tool_context": {"approval_surface": "interactive", "cwd": "/work"},
        "max_turns": 7,
    }


# ------------------------------------------------------------ cache scope


def test_scoped_instances_are_separate_and_evicted_with_their_provider() -> None:
    mgr = _manager()
    scoped, unscoped = _seed(mgr, scoped_text="x")
    assert mgr._get_brain(PICK, PICK_MODEL, scope="agent") is scoped
    assert mgr._get_brain(PICK, PICK_MODEL) is unscoped
    mgr.apply_provider_model(PICK, "gpt-y")
    assert (f"{PICK}@agent", PICK_MODEL) not in mgr._brain_cache
    assert (PICK, PICK_MODEL) not in mgr._brain_cache


def test_receipt_usage_is_the_agent_chat_shape() -> None:
    receipt = TurnReceipt()
    assert receipt.usage() == {}
    receipt.record(
        provider=PICK,
        model=PICK_MODEL,
        tokens_in=10,
        tokens_out=3,
        cost_usd=0.5,
        finish_reason="ok",
    )
    assert receipt.usage() == {"input_tokens": 10, "output_tokens": 3, "cost_usd": 0.5}


def test_guard_failure_is_separate_from_provider_finish_and_usage() -> None:
    receipt = TurnReceipt()
    receipt.record(
        provider=PICK, model=PICK_MODEL, tokens_in=10, tokens_out=3,
        cost_usd=0.5, finish_reason="stop",
    )
    receipt.mark_guard_failure("mandated_tool_unfulfilled")
    receipt.mark_guard_failure("unbacked_action_claim")
    assert receipt.guard_failure and receipt.failure_reason == "mandated_tool_unfulfilled"
    assert receipt.finish_reason == "stop"
    assert receipt.usage() == {"input_tokens": 10, "output_tokens": 3, "cost_usd": 0.5}
    receipt.record(
        provider=PICK, model=PICK_MODEL, tokens_in=2, tokens_out=1,
        cost_usd=0, finish_reason="stop",
    )
    assert not receipt.guard_failure and receipt.failure_reason == ""


@pytest.mark.asyncio
async def test_missing_mandated_action_marks_the_typed_turn_failed() -> None:
    mgr = _manager()
    mgr._tools["run_shell"] = _Tool("run_shell", "ask")
    scoped, _ = _seed(mgr, scoped_text="The requested folder is ready.")
    override = TurnOverride(provider=PICK, model=PICK_MODEL)
    reply = await mgr.generate(
        "Create a folder named drafts on my desktop.",
        use_history=False,
        turn_override=override,
    )
    assert scoped.calls
    assert reply != "The requested folder is ready."
    assert override.receipt.guard_failure
    assert override.receipt.failure_reason == "mandated_tool_unfulfilled"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        ("One moment, I'll check that and get back to you.", True),
        ("I have sent the report.", True),
        ("Let me check. The research station has three antennas.", False),
    ],
)
async def test_full_action_fallback_differs_from_trimming_a_delivered_answer(
    answer, failure
) -> None:
    mgr = _manager()
    scoped, _ = _seed(mgr, scoped_text=answer)
    override = TurnOverride(provider=PICK, model=PICK_MODEL)
    reply = await mgr.generate(
        "Tell me something interesting.", use_history=False, turn_override=override
    )
    assert scoped.calls
    assert reply != answer
    assert override.receipt.guard_failure is failure
    if failure:
        assert override.receipt.failure_reason == "unbacked_action_claim"
    else:
        assert "three antennas" in reply
        assert override.receipt.failure_reason == ""


@pytest.mark.asyncio
async def test_fictional_draft_with_prohibited_actions_needs_no_shell_call() -> None:
    # Exact bounded synthetic prompt from the Outpost reproduction. No "chat",
    # "email" or "message" vocabulary can accidentally bypass the local gate.
    prompt = (
        "[assignment from the user]\n"
        "Prepare a communication draft for review. Do not send or publish it.\n\n"
        "Draft a 450-word internal update for an imaginary Mars research team about "
        "preparing a communications outpost for its first test. Include a subject, "
        "purpose, five practical checks, risks still to verify, and a clear next action. "
        "This is a fictional draft for review only. Do not send, publish, browse, "
        "run commands, or change files.\n"
        "When you are done, end with a handoff: what is done, where the output is, "
        "what evidence you used, what remains open, who should own the next step."
    )
    answer = "Subject: Fictional Outpost readiness. Purpose: prepare a cautious test plan."
    mgr = _manager()
    mgr._tools["run_shell"] = _Tool("run_shell", "ask")
    scoped, _ = _seed(mgr, scoped_text=answer)
    override = TurnOverride(provider=PICK, model=PICK_MODEL, tool_filter=lambda tools: {})
    reply = await mgr.generate(prompt, use_history=False, turn_override=override)
    assert scoped.calls
    assert reply == answer
    assert not override.receipt.guard_failure
    assert not mgr._evidence_required_tool


# ------------------------------------------------------------ system_extra


def _prompt_manager() -> BrainManager:
    """A manager with ``__init__`` bypassed — only what ``_build_system_prompt`` reads."""
    from dodaios.core.config import load_config

    m = BrainManager.__new__(BrainManager)
    m._soul = None
    m._user_profile = None
    m._people = None
    m._core_memory = None
    m._system_prompt_extra = "ROUTER DISCIPLINE BLOCK"
    m._memory_context_suffix = ""
    m._reply_language = "auto"
    m._active_turn_identity = None
    cfg = load_config()
    cfg.performance.cache_optimized_prompt = False
    m._config = cfg
    return m


def test_system_prompt_is_byte_identical_without_system_extra() -> None:
    m = _prompt_manager()
    baseline = m._build_system_prompt()
    token = _TURN_OVERRIDE.set(TurnOverride(provider=PICK))
    try:
        with_override = m._build_system_prompt()
    finally:
        _TURN_OVERRIDE.reset(token)
    assert with_override == baseline


def test_system_prompt_carries_system_extra_after_the_manager_extra() -> None:
    m = _prompt_manager()
    addendum = "LOCAL MODELS ASSISTANT BRIEFING 7f3a"
    token = _TURN_OVERRIDE.set(TurnOverride(provider=PICK, system_extra=addendum))
    try:
        prompt = m._build_system_prompt()
    finally:
        _TURN_OVERRIDE.reset(token)
    assert addendum in prompt
    assert prompt.index("ROUTER DISCIPLINE BLOCK") < prompt.index(addendum)
    assert addendum not in m._build_system_prompt(), "the addendum lives for one turn only"


# ------------------------------------------------- per-turn prompt state


async def test_concurrent_turns_keep_their_own_evidence_directive_and_recall() -> None:
    """Two turns in flight: each prompt carries only its own directive and recall."""
    from dodaios.brain.manager import _BRAIN_TURN_STATE, _BrainTurnState

    m = _prompt_manager()
    m._evidence_directive = ""  # outside any turn: the inspection fallback
    both_set = asyncio.Event()
    armed = 0

    async def turn(directive: str, recall: str) -> str:
        nonlocal armed
        token = _BRAIN_TURN_STATE.set(_BrainTurnState(m))
        try:
            m._evidence_directive = directive
            m._memory_context_suffix = recall
            armed += 1
            if armed == 2:
                both_set.set()
            await both_set.wait()  # the other turn has written ITS values by now
            return m._build_system_prompt()
        finally:
            _BRAIN_TURN_STATE.reset(token)

    a, b = await asyncio.gather(
        turn("DIRECTIVE-A call tool alpha", "RECALL-A private"),
        turn("DIRECTIVE-B call tool beta", "RECALL-B private"),
    )
    assert "DIRECTIVE-A" in a and "RECALL-A" in a
    assert "DIRECTIVE-B" not in a and "RECALL-B" not in a
    assert "DIRECTIVE-B" in b and "RECALL-B" in b
    assert "DIRECTIVE-A" not in b and "RECALL-A" not in b


async def test_surface_prompt_never_carries_a_finished_turns_directive() -> None:
    m = _prompt_manager()
    m._evidence_directive = "DIRECTIVE-STALE you must call tool X"
    m._active_turn_identity = ("grok", "grok-4.3")

    async def no_recall(_text: str) -> str:
        return ""

    m._vault_recall = no_recall  # type: ignore[method-assign]
    m._build_turn_context = lambda: ""  # type: ignore[method-assign]
    prompt, _ = await m.render_surface_prompt(user_text="hi")
    assert "DIRECTIVE-STALE" not in prompt


async def test_concurrent_turns_never_see_each_others_gate_and_voice_signals() -> None:
    """Gate state and the voice signals are per ``generate`` call, also after it returns."""
    from dodaios.brain.manager import _BRAIN_TURN_STATE, _LAST_TURN_VALUES, _BrainTurnState

    m = _prompt_manager()
    both_set = asyncio.Event()
    armed = 0

    async def turn(tool: str, failed: bool, suppressed: bool) -> tuple[str, bool, bool, bool]:
        nonlocal armed
        state = _BrainTurnState(m)
        token = _BRAIN_TURN_STATE.set(state)
        try:
            m._evidence_required_tool = tool
            m._last_turn_all_failed = failed
            m._last_turn_suppressed = suppressed
            armed += 1
            if armed == 2:
                both_set.set()
            await both_set.wait()
            during = (m._evidence_required_tool, m._last_turn_all_failed, m._last_turn_suppressed)
        finally:
            _LAST_TURN_VALUES.set((m, dict(state.values)))
            _BRAIN_TURN_STATE.reset(token)
        # what a voice caller reads right after its own generate() returned
        return (during[0], during[1], during[2], m._last_turn_all_failed)

    a, b = await asyncio.gather(
        asyncio.create_task(turn("tool-a", True, False)),
        asyncio.create_task(turn("tool-b", False, True)),
    )
    assert a == ("tool-a", True, False, True)
    assert b == ("tool-b", False, True, False)


async def test_a_manager_wide_value_set_outside_a_turn_still_reads_back() -> None:
    m = _prompt_manager()
    m._last_turn_all_failed = True
    assert m._last_turn_all_failed is True
    m._last_turn_all_failed = False
    assert m._last_turn_all_failed is False


# -------------------------------------------------------------- shortcuts


@pytest.mark.parametrize(
    ("override", "allowed"),
    [
        (None, True),
        (TurnOverride(provider=PICK, model=PICK_MODEL), True),
        (
            TurnOverride(provider=PICK, model=PICK_MODEL, tool_context={"chat_read_only": True}),
            False,
        ),
        (
            TurnOverride(
                provider=PICK, model=PICK_MODEL, tool_context={"tool_origin": "society"}
            ),
            False,
        ),
    ],
    ids=["voice", "the lead's chat", "Plan mode", "a team agent"],
)
async def test_a_shortcut_stays_inside_the_turns_limits(
    override: TurnOverride | None, allowed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Starting a worker, opening, closing or prompting a terminal needs no model turn,
    but the same right as the tool that does it."""
    mgr = _manager()
    mgr._tools = {n: _Tool(n) for n in ("spawn_worker", "navigate")}  # type: ignore[assignment]
    ran: list[str] = []

    class _Executor:
        async def execute(self, tool: Any, *_a: Any, **_k: Any) -> Any:
            ran.append(tool.name)
            return SimpleNamespace(success=True, output="done", error=None)

    mgr._tool_executor = _Executor()  # type: ignore[assignment]
    monkeypatch.setattr(mgr, "_heavy_worker_provider_viable", lambda: True)
    monkeypatch.setattr("dodaios.agentic_ide.intent.owns_turn", lambda _t: False)
    # The first thing each terminal shortcut does with the words.
    monkeypatch.setattr(
        "dodaios.agentic_ide.intent.detect_close_fleet", lambda _t: ran.append("terminal:close")
    )
    monkeypatch.setattr(
        "dodaios.agentic_ide.session.get_registry",
        lambda: ran.append("terminal:prompt") or SimpleNamespace(session=None),
    )
    monkeypatch.setattr(
        mgr, "_answer_pending_cli_question", lambda _t: ran.append("terminal:open")
    )
    token = _TURN_OVERRIDE.set(override)
    try:
        await mgr._run_navigation_fast_path("Open the settings.")
        await mgr._run_agentic_ide_close_fast_path("Close all the terminals.")
        await mgr._run_agentic_ide_fast_path("Let Kai fix the tests.")
        await mgr._run_agentic_ide_spawn_fast_path("Open two more terminals.")
        await mgr._force_spawn_worker("Start a subagent that writes a script for this.")
        mgr._skill_turn_match = SimpleNamespace(
            name="heavy", frontmatter=SimpleNamespace(execution="mission")
        )
        monkeypatch.setattr(
            "dodaios.skills.skill_context.try_get_skill_context",
            lambda: SimpleNamespace(
                runner=SimpleNamespace(render_instructions=lambda *_a, **_k: "do it")
            ),
        )
        await mgr._maybe_dispatch_skill_mission("run the heavy job now")
    finally:
        _TURN_OVERRIDE.reset(token)

    if allowed:
        assert ran.count("spawn_worker") == 2 and "navigate" in ran
        assert {"terminal:close", "terminal:prompt", "terminal:open"} <= set(ran)
    else:  # Plan mode may still open a page of the app
        assert ran == ([] if "society" in str(override) else ["navigate"])
