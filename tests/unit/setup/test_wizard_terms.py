"""The interactive wizard's finish step requires accepting the Terms of Use.

Guards the installer-path fix: the CLI wizard now records terms acceptance +
onboarding completion so the desktop app does not re-run its own onboarding,
and declining the terms stops setup instead of silently completing it.
"""

from __future__ import annotations

import pytest

from dodaios.setup import state, wizard
from dodaios.setup.onboarding_meta import CURRENT_TERMS_VERSION


def test_finalize_declined_terms_raises_and_skips_completion(monkeypatch) -> None:
    """Declining the terms raises _TermsDeclined and never marks setup complete."""
    calls: list[str] = []

    def decline(*args, **kwargs):
        calls.append("ask")
        return False

    monkeypatch.setattr(wizard, "_ask_yesno", decline)
    monkeypatch.setattr(state, "mark_setup_complete", lambda: calls.append("setup"))
    monkeypatch.setattr(state, "accept_terms", lambda version: calls.append("accept"))
    monkeypatch.setattr(state, "mark_onboarding_complete", lambda: calls.append("complete"))

    with pytest.raises(wizard._TermsDeclined):
        wizard.step_finalize()

    assert calls == ["ask"]  # stopped at the terms prompt, before autostart


def test_finalize_accepted_terms_records_and_completes(monkeypatch, capsys) -> None:
    """Accepting records terms + onboarding completion + the setup marker."""
    calls: list[tuple[str, str | bool | None]] = []
    monkeypatch.setattr(wizard, "_ask_yesno", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        wizard,
        "_apply_autostart_choice",
        lambda enabled: calls.append(("autostart", enabled)),
    )
    monkeypatch.setattr(state, "mark_setup_complete", lambda: calls.append(("setup", None)))
    monkeypatch.setattr(state, "accept_terms", lambda version: calls.append(("accept", version)))
    monkeypatch.setattr(
        state,
        "mark_onboarding_complete",
        lambda: calls.append(("complete", None)),
    )

    wizard.step_finalize()

    assert calls == [
        ("accept", CURRENT_TERMS_VERSION),
        ("autostart", True),
        ("complete", None),
        ("setup", None),
    ]
    output = capsys.readouterr().out
    assert "token.personaljarvis.ai" in output
    assert "Cloudflare" in output
    assert "Figma" in output
    assert "mandatory statutory liability" in output
    assert "authorization codes, PKCE verifiers" in output
    assert "refresh tokens" in output
    assert "authors run no server" not in output
    assert "receive none of your data" not in output


def test_finalize_defaults_autostart_to_false(monkeypatch) -> None:
    prompts: list[tuple[str, bool]] = []

    def fake_ask(prompt: str, default: bool = False) -> bool:
        prompts.append((prompt, default))
        return "terms" in prompt.lower()

    monkeypatch.setattr(wizard, "_ask_yesno", fake_ask)
    monkeypatch.setattr(wizard, "_apply_autostart_choice", lambda _enabled: None)
    monkeypatch.setattr(state, "mark_setup_complete", lambda: None)
    monkeypatch.setattr(state, "accept_terms", lambda _v: None)
    monkeypatch.setattr(state, "mark_onboarding_complete", lambda: None)

    wizard.step_finalize()
    assert any("automatically at login" in p and d is False for p, d in prompts)


def test_external_deps_does_not_install_claude_cli_without_confirmation(monkeypatch) -> None:
    from types import SimpleNamespace

    from dodaios.setup import dependencies as deps

    def _status(
        present: bool, version: str = "", path: str = "", hint: str = ""
    ) -> SimpleNamespace:
        return SimpleNamespace(present=present, version=version, path=path, install_hint=hint)

    installed: list[bool] = []
    monkeypatch.setattr(deps, "check_node", lambda: _status(True, "v20", "/usr/bin/node"))
    monkeypatch.setattr(deps, "check_npm", lambda: _status(True, "10.0", "/usr/bin/npm"))
    monkeypatch.setattr(
        deps, "check_claude_cli", lambda: _status(False, hint="npm i -g @anthropic-ai/claude-code")
    )
    monkeypatch.setattr(
        deps, "check_openclaw", lambda: _status(False, hint="npm i -g openclaw")
    )
    monkeypatch.setattr(
        deps,
        "install_claude_cli",
        lambda: installed.append(True) or (True, _status(True, "1.0", "/usr/bin/claude")),
    )
    asked: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        wizard,
        "_ask_yesno",
        lambda prompt, default=False: asked.append((prompt, default)) or False,
    )

    wizard.step_dependency_check()

    assert asked == [("Install @anthropic-ai/claude-code globally via npm?", False)]
    assert installed == []
