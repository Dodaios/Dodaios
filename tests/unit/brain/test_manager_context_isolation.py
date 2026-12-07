"""Regression tests for BrainManager turn-context isolation, streaming, history cap, and prompts."""
from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.brain.manager import _DELEGATE_VOICE_DIRECTIVE, BrainManager
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig
from dodaios.core.protocols import BrainDelta, BrainMessage, BrainRequest, ToolResult
from dodaios.plugins.brain.cli_prompt_context import extract_reply_language_directive


class _FakeTool:
    def __init__(self, name: str) -> None:
        self.name = name
        self.description = f"tool {name}"
        self.schema: dict[str, Any] = {
            "name": name,
            "description": self.description,
            "input_schema": {},
        }


class _NullExecutor:
    async def execute(self, *args: Any, **kwargs: Any) -> ToolResult:
        return ToolResult(success=True, output="ok")


def _manager(tools: dict[str, Any] | None = None) -> BrainManager:
    cfg = JarvisConfig()
    cfg.brain.reply_language = "auto"
    return BrainManager(
        config=cfg,
        bus=EventBus(),
        tools=tools or {},
        tool_executor=_NullExecutor(),  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_generate_stream_buffers_evidence_turn_and_streams_next_normal_turn_live() -> None:
    """Real generate() child ContextVar state drives generate_stream buffering per turn."""
    mgr = _manager()
    script: list[tuple[str, list[str], str]] = [
        # Turn 1: normal turn — must stream live chunk by chunk
        ("", ["Hello ", "there"], "Hello there"),
        # Turn 2: evidence-mandated turn after normal turn — must buffer and emit fallback
        ("cli_twilio", ["Unverified ", "claim"], "Honest fallback"),
        # Turn 3: normal turn after evidence turn — must NOT inherit stale _turn_last mandate
        ("", ["Fresh ", "stream"], "Fresh stream"),
    ]

    async def fake_generate_untagged(user_text: str, *args: Any, **kwargs: Any) -> str:
        required_tool, chunks, final_text = script.pop(0)
        mgr._evidence_required_tool = required_tool
        consumer = kwargs["text_consumer"]
        for chunk in chunks:
            consumer(chunk)
        return final_text

    mgr._generate_untagged = fake_generate_untagged  # type: ignore[method-assign]

    turn1 = [c async for c in mgr.generate_stream("hi")]
    assert turn1 == ["Hello ", "there"]

    turn2 = [c async for c in mgr.generate_stream("check my messages")]
    assert turn2 == ["Honest fallback"]

    # Confirm the manager fallback really holds the previous turn's stale tool name.
    assert mgr._evidence_required_tool == "cli_twilio"

    turn3 = [c async for c in mgr.generate_stream("tell me a joke")]
    assert turn3 == ["Fresh ", "stream"]


@pytest.mark.asyncio
async def test_run_task_isolates_turn_state_history_budget_language_and_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scheduled tasks never inherit stale voice turn state or live voice history."""
    mgr = _manager({"gmail": _FakeTool("gmail")})
    # Populate stale state left behind by an earlier German voice turn.
    mgr._evidence_directive = "MANDATORY THIS TURN: call cli_stale_voice_tool"
    mgr._active_turn_identity = ("stale-voice-provider", "stale-voice-model")
    mgr._turn_detected_lang = "de"
    mgr._conversation_language = "de"
    mgr._history = [
        BrainMessage(role="user", content="prior voice turn " * 50)
        for _ in range(30)
    ]

    captured: dict[str, Any] = {}
    orig_shortlist = mgr._shortlist_tools

    def spy_shortlist(tools: Any, brain: Any, **kwargs: Any) -> Any:
        captured["shortlist_history"] = kwargs.get("history")
        return orig_shortlist(tools, brain, **kwargs)

    class _TaskBrain:
        async def complete(self, req: BrainRequest) -> AsyncIterator[BrainDelta]:
            captured["system"] = req.system
            yield BrainDelta(content="Morning digest ready.")
            yield BrainDelta(finish_reason="stop")

    monkeypatch.setattr(mgr, "_shortlist_tools", spy_shortlist)
    monkeypatch.setattr(mgr, "_task_provider_chain", lambda intent: [("openai", "gpt-5.5")])
    monkeypatch.setattr(mgr, "_get_brain", lambda name, model=None: _TaskBrain())

    result = await mgr.run_task(
        prompt="Summarize my morning emails in clear English.",
        allowed_tools=("gmail",),
        model_tier="fast",
    )

    assert result == "Morning digest ready."
    system_prompt = captured["system"]
    assert "cli_stale_voice_tool" not in system_prompt
    assert "stale-voice-model" not in system_prompt
    assert "gpt-5.5" in system_prompt
    assert "Always reply in German" not in system_prompt
    assert "Always reply in English" in system_prompt
    assert captured["shortlist_history"] == ()

    # Voice session's own fallback state and history remain untouched after run_task.
    assert mgr._evidence_directive == "MANDATORY THIS TURN: call cli_stale_voice_tool"
    assert mgr._active_turn_identity == ("stale-voice-provider", "stale-voice-model")
    assert mgr._turn_detected_lang == "de"
    assert mgr._conversation_language == "de"
    assert len(mgr._history) == 30


@pytest.mark.asyncio
async def test_render_surface_prompt_isolates_turn_language_and_keeps_reply_language_last() -> None:
    """render_surface_prompt ignores stale _turn_detected_lang and puts recall first."""
    mgr = _manager()
    mgr._turn_detected_lang = "de"

    async def fake_recall(_text: str) -> str:
        return "## Recalled memory\n- Prefers concise technical summaries."

    mgr._vault_recall = fake_recall  # type: ignore[method-assign]
    mgr._build_turn_context = lambda: ""  # type: ignore[method-assign]

    prompt, _ = await mgr.render_surface_prompt(user_text="Hello there")

    assert "Always reply in German" not in prompt
    assert "REPLY LANGUAGE: reply in the SAME language" in prompt
    assert "## Recalled memory" in prompt
    assert prompt.index("## Recalled memory") < prompt.rfind("REPLY LANGUAGE")
    extracted = extract_reply_language_directive(prompt)
    assert extracted.startswith("REPLY LANGUAGE")
    assert "Recalled memory" not in extracted

    # Explicit pin still works and still stays after recalled memory.
    mgr.set_reply_language("es")
    pinned_prompt, _ = await mgr.render_surface_prompt(user_text="Hello there")
    assert "Always reply in Spanish" in pinned_prompt
    assert pinned_prompt.index("## Recalled memory") < pinned_prompt.rfind("REPLY LANGUAGE")


def test_build_dispatcher_inserts_cards_and_delegate_directive_before_reply_language() -> None:
    """Plugin usage cards and delegate voice directive must precede REPLY LANGUAGE."""
    mgr = _manager()
    cards = "## Connected plugins — how to use them\n\n### gmail\nUse gmail/list."
    mgr._plugin_usage_cards_block = lambda tools: cards  # type: ignore[method-assign]

    dispatcher = mgr._build_dispatcher(
        SimpleNamespace(),  # type: ignore[arg-type]
        tools_override={},
        delegated_voice=True,
    )
    prompt = dispatcher._system_prompt

    assert cards in prompt
    assert _DELEGATE_VOICE_DIRECTIVE in prompt
    lang_pos = prompt.rfind("REPLY LANGUAGE")
    assert prompt.index(cards) < lang_pos
    assert prompt.index(_DELEGATE_VOICE_DIRECTIVE) < lang_pos

    extracted = extract_reply_language_directive(prompt)
    assert extracted.startswith("REPLY LANGUAGE")
    assert "Connected plugins" not in extracted
    assert _DELEGATE_VOICE_DIRECTIVE not in extracted


@pytest.mark.asyncio
async def test_history_paths_respect_history_max_not_legacy_forty() -> None:
    """add_dropped_context and _record_response_side_effects keep up to _HISTORY_MAX (400)."""
    mgr = _manager()
    mgr.seed_history([("user" if i % 2 == 0 else "assistant", f"m{i}") for i in range(60)])
    assert len(mgr._history) == 60

    mgr.add_dropped_context("dropped note")
    assert len(mgr._history) == 61
    assert mgr._history[0].content == "m0"

    await mgr._record_response_side_effects(
        user_text="follow up",
        response_text="handled",
        use_history=True,
    )
    assert len(mgr._history) == 63
    assert mgr._history[0].content == "m0"

    # At the _HISTORY_MAX boundary both paths trim to _HISTORY_MAX.
    cap = BrainManager._HISTORY_MAX
    mgr.seed_history([("user" if i % 2 == 0 else "assistant", f"t{i}") for i in range(cap)])
    mgr.add_dropped_context("drop at cap")
    assert len(mgr._history) == cap
    assert mgr._history[0].content == "t1"
    assert mgr._history[-1].content == "drop at cap"

    await mgr._record_response_side_effects(
        user_text="u_cap",
        response_text="a_cap",
        use_history=True,
    )
    assert len(mgr._history) == cap
    assert mgr._history[-2].content == "u_cap"
    assert mgr._history[-1].content == "a_cap"
