"""Shared CLI-brain prompt context extraction.

Regression guard for the live bug 2026-06-21: an English voice request was
answered in German (and spoken with an English TTS voice). Root cause — the
subscription-CLI brains (antigravity/agy, codex) rebuild their own flattened
prompt and dropped the authoritative reply-language directive that the
BrainManager appends LAST to the system prompt. The model then never learned
which language to answer in and anchored to the German persona ("Schef ...").
``extract_reply_language_directive`` re-surfaces that trailing directive so the
single authoritative output-language decision still reaches the CLI model.
"""
from __future__ import annotations

import pytest

from dodaios.plugins.brain.cli_prompt_context import (
    extract_reply_language_directive,
    render_cli_standing_instructions,
)

_MANDATORY = (
    "REPLY LANGUAGE — MANDATORY: Always reply in English, no matter which "
    "language the user writes or speaks in. This overrides any other language "
    "cue anywhere in this prompt."
)


def _system_with_directive() -> str:
    return (
        "STATIC PERSONA BLOCK\n\n"
        "USER PREFERENCES & STANDING INSTRUCTIONS (from Jarvis.md):\n"
        "Always start every sentence with schef.\n\n"
        "END USER PREFERENCES & STANDING INSTRUCTIONS\n\n"
        f"{_MANDATORY}"
    )


def _empty_state_block() -> str:
    return (
        "USER PREFERENCES & STANDING INSTRUCTIONS (from Jarvis.md):\n"
        "No active user preferences are currently set in Jarvis.md. "
        "Ignore any earlier Jarvis.md instructions from previous turns.\n\n"
        "END USER PREFERENCES & STANDING INSTRUCTIONS"
    )


def test_render_structured_prompt_keeps_system_and_user_verbatim() -> None:
    from types import SimpleNamespace

    from dodaios.plugins.brain.cli_prompt_context import render_structured_prompt

    req = SimpleNamespace(
        system="Return ONLY a single JSON array.",
        messages=(
            SimpleNamespace(role="user", content="Source content."),
            SimpleNamespace(role="assistant", content="never included"),
            SimpleNamespace(role="user", content=None),
        ),
    )
    prompt = render_structured_prompt(req)
    assert "Return ONLY a single JSON array." in prompt
    assert "Source content." in prompt
    assert "never included" not in prompt  # assistant turns are not payload
    # A no-tools preamble frames the call, but the caller's contract must stay
    # AFTER it: these models weight the end of a prompt most heavily, and the
    # contract is the instruction that has to win.
    assert prompt.index("Do not read files") < prompt.index(
        "Return ONLY a single JSON array."
    )
    assert prompt.index("Return ONLY a single JSON array.") < prompt.index(
        "Source content."
    )


def test_extracts_trailing_mandatory_directive() -> None:
    assert extract_reply_language_directive(_system_with_directive()) == _MANDATORY


def test_extracts_soft_mirror_directive() -> None:
    soft = (
        "REPLY LANGUAGE: Reply in the SAME language as the user's latest "
        "message — detect it fresh each turn and mirror it."
    )
    assert extract_reply_language_directive("PERSONA BLOCK\n\n" + soft) == soft


def test_returns_empty_when_absent() -> None:
    assert extract_reply_language_directive("just a persona, no directive") == ""


def test_returns_empty_for_none() -> None:
    assert extract_reply_language_directive(None) == ""


def test_takes_last_occurrence() -> None:
    # The phrase may surface in an explanatory sentence earlier in the prompt;
    # the real directive is the one BrainManager appends last.
    text = "Some text mentioning REPLY LANGUAGE in passing.\n\n" + _MANDATORY
    assert extract_reply_language_directive(text) == _MANDATORY


def test_renders_empty_state_as_current_state_not_binding_preferences() -> None:
    rendered = render_cli_standing_instructions(_empty_state_block())
    assert "CURRENT STANDING INSTRUCTIONS STATE" in rendered
    assert "No active user preferences are currently set" in rendered
    assert "do not continue or imitate" in rendered
    assert "Apply these as binding output-style preferences" not in rendered


def test_public_fact_evidence_markers_match_gate_module() -> None:
    from dodaios.brain import public_fact_gate
    from dodaios.plugins.brain.cli_prompt_context import (
        PUBLIC_FACT_EVIDENCE_END,
        PUBLIC_FACT_EVIDENCE_START,
        extract_public_fact_evidence,
    )

    assert PUBLIC_FACT_EVIDENCE_START == public_fact_gate.PUBLIC_FACT_EVIDENCE_DIRECTIVE
    assert PUBLIC_FACT_EVIDENCE_END == public_fact_gate._EVIDENCE_END
    block = public_fact_gate.public_fact_evidence_directive('{"results": [{"title": "NASA"}]}')
    system = f"Persona.\n\n{block}\n\n{_MANDATORY}"
    assert extract_public_fact_evidence(system) == public_fact_gate.extract_public_fact_evidence(
        system
    )


def _render_cli_brain_prompt(provider: str, req: object) -> str:
    import importlib

    if provider == "claude-cli":
        from dodaios.plugins.brain.claude_cli import ClaudeCliBrain

        _argv, prompt = ClaudeCliBrain().build_invocation(req)  # type: ignore[arg-type]
        return prompt
    cli = importlib.import_module(f"dodaios.plugins.brain.{provider}")
    return cli._build_cli_prompt(req)


def test_public_fact_evidence_reaches_all_cli_brains() -> None:
    from dodaios.brain.public_fact_gate import public_fact_evidence_directive
    from dodaios.core.protocols import BrainMessage, BrainRequest

    block = public_fact_evidence_directive('{"results": [{"title": "Artemis II splashdown"}]}')
    req = BrainRequest(
        messages=(BrainMessage(role="user", content="Latest Artemis II news?"),),
        system=f"{_system_with_directive()}\n\n{block}\n\n{_MANDATORY}",
    )
    for provider in ("codex", "antigravity", "opencode", "claude-cli"):
        prompt = _render_cli_brain_prompt(provider, req)
        assert "Artemis II splashdown" in prompt, provider
        assert "A web search was already run" in prompt, provider
        assert prompt.rindex("REPLY LANGUAGE") > prompt.index("Artemis II splashdown"), provider
        assert prompt.rstrip().endswith("Assistant:"), provider


def test_identity_prefixes_match_brain_modules() -> None:
    from dodaios.brain.identity import name_directive
    from dodaios.brain.manager import _provider_identity_directive
    from dodaios.plugins.brain.cli_prompt_context import (
        extract_assistant_identity_line,
        extract_provider_identity_directive,
    )

    for candidate in ("George", "Dodaios", "Assistant"):
        line = name_directive(candidate)
        system = f"{line}\n\nOther persona text.\n\n{_MANDATORY}"
        assert extract_assistant_identity_line(system) == line

    runtime_line = _provider_identity_directive("codex", "gpt-5.6", "George")
    system = f"Persona\n\n{runtime_line}\n\n{_MANDATORY}"
    assert extract_provider_identity_directive(system) == runtime_line


def test_assistant_and_provider_identity_reach_all_cli_brains() -> None:
    from dodaios.brain.identity import name_directive
    from dodaios.brain.manager import _provider_identity_directive
    from dodaios.core.protocols import BrainMessage, BrainRequest

    assistant_line = name_directive("George")
    runtime_line = _provider_identity_directive("codex", "gpt-5.6", "George")
    system = (
        f"{assistant_line}\n\n"
        "HEAVY ROUTER PROMPT WITH TOOL DOCS\n\n"
        f"{runtime_line}\n\n"
        f"{_MANDATORY}"
    )
    req = BrainRequest(
        messages=(BrainMessage(role="user", content="Who are you and which model powers you?"),),
        system=system,
    )
    for provider in ("codex", "antigravity", "opencode", "claude-cli"):
        prompt = _render_cli_brain_prompt(provider, req)
        assert "YOUR NAME IS GEORGE." in prompt, provider
        assert runtime_line in prompt, provider
        assert "HEAVY ROUTER PROMPT" not in prompt, provider
        assert prompt.rindex("REPLY LANGUAGE") > prompt.index(runtime_line), provider


def test_society_briefing_survives_all_cli_brains() -> None:
    from dodaios.brain.manager import _TURN_OVERRIDE, BrainManager, _provider_identity_directive
    from dodaios.brain.turn_override import TurnOverride
    from dodaios.core.config import load_config
    from dodaios.core.protocols import BrainMessage, BrainRequest

    manager = BrainManager.__new__(BrainManager)
    manager._reply_language = "en"
    manager._config = load_config()
    manager._evidence_directive = ""
    manager._active_turn_identity = ("codex", "gpt-5.6")
    briefing = (
        "## You are Scout — Research Analyst\n\n"
        "Tier: specialist. Permission ceiling: standard.\n\n"
        "## Standing instructions\nAlways verify sources before reporting."
    )
    override = TurnOverride(
        provider="codex",
        system_extra=briefing,
        tool_context={"tool_origin": "society", "delivery": "written"},
    )
    token = _TURN_OVERRIDE.set(override)
    try:
        system = manager._build_system_prompt()
    finally:
        _TURN_OVERRIDE.reset(token)

    runtime_line = _provider_identity_directive("codex", "gpt-5.6", "this agent")
    req = BrainRequest(
        messages=(BrainMessage(role="user", content="Summarize the quarterly report."),),
        system=system,
    )
    for provider in ("codex", "antigravity", "opencode", "claude-cli"):
        prompt = _render_cli_brain_prompt(provider, req)
        assert "## You are Scout — Research Analyst" in prompt, provider
        assert "Always verify sources before reporting." in prompt, provider
        assert "one to three short sentences" not in prompt, provider
        assert "Never claim an action or result" not in prompt, provider
        assert runtime_line in prompt, provider
        assert "REPLY LANGUAGE" in prompt, provider


@pytest.mark.parametrize("tool_call", ["a tool call", "a verified tool call"])
def test_society_sandbox_briefing_survives_cli_flattening(tool_call: str) -> None:
    from dodaios.core.protocols import BrainMessage, BrainRequest
    from dodaios.plugins.brain.cli_prompt_context import extract_society_briefing

    briefing = (
        "You are Coder. You write verified scripts.\n"
        "Execution environment: isolated Linux code sandbox, Python 3.12."
    )
    system = (
        f"{briefing}\n\n"
        f"Never claim an action or result unless {tool_call} in this turn returned it;\n\n"
        f"{_MANDATORY}"
    )
    assert extract_society_briefing(system) == briefing
    req = BrainRequest(
        messages=(BrainMessage(role="user", content="Run the test."),),
        system=system,
    )
    prompt = _render_cli_brain_prompt("codex", req)
    assert "Execution environment: isolated Linux code sandbox" in prompt
    assert "one to three short sentences" not in prompt
    assert "Never claim an action or result" not in prompt


def test_render_structured_prompt_preserves_multiturn_assistant_messages() -> None:
    from types import SimpleNamespace

    from dodaios.plugins.brain.cli_prompt_context import render_structured_prompt

    req = SimpleNamespace(
        system="Return ONLY valid JSON.",
        messages=(
            SimpleNamespace(role="user", content="Draft v1."),
            SimpleNamespace(role="assistant", content='{"draft": 1}'),
            SimpleNamespace(role="user", content="Now add version 2."),
        ),
    )
    prompt = render_structured_prompt(req)
    assert "Return ONLY valid JSON." in prompt
    assert "User: Draft v1." in prompt
    assert 'Assistant: {"draft": 1}' in prompt
    assert "User: Now add version 2." in prompt
    assert prompt.index("User: Draft v1.") < prompt.index('Assistant: {"draft": 1}')
    assert prompt.index('Assistant: {"draft": 1}') < prompt.index("User: Now add version 2.")
