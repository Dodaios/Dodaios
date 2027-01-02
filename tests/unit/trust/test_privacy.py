"""The privacy overview reads what is configured; it decides nothing."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dodaios.brain import manager, resolver, voice_key
from dodaios.core import config
from dodaios.core.bus import EventBus
from dodaios.core.config import PROVIDER_SECRET_CANDIDATES, load_config
from dodaios.trust import privacy


def _cfg(**over):
    base = {
        "brain": SimpleNamespace(
            primary="gemini", realtime=SimpleNamespace(provider="openai-realtime")
        ),
        "tts": SimpleNamespace(provider="piper-local"),
        "stt": SimpleNamespace(provider="faster-whisper"),
        "memory": SimpleNamespace(learning=SimpleNamespace(provider="")),
        "integrations": SimpleNamespace(
            telegram=SimpleNamespace(enabled=True), discord=SimpleNamespace(enabled=False)
        ),
        "screen_context": SimpleNamespace(enabled=False),
    }
    base.update(over)
    return SimpleNamespace(**base)


def test_providers_in_use_name_each_role_and_whether_it_is_local(monkeypatch) -> None:
    monkeypatch.setattr(
        privacy, "is_local_provider", lambda pid: "local" in pid or "whisper" in pid
    )
    monkeypatch.setattr(privacy, "_provider_label", lambda pid: pid.upper())
    rows = privacy.providers_in_use(_cfg())
    assert [(r["role"], r["provider"], r["local"]) for r in rows] == [
        ("brain", "gemini", False),
        ("realtime", "openai-realtime", False),
        ("tts", "piper-local", True),
        ("stt", "faster-whisper", True),
    ]
    assert rows[0]["label"] == "GEMINI"


def test_the_overview_lists_channels_screen_and_memory(monkeypatch) -> None:
    monkeypatch.setattr(
        privacy,
        "connected_accounts",
        lambda: [{"id": "gmail", "label": "Gmail", "category": "mail", "status": "connected"}],
    )
    monkeypatch.setattr(
        privacy,
        "memory_state",
        lambda: {"available": True, "count": 12, "learning_paused": False, "paused_until": None},
    )
    monkeypatch.setattr(privacy, "is_local_provider", lambda pid: pid.endswith("local"))
    monkeypatch.setattr(privacy, "_provider_label", lambda pid: pid)
    out = privacy.overview(_cfg())
    assert out["accounts"][0]["id"] == "gmail"
    assert out["memory"]["count"] == 12
    assert out["channels"] == ["telegram"]
    assert out["screen_context"] is False
    assert [p["provider"] for p in out["cloud"]] == ["gemini", "openai-realtime", "faster-whisper"]


def test_the_overview_paints_without_a_vault_or_a_catalog(monkeypatch) -> None:
    monkeypatch.setattr(privacy, "connected_accounts", lambda: [])
    out = privacy.overview(_cfg())
    assert out["memory"]["available"] is False
    assert out["known_recipients"] == 0


def test_local_providers_are_spec_derived_with_obvious_names_as_a_fallback() -> None:
    assert privacy.is_local_provider("ollama")
    assert privacy.is_local_provider("faster-whisper")
    assert not privacy.is_local_provider("gemini")
    assert not privacy.is_local_provider("")


SPEECH = '[tts]\nprovider = "piper-local"\n[stt]\nprovider = "faster-whisper"\n'


def _roles_that_leave(tmp_path, monkeypatch, text: str) -> list[str]:
    for slots in PROVIDER_SECRET_CANDIDATES.values():
        for _slot, env in slots:
            monkeypatch.delenv(env, raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setattr(manager, "_keyless_provider_is_rescued_by_oauth", lambda _name: False)
    path = tmp_path / "jarvis.toml"
    path.write_text(text, encoding="utf-8")
    return [row["role"] for row in privacy.providers_in_use(load_config(path)) if not row["local"]]


def _ollama(settings: str) -> str:
    return f'[brain]\nprimary = "ollama"\n[brain.providers.ollama]\n{settings}\n'


def _tier(name: str, provider: str) -> str:
    return f'[brain.{name}]\nprovider = "{provider}"\nfallback_provider = "gemini"\n'


def test_a_server_on_this_machine_is_local(tmp_path, monkeypatch) -> None:
    here = _ollama('base_url = "http://127.0.0.1:11434"\nmodel = "qwen3.5:9b"')
    assert _roles_that_leave(tmp_path, monkeypatch, here + SPEECH) == []


@pytest.mark.parametrize(
    ("role", "text"),
    [
        ("brain", _ollama('base_url = "http://203.0.113.9:11434"') + SPEECH),
        ("brain", _ollama('model = "gpt-oss:120b-cloud"') + SPEECH),
        ("brain", _ollama('tool_model = "gpt-oss:120b-cloud"') + SPEECH),
        ("brain", _ollama('cu_model = "gpt-oss:120b-cloud"') + SPEECH),
        (
            "brain",
            _ollama("") + '[brain.router]\nprovider = "ollama"\nmodel = "x:1b-cloud"\n' + SPEECH,
        ),
        (
            "brain",
            '[brain]\nprimary = "local-openai"\n[brain.providers.local-openai]\n'
            'base_url = "https://api.example.com/v1"\n' + SPEECH,
        ),
        ("stt", _ollama("") + SPEECH + 'fallback = "groq-api"\n'),
        ("tts", _ollama("") + SPEECH.replace("[stt]", 'fallback = "gemini-flash-tts"\n[stt]')),
        ("brain", _ollama("").replace("[brain]", '[brain]\ndeep_brain = "gemini"') + SPEECH),
        ("brain", _ollama("") + '[brain.tool_model]\nprovider = "openai"\n' + SPEECH),
        ("brain", _ollama("") + '[brain.worker]\nprovider = "claude-api"\n' + SPEECH),
        ("brain", _ollama("") + _tier("router", "ollama") + SPEECH),
        ("realtime", _ollama("") + _tier("realtime", "local-realtime") + SPEECH),
    ],
    ids=["remote-ollama", "cloud-model", "cloud-tool-model", "cloud-cu-model", "cloud-router-model"]
    + ["hosted-server", "stt-fallback", "tts-fallback"]
    + ["deep", "tool-model", "worker", "router-fallback", "realtime-fallback"],
)
def test_a_local_provider_that_sends_data_away_is_not_local(
    tmp_path, monkeypatch, role: str, text: str
) -> None:
    assert _roles_that_leave(tmp_path, monkeypatch, text) == [role]


def test_a_stored_key_names_who_answers_when_the_local_brain_does_not(
    tmp_path, monkeypatch
) -> None:
    """Nobody chose it, but the question goes there: the page has to say so."""
    here = _ollama('model = "qwen3.5:9b"') + SPEECH
    voice = here + '[brain.realtime]\nprovider = "openai-realtime"\n'
    keys: set[str] = set()
    installed = SimpleNamespace(available=lambda: ["ollama", "openrouter", "openai"])
    monkeypatch.setattr(resolver, "_registry", installed)
    monkeypatch.setattr(voice_key, "voice_key_slots", lambda _cfg: {"openai_api_key"})
    monkeypatch.setattr(config, "get_provider_secret", lambda name: "made-up" * (name in keys))
    assert _roles_that_leave(tmp_path, monkeypatch, here) == []
    keys.add("openai")  # it pays for the live voice call and answers nothing else
    assert _roles_that_leave(tmp_path, monkeypatch, voice) == ["realtime"]
    keys.add("openrouter")
    assert _roles_that_leave(tmp_path, monkeypatch, here) == ["brain"]
    # The real chain does what the page says.
    brain = manager.BrainManager(load_config(tmp_path / "jarvis.toml"), EventBus(), tools={})
    brain._registry = installed  # type: ignore[assignment]
    brain._dead_providers.clear()
    assert "openrouter" in {name for name, _ in brain._build_fallback_chain("fast")}
