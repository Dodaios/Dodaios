"""Regression tests for voice fallback and logging fixes (#8.8 voice, #8.9)."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.voice import action_phrases, contextual_readback, instant_ack


@pytest.mark.parametrize("language", ["unknown", "", "zz", "xx-YY"])
def test_build_readback_persona_never_formats_none_for_unknown_language(language: str) -> None:
    prompt = contextual_readback.build_readback_persona(
        language,
        instruction="The task succeeded.",
        facts_block="FACTS: done.",
    )
    assert "in None" not in prompt
    assert "in English" in prompt


def test_build_readback_persona_keeps_known_locale_name() -> None:
    prompt = contextual_readback.build_readback_persona(
        "de",
        instruction="The task succeeded.",
        facts_block="FACTS: done.",
    )
    assert "in German" in prompt
    assert "in None" not in prompt


def test_resolve_ambient_language_logs_config_fault(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    import dodaios.core.config as core_config

    def _boom() -> Any:
        raise RuntimeError("broken config")

    monkeypatch.setattr(core_config, "load_config", _boom)

    with caplog.at_level(logging.DEBUG, logger="dodaios.voice.action_phrases"):
        assert action_phrases.resolve_ambient_language() == "en"

    assert any("reply_language config unavailable" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_instant_ack_logs_language_and_composer_faults(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    import dodaios.core.turn_language as turn_language

    def _lang_boom(*_a: Any, **_kw: Any) -> str:
        raise RuntimeError("lang resolver boom")

    monkeypatch.setattr(turn_language, "resolve_output_language", _lang_boom)

    class _FailingComposer:
        has_llm = True

        async def compose(self, **_kwargs: Any) -> str:
            raise RuntimeError("flash composer down")

    class _FakeBus:
        async def publish(self, _event: Any) -> None:
            return None

    brain = SimpleNamespace(
        _reply_language="auto",
        _conversation_language="",
        _readback_composer=_FailingComposer(),
    )

    with caplog.at_level(logging.DEBUG, logger="dodaios.voice.instant_ack"):
        line = await instant_ack.compose_contextual_ack(
            _FailingComposer(), utterance="Open Firefox", language="en",
        )
        assert line == ""

        task = instant_ack.start_chat_instant_ack(
            _FakeBus(),
            text="Open Firefox right now",
            thread_id="t-1",
            brain=brain,
            language="",
        )
        if task is not None:
            import asyncio
            import contextlib

            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    messages = [rec.message for rec in caplog.records]
    assert any("contextual ack composition failed" in m for m in messages)
    assert any("language resolution failed" in m for m in messages)
