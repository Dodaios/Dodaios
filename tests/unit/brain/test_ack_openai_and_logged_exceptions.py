"""Regression tests for OpenAIMiniAck gpt-5 parameter adaptation and logged exception handlers."""
from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.brain.ack_brain import generator as ack_gen
from dodaios.brain.ack_brain.providers import openai as ack_openai
from dodaios.brain.assistant_name import resolve_assistant_name
from dodaios.brain.evidence_gate import check_evidence_domain
from dodaios.brain.factory import _flash_preferences_provider
from dodaios.brain.manager import BrainManager
from dodaios.brain.public_fact_gate import hosted_fresh_fact_query, public_fact_search_directive
from dodaios.core.ack_brain_config import AckBrainConfig
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig
from dodaios.core.protocols import BrainMessage


class _ApiBadRequest(Exception):
    def __init__(self, message: str, *, param: str = "", code: str = "") -> None:
        super().__init__(message)
        self.param = param
        self.code = code


def _fake_completion(text: str) -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))]
    )


def _raise(msg: str) -> Any:
    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError(msg)

    return _boom


@pytest.mark.asyncio
async def test_openai_mini_ack_adapts_max_completion_tokens_and_temperature_and_caches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """gpt-5-mini rejects max_tokens and non-default temperature; adapter recovers and caches."""
    monkeypatch.setattr(ack_openai, "_PARAM_ADAPTATION_CACHE", {})
    calls: list[dict[str, Any]] = []

    async def fake_create(**kwargs: Any) -> Any:
        calls.append(dict(kwargs))
        if "max_tokens" in kwargs:
            raise _ApiBadRequest(
                "Unsupported parameter: 'max_tokens' is not supported with this model. "
                "Use 'max_completion_tokens' instead.",
                param="max_tokens",
                code="unsupported_parameter",
            )
        if "temperature" in kwargs and kwargs["temperature"] != 1:
            raise _ApiBadRequest(
                "Unsupported value: 'temperature' does not support 0.6 with this model. "
                "Only the default (1) value is supported.",
                param="temperature",
                code="unsupported_value",
            )
        return _fake_completion("One moment.")

    fake_client = SimpleNamespace(
        base_url="https://api.openai.com/v1",
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)),
    )
    adapter = ack_openai.OpenAIMiniAck(AckBrainConfig().providers.openai)
    adapter._client = fake_client

    first = await adapter.run("Check my mail", "en", persona_prompt="Short ack.")
    assert first == "One moment."
    assert len(calls) == 3
    assert calls[2]["max_completion_tokens"] == 40
    assert "max_tokens" not in calls[2]
    assert "temperature" not in calls[2]

    # Second call applies cached adaptations immediately (0 wasted 400 round-trips).
    second = await adapter.run("Check again", "en", persona_prompt="Short ack.")
    assert second == "One moment."
    assert len(calls) == 4
    assert calls[3]["max_completion_tokens"] == 40
    assert "max_tokens" not in calls[3]
    assert "temperature" not in calls[3]


@pytest.mark.asyncio
async def test_openai_mini_ack_does_not_retry_auth_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ack_openai, "_PARAM_ADAPTATION_CACHE", {})
    calls = 0

    async def fake_create(**kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        raise RuntimeError("401 Incorrect API key provided")

    adapter = ack_openai.OpenAIMiniAck(AckBrainConfig().providers.openai)
    adapter._client = SimpleNamespace(
        base_url="https://api.openai.com/v1",
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)),
    )

    assert await adapter.run("Hi", "en", persona_prompt="Ack.") is None
    assert calls == 1


def test_prompt_block_and_helper_failures_are_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Profile/people/contacts/core-memory/pointer/focus faults log instead of silent drops."""
    mgr = BrainManager(config=JarvisConfig(), bus=EventBus(), tools={})

    class _Boom:
        def render_for_prompt(self, *args: Any, **kwargs: Any) -> str:
            raise RuntimeError("store exploded")

        def reload(self) -> None:
            raise RuntimeError("reload exploded")

        def render_system_prompt_block(self) -> str:
            return "cached facts"

    mgr._user_profile = _Boom()  # type: ignore[assignment]
    mgr._people = _Boom()  # type: ignore[assignment]
    mgr._contacts = _Boom()  # type: ignore[assignment]
    mgr._core_memory = _Boom()  # type: ignore[assignment]

    with caplog.at_level(logging.WARNING, logger="dodaios.brain.manager"):
        mgr._build_system_prompt()

    messages = "\n".join(r.getMessage() for r in caplog.records)
    assert "user profile block unavailable" in messages
    assert "people block unavailable" in messages
    assert "contacts block unavailable" in messages
    assert "core memory reload failed" in messages

    caplog.clear()
    import dodaios.agentic_ide.context as ide_ctx
    import dodaios.pointer.intent as pointer_intent

    monkeypatch.setattr(pointer_intent, "is_pointing_intent", _raise("boom"))
    monkeypatch.setattr(ide_ctx, "focus_context_block", _raise("boom"))
    with caplog.at_level(logging.DEBUG, logger="dodaios.brain.manager"):
        assert mgr._is_pointer_intent("what is this?") is False
        assert mgr._agentic_focus_block() == ""

    debug_msgs = "\n".join(r.getMessage() for r in caplog.records)
    assert "pointer intent check skipped" in debug_msgs
    assert "agentic focus block unavailable" in debug_msgs


def test_skills_exception_handlers_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Skill matching, autofire prefs, contextual routing, and candidate hints log faults."""
    mgr = BrainManager(config=JarvisConfig(), bus=EventBus(), tools={})
    import dodaios.brain.manager_parts.skills as skills_mod
    import dodaios.skills.prefs as prefs_mod
    import dodaios.skills.skill_context as ctx_mod

    monkeypatch.setattr(ctx_mod, "try_get_skill_context", _raise("ctx boom"))
    monkeypatch.setattr(prefs_mod, "load_autofire_prefs", _raise("prefs boom"))
    monkeypatch.setattr(skills_mod, "is_contextual_follow_up", lambda *a, **k: True)
    monkeypatch.setattr(skills_mod, "plan_turn", _raise("plan boom"))

    mgr._history = [BrainMessage(role="user", content="Check my repo")]

    with caplog.at_level(logging.DEBUG, logger="dodaios.brain.manager"):
        assert mgr._match_skill_for_turn("run something") is None
        assert mgr._skill_autofire_override(SimpleNamespace(name="demo")) is None
        ctx_state = mgr._contextual_routing_state("do that again", use_history=True)
        assert ctx_state == ("do that again", ())
        mgr._skill_relevance = SimpleNamespace(
            candidates=(SimpleNamespace(skill_name="s", band="narrow"),)
        )
        assert mgr._render_skill_candidate_hint("run something") is None

    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "skill matching failed" in logged
    assert "skill autofire preferences unavailable" in logged
    assert "contextual follow-up routing plan failed" in logged
    assert "skill candidate hint skipped" in logged


def test_flash_prefs_assistant_name_and_gate_failures_log_warnings(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """factory, ack generator, assistant_name, evidence_gate, and public_fact_gate log warnings."""
    import dodaios.brain.agent_instructions as ai_mod
    import dodaios.brain.public_fact_gate as pfg_mod
    import dodaios.core.wake_constants as wake_mod

    monkeypatch.setattr(ai_mod, "render_for_flash", _raise("prefs boom"))
    monkeypatch.setattr(wake_mod, "phrase_core", _raise("wake boom"))
    monkeypatch.setattr(pfg_mod, "plan_turn", _raise("plan boom"))

    cfg = JarvisConfig()
    cfg.trigger.wake_word.phrase = "Hey Atlas"

    class _ExplodingRegistry:
        def all(self) -> Any:
            raise RuntimeError("registry boom")

    with caplog.at_level(logging.WARNING):
        assert _flash_preferences_provider(cfg)() == ""
        assert (
            ack_gen._augment_with_preferences(
                "base", lambda: (_ for _ in ()).throw(RuntimeError("boom"))
            )
            == "base"
        )
        assert resolve_assistant_name(cfg) == "Assistant"
        verdict = check_evidence_domain(
            "What emails do I have today?",
            enabled=True,
            domains={"email": ("email", "emails")},
            domain_tool_map={},
            capability_registry=_ExplodingRegistry(),  # type: ignore[arg-type]
        )
        assert verdict.kind == "pass"
        assert (
            public_fact_search_directive(
                "Who won yesterday's game?",
                provider="ollama",
                tool_names=("search_web",),
                local_providers=("ollama",),
            )
            is None
        )
        assert (
            hosted_fresh_fact_query(
                "What happened in the news today?",
                provider="claude-cli",
                local_providers=("ollama",),
            )
            is None
        )

    warnings = "\n".join(r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING)
    assert "flash standing instructions unavailable" in warnings
    assert "ack standing preferences unavailable" in warnings
    assert "assistant name resolution failed" in warnings
    assert "Evidence gate capability lookup failed" in warnings
    assert "public-fact gate turn planning failed" in warnings
    assert "hosted fresh-fact turn planning failed" in warnings
