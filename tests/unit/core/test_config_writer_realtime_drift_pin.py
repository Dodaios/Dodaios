"""A Gemini voice choice survives the drift guard and a restart.

Saving a GPT-Live profile pins ``brain.realtime`` in the drift-guard reference
(``scripts/config-soll.json``). The guard repairs every pinned key that  # i18n-allow
differs in ``jarvis.toml``, so a later switch to Gemini that only wrote the TOML
was put back to ``openai-live-subscription`` on the guard's next run, and the
app booted on ChatGPT Live again. These tests replay that sequence on temp files.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest
import tomlkit

from dodaios.core import config_writer
from dodaios.core.config import clear_config_cache, load_config
from dodaios.core.google_access import set_google_live_access

_CHATGPT_LIVE_PROFILE = {
    "configured": True,
    "auth_mode": "chatgpt_subscription",
    "subscription_voice": "cove",
    "subscription_backend_model": "gpt-5.5",
}


@pytest.fixture
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    config_path = tmp_path / "jarvis.toml"
    config_path.write_text('[brain]\nprimary = "gemini"\n', encoding="utf-8")
    baseline_path = tmp_path / "config-soll.json"  # i18n-allow
    baseline_path.write_text("{}\n", encoding="utf-8")  # i18n-allow: filename false positive
    monkeypatch.setattr(config_writer, "_config_soll_path", lambda: baseline_path)  # i18n-allow
    return config_path, baseline_path


def _run_drift_guard(config_path: Path, baseline_path: Path) -> None:
    """Apply the guard's repair rule: every pinned key present in the TOML gets its pin."""
    desired = json.loads(baseline_path.read_text(encoding="utf-8"))  # i18n-allow
    doc = tomlkit.parse(config_path.read_text(encoding="utf-8"))
    for section, keys in desired.items():
        if not isinstance(keys, dict):
            continue
        table = doc
        for part in section.split("."):
            table = table.get(part) if table is not None else None
        if table is None:
            continue
        for key, value in keys.items():
            if key in table and table[key] != value:
                table[key] = value
    config_path.write_text(tomlkit.dumps(doc), encoding="utf-8")


def _restart(config_path: Path) -> str:
    clear_config_cache()
    return load_config(config_path).brain.realtime.provider


def test_gemini_choice_after_chatgpt_live_survives_guard_and_restart(
    paths: tuple[Path, Path],
) -> None:
    config_path, baseline_path = paths
    config_writer.set_live_profile(_CHATGPT_LIVE_PROFILE, path=config_path)
    assert _restart(config_path) == "openai-live-subscription"

    config_writer.set_realtime_provider("gemini-live", path=config_path)
    _run_drift_guard(config_path, baseline_path)

    assert _restart(config_path) == "gemini-live"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))  # i18n-allow
    assert baseline["brain.realtime"]["provider"] == "gemini-live"  # i18n-allow


def test_gemini_access_choice_survives_guard_and_restart(paths: tuple[Path, Path]) -> None:
    config_path, baseline_path = paths
    config_writer.set_live_profile(_CHATGPT_LIVE_PROFILE, path=config_path)

    set_google_live_access("subscription", path=config_path)
    _run_drift_guard(config_path, baseline_path)

    assert _restart(config_path) == "gemini-live"


def test_switch_without_a_pin_adds_none(paths: tuple[Path, Path]) -> None:
    config_path, baseline_path = paths

    config_writer.set_realtime_provider("gemini-live", path=config_path)
    config_writer.set_realtime_fallback_provider("grok-realtime", path=config_path)

    assert json.loads(baseline_path.read_text(encoding="utf-8")) == {}  # i18n-allow
    realtime = tomllib.loads(config_path.read_text(encoding="utf-8"))["brain"]["realtime"]
    assert realtime == {"provider": "gemini-live", "fallback_provider": "grok-realtime"}


def test_switch_without_a_reference_file_still_saves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "jarvis.toml"
    config_path.write_text("[brain]\n", encoding="utf-8")
    missing = tmp_path / "absent.json"
    monkeypatch.setattr(config_writer, "_config_soll_path", lambda: missing)  # i18n-allow

    config_writer.set_realtime_provider("gemini-live", path=config_path)

    assert not missing.exists()
    assert _restart(config_path) == "gemini-live"


def test_switching_away_from_live_clears_stale_model_and_cache(
    paths: tuple[Path, Path],
) -> None:
    config_path, baseline_path = paths
    config_writer.set_live_profile(_CHATGPT_LIVE_PROFILE, path=config_path)
    assert load_config(config_path).brain.realtime.model == "gpt-live-1-codex"

    config_writer.set_realtime_provider("gemini-live", path=config_path)

    # Without calling clear_config_cache() manually, load_config reflects the switch.
    reloaded = load_config(config_path)
    assert reloaded.brain.realtime.provider == "gemini-live"
    assert reloaded.brain.realtime.model == ""
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))  # i18n-allow
    assert baseline["brain.realtime"]["provider"] == "gemini-live"
    assert baseline["brain.realtime"]["model"] == ""


def test_google_live_access_clears_stale_realtime_model(
    paths: tuple[Path, Path],
) -> None:
    config_path, baseline_path = paths
    config_writer.set_live_profile(_CHATGPT_LIVE_PROFILE, path=config_path)

    set_google_live_access("subscription", path=config_path)

    reloaded = load_config(config_path)
    assert reloaded.brain.realtime.provider == "gemini-live"
    assert reloaded.brain.realtime.model == ""
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))  # i18n-allow
    assert baseline["brain.realtime"]["model"] == ""


def test_set_live_profile_preserves_fallbacks_and_syncs_env_overrides(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path, _baseline_path = paths
    config_path.write_text(
        '[brain]\nprimary = "gemini"\n'
        '[brain.realtime]\nprovider = "gemini-live"\n'
        'fallback_provider = "grok-realtime"\n'
        'fallback_provider_2 = "vertex-live"\n',
        encoding="utf-8",
    )
    # Simulate stale ENV left by the drift guard from an earlier subscription save.
    monkeypatch.setenv("JARVIS__LIVE__AUTH_MODE", "chatgpt_subscription")
    monkeypatch.setenv("JARVIS__LIVE__SUBSCRIPTION_BACKEND_MODEL", "old-sub-model")

    config_writer.set_live_profile(
        {
            "configured": True,
            "auth_mode": "api_key",
            "voice": "gleam",
            "backend_model": "gpt-6-luna",
            "subscription_backend_model": "new-sub-model",
        },
        path=config_path,
    )

    saved = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert saved["brain"]["realtime"]["fallback_provider"] == "grok-realtime"
    assert saved["brain"]["realtime"]["fallback_provider_2"] == "vertex-live"
    loaded = load_config(config_path)
    assert loaded.live.auth_mode == "api_key"
    assert loaded.live.subscription_backend_model == "new-sub-model"
    assert loaded.brain.realtime.provider == "openai-live"
    assert loaded.brain.realtime.fallback_provider == "grok-realtime"


def test_retired_voice_pipeline_migration_moves_drift_pin(
    paths: tuple[Path, Path],
) -> None:
    config_path, baseline_path = paths
    config_path.write_text(
        '[brain.realtime]\nprovider = "gemini-live"\n'
        '[voice]\nmode = "realtime"\nprofile = "codex-subscription-voice"\n',
        encoding="utf-8",
    )
    baseline_path.write_text(
        json.dumps({"brain.realtime": {"provider": "gemini-live", "model": "old-model"}}),
        encoding="utf-8",
    )

    assert config_writer.migrate_retired_voice_pipeline(path=config_path) is True
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))  # i18n-allow
    assert baseline["brain.realtime"]["provider"] == "openai-live-subscription"
    assert baseline["brain.realtime"]["model"] == "gpt-live-1-codex"


def test_voice_speed_survives_reload_without_changing_billing(paths: tuple[Path, Path]) -> None:
    config_path, baseline_path = paths
    for speed in ("fast", "standard"):
        config_writer.set_live_profile(
            {**_CHATGPT_LIVE_PROFILE, "subscription_speed": speed}, path=config_path
        )
        _run_drift_guard(config_path, baseline_path)
        assert _restart(config_path) == "openai-live-subscription"
        assert load_config(config_path).live.for_session().subscription_speed == speed
