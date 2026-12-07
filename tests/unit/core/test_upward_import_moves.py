"""Behaviour of the core code that used to import a higher package, pinned before it moved."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.core import config as cfg

# ------------------------------------------------------------------ config validators


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("whisper_bar", "jarvis_bar"),
        (" Orb ", "jarvis_bar"),
        ("PET", "jarvis_bar"),
        ("mascot", "jarvis_bar"),
        ("voice_orb", "voice_orb"),
        ("none", "none"),
        ("something_new", "something_new"),
    ],
)
def test_orb_style_maps_legacy_values(raw: str, expected: str) -> None:
    assert cfg.UIConfig(orb_style=raw).orb_style == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Ctrl+Shift+V", "ctrl_shift_v"),
        ("v+shift+ctrl", "ctrl_shift_v"),
        ("ctrl+shift+insert", "ctrl+shift+insert"),
        ("SHIFT_INSERT", "shift_insert"),
        ("ctrl+dragon", "auto"),
        ("ctrl+shift", "auto"),
        ("nonsense", "auto"),
        ("", "auto"),
        (None, "auto"),
    ],
)
def test_paste_chord_is_normalised(raw: object, expected: str) -> None:
    assert cfg.DictationConfig(paste_chord=raw).paste_chord == expected


# ------------------------------------------------------------------ first-run marker


def test_setup_marker_is_written_beside_the_state_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.setup import state

    monkeypatch.setattr(state, "_DEFAULT_STATE_PATH", tmp_path / "data" / "setup_state.json")
    assert state.is_first_run() is True
    state.mark_setup_complete()
    marker = tmp_path / "data" / ".setup-complete"
    expected = f"Setup completed on Python {sys.version.split()[0]}\n"
    assert marker.read_text(encoding="utf-8") == expected
    assert state.is_first_run() is False


# ------------------------------------------------------------------ ack brain endpoint


def test_ollama_ack_endpoint_own_value_wins() -> None:
    from dodaios.core.ack_brain_config import OllamaAckProviderConfig

    assert (
        OllamaAckProviderConfig(model="m", endpoint=" http://own:1/ ").resolved_endpoint()
        == "http://own:1"
    )


def test_ollama_ack_endpoint_follows_the_shared_address(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.core.ack_brain_config import OllamaAckProviderConfig

    seen: dict[str, object] = {}

    def resolve(provider: str, **kwargs: object) -> SimpleNamespace:
        seen.update(provider=provider, **kwargs)
        return SimpleNamespace(base_url="lan-box:11434/v1/")

    monkeypatch.setenv("OLLAMA_HOST", "0.0.0.0:5555")
    monkeypatch.setattr(cfg, "resolve_provider_endpoint", resolve)
    assert OllamaAckProviderConfig(model="m").resolved_endpoint() == "http://lan-box:11434"
    assert seen == {"provider": "ollama", "vendor_default_base_url": "http://localhost:5555"}


def test_ollama_ack_endpoint_falls_back_to_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.core.ack_brain_config import OllamaAckProviderConfig

    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setattr(
        cfg, "resolve_provider_endpoint", lambda *a, **k: SimpleNamespace(base_url="")
    )
    assert OllamaAckProviderConfig(model="m").resolved_endpoint() == "http://localhost:11434"


# ------------------------------------------------------------------ worker provider slugs


def _worker(provider: str, model: str | None = "m", effort: str = "high") -> SimpleNamespace:
    worker = SimpleNamespace(provider=provider, model=model, reasoning_effort=effort)
    return SimpleNamespace(brain=SimpleNamespace(worker=worker))


@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        ("openai-codex", "codex"),
        ("chatgpt", "codex"),
        ("codex", "codex"),
        ("claude-subscription", "claude-cli"),
        ("claude-code", "claude-cli"),
        ("openai-api", "openai"),
        ("gemini", "gemini"),
        ("grok-build", "grok-build"),
    ],
)
def test_worker_selection_maps_the_provider(provider: str, expected: str) -> None:
    from dodaios.core.model_selection import worker_selection

    chosen = worker_selection(_worker(provider))
    assert (chosen.provider, chosen.model, chosen.reasoning_effort) == (expected, "m", "high")


def test_worker_selection_is_none_without_a_provider() -> None:
    from dodaios.core.model_selection import worker_selection

    assert worker_selection(_worker("")) is None
    assert worker_selection(SimpleNamespace()) is None
    assert worker_selection(SimpleNamespace(brain=SimpleNamespace(worker=None))) is None


@pytest.mark.parametrize(
    ("previous", "selected", "changed"),
    [
        (None, None, False),
        ("chatgpt", "openai-codex", False),
        ("codex", "chatgpt", False),
        ("grok-cli", "grok-build", False),
        ("grokbuild", "grok-cli", False),
        ("openclaw-claude", "claude-api", False),
        (" Gemini ", "gemini", False),
        ("claude-api", "gemini", True),
        ("openai-codex", "grok-build", True),
        (None, "gemini", True),
        ("gemini", None, True),
    ],
)
def test_worker_provider_changed(previous: str | None, selected: str | None, changed: bool) -> None:
    from dodaios.core.config_writer import worker_provider_changed

    assert worker_provider_changed(previous, selected) is changed


# ------------------------------------------------------------------ CLI install dirs on PATH


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_ensure_cli_paths_adds_each_known_home_dir_once(
    platform: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.core import path_augment

    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(path_augment, "_settled_overflow", None)
    for name in (".local/bin", ".grok/bin", ".claude/local"):
        (tmp_path / name).mkdir(parents=True)
    monkeypatch.setenv("PATH", "")
    added = [p for p in path_augment.ensure_cli_paths() if str(p).startswith(str(tmp_path))]
    expected = [
        str(tmp_path / ".local" / "bin"),
        str(tmp_path / ".grok" / "bin"),
        str(tmp_path / ".claude" / "local"),
    ]
    assert sorted(added) == sorted(expected)
    assert path_augment.ensure_cli_paths() == []


# ------------------------------------------------------------------ the Claude subscription seat


def test_claude_api_slot_is_a_seat_only_with_a_subscription_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import dodaios.claude_auth as claude_auth
    from dodaios.brain import task_seats

    calls: list[str] = []
    state: dict[str, object] = {"status": SimpleNamespace(connected=True, mode="subscription")}

    class FakeService:
        def status(self) -> object:
            calls.append("status")
            current = state["status"]
            if isinstance(current, Exception):
                raise current
            return current

    monkeypatch.setattr(claude_auth, "ClaudeAuthService", FakeService)
    monkeypatch.setattr(task_seats, "_claude_login", None)
    assert task_seats.subscription_seat("claude-api") == ("claude-api", "claude-cli")
    assert task_seats.subscription_seat("claude-api") == ("claude-api", "claude-cli")
    assert calls == ["status"]  # cached

    for status in (SimpleNamespace(connected=True, mode="api_key"), RuntimeError("no cli")):
        state["status"] = status
        monkeypatch.setattr(task_seats, "_claude_login", None)
        assert task_seats.subscription_seat("claude-api") is None


# ------------------------------------------------------------------ background service start


@pytest.fixture
def spawn_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    from dodaios.desktop_shell import relauncher

    seen: dict[str, object] = {}
    monkeypatch.setattr(relauncher, "fresh_user_env", lambda: {"BASE": "1"})

    def workdir(root: str) -> str:
        seen["root"] = root
        return "/work"

    monkeypatch.setattr(relauncher, "restart_workdir", workdir)
    return seen


def test_service_starts_detached_on_posix(spawn_env, monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.core import background_service as bg
    from dodaios.desktop_shell import relauncher
    from dodaios.ui import background_launch as launch

    monkeypatch.setattr(sys, "platform", "linux")
    started: list[tuple] = []
    monkeypatch.setattr(
        relauncher, "spawn_detached", lambda argv, cwd, env: started.append((argv, cwd, env))
    )
    assert launch.spawn_service(after_pid=7, persistent=True, port=9) is True
    argv, cwd, env = started[0]
    assert argv == bg.service_command(after_pid=7, persistent=True, port=9)
    assert cwd == "/work"
    assert env["BASE"] == "1" and env["PYTHONIOENCODING"] == "utf-8"
    assert spawn_env["root"] == bg.source_root()


def test_service_start_failure_is_reported_not_raised(
    spawn_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.desktop_shell import relauncher
    from dodaios.ui import background_launch as launch

    monkeypatch.setattr(sys, "platform", "linux")

    def boom(*_a: object, **_k: object) -> None:
        raise OSError("no")

    monkeypatch.setattr(relauncher, "spawn_detached", boom)
    assert launch.spawn_service(after_pid=None) is False


def test_service_starts_outside_the_job_on_windows(
    spawn_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.core import background_service as bg
    from dodaios.desktop_shell import relauncher
    from dodaios.ui import background_launch as launch

    monkeypatch.setattr(sys, "platform", "win32")
    popen: list[tuple] = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: popen.append((argv, kw)))
    assert launch.spawn_service(after_pid=3) is True
    argv, kwargs = popen[0]
    assert argv == bg.service_command(after_pid=3)
    assert kwargs == relauncher.detached_popen_kwargs(cwd="/work", env=kwargs["env"])
    assert kwargs["env"]["PYTHONIOENCODING"] == "utf-8"


@pytest.mark.parametrize(("code", "ok"), [(0, True), (5, False)])
def test_service_start_falls_back_to_wmi_when_breakaway_is_refused(
    spawn_env, monkeypatch: pytest.MonkeyPatch, code: int, ok: bool
) -> None:
    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
    from dodaios.ui import background_launch as launch

    monkeypatch.setattr(sys, "platform", "win32")

    def refused(*_a: object, **_k: object) -> None:
        raise PermissionError("job")

    runs: list[tuple] = []

    def run(cmd: list[str], **kw: object) -> SimpleNamespace:
        runs.append((cmd, kw))
        return SimpleNamespace(returncode=code)

    monkeypatch.setattr(subprocess, "Popen", refused)
    monkeypatch.setattr(subprocess, "run", run)
    assert launch.spawn_service(after_pid=3) is ok
    cmd, kwargs = runs[0]
    assert cmd[:4] == ["powershell", "-NoProfile", "-NonInteractive", "-Command"]
    assert "Win32_Process" in cmd[4] and "CurrentDirectory='/work'" in cmd[4]
    assert kwargs == {
        "creationflags": NO_WINDOW_CREATIONFLAGS,
        "capture_output": True,
        "timeout": 30,
        "check": False,
    }


def test_wmi_start_errors_are_reported_not_raised(
    spawn_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui import background_launch as launch

    monkeypatch.setattr(sys, "platform", "win32")

    def refused(*_a: object, **_k: object) -> None:
        raise PermissionError("job")

    def broken(*_a: object, **_k: object) -> None:
        raise OSError("powershell")

    monkeypatch.setattr(subprocess, "Popen", refused)
    monkeypatch.setattr(subprocess, "run", broken)
    assert launch.spawn_service(after_pid=3) is False
    monkeypatch.setattr(subprocess, "Popen", broken)
    assert launch.spawn_service(after_pid=3) is False


def test_service_log_sits_beside_the_desktop_log() -> None:
    from dodaios.core import background_service as bg
    from dodaios.desktop_shell.desktop_log import desktop_log_path

    assert bg.log_path() == desktop_log_path().with_name("jarvis_background.log")
    assert os.fspath(bg.log_path()).endswith("jarvis_background.log")
