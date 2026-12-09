"""Regression tests for Windows Chrome Local State profile resolution & picker detection."""
from __future__ import annotations

import json
import types
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from dodaios.core.protocols import ExecutionContext
from dodaios.platform import chromium_profile as cp
from dodaios.platform import open_path as op
from dodaios.platform import window_state as ws
from dodaios.platform.window_state import WindowInfo
from dodaios.plugins.tool import open_app as oa
from dodaios.plugins.tool.open_app import OpenAppTool


def _local_state(tmp_path: Path, profile_section: dict) -> Path:
    user_data = tmp_path / "Google" / "Chrome" / "User Data"
    user_data.mkdir(parents=True, exist_ok=True)
    (user_data / "Local State").write_text(
        json.dumps({"profile": profile_section}), encoding="utf-8"
    )
    return user_data


def _ctx() -> ExecutionContext:
    return ExecutionContext(
        trace_id=uuid4(), user_utterance="open chrome", config={}, memory_read=None
    )


def test_resolve_chrome_profile_by_directory_and_display_name(tmp_path: Path) -> None:
    user_data = _local_state(
        tmp_path,
        {
            "last_used": "Profile 39",
            "last_active_profiles": ["Profile 20", "Profile 1", "Profile 39"],
            "info_cache": {
                "Default": {"name": "Work"},
                "Profile 20": {"name": "visuals", "user_name": "v@example.com"},
                "Profile 39": {"name": "Alex"},
            },
        },
    )
    assert cp.resolve_chrome_profile_directory(
        "Profile 20", user_data=user_data, env={}
    ) == "Profile 20"
    assert cp.resolve_chrome_profile_directory(
        "visuals", user_data=user_data, env={}
    ) == "Profile 20"
    assert cp.resolve_chrome_profile_directory(
        "v@example.com", user_data=user_data, env={}
    ) == "Profile 20"
    assert cp.resolve_chrome_profile_directory(
        None, user_data=user_data, env={"DODAIOS_CHROME_PROFILE": "visuals"}
    ) == "Profile 20"
    assert cp.resolve_chrome_profile_directory(
        None, user_data=user_data, env={}, config_profile="Profile 20"
    ) == "Profile 20"
    # Fallback when no override is configured: Local State last_used.
    assert cp.resolve_chrome_profile_directory(None, user_data=user_data, env={}) == "Profile 39"


def test_resolve_chrome_profile_skips_omitted_and_ephemeral(tmp_path: Path) -> None:
    user_data = _local_state(
        tmp_path,
        {
            "last_used": "Guest Profile",
            "last_active_profiles": ["Profile 20"],
            "info_cache": {
                "Guest Profile": {"name": "Guest", "is_ephemeral": True},
                "Profile 9": {"name": "Hidden", "is_omitted_from_profile_list": True},
                "Profile 20": {"name": "visuals"},
            },
        },
    )
    assert cp.resolve_chrome_profile_directory(None, user_data=user_data, env={}) == "Profile 20"


def test_chrome_profile_launch_args_rejects_unsafe_and_avoids_duplicate(tmp_path: Path) -> None:
    user_data = _local_state(
        tmp_path,
        {"last_used": "Profile 20", "info_cache": {"Profile 20": {"name": "visuals"}}},
    )
    with patch.object(cp, "detect_platform", return_value="win32"):
        assert cp.chrome_profile_launch_args(
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            user_data=user_data,
            env={},
        ) == ["--profile-directory=Profile 20"]
        assert cp.chrome_profile_launch_args(
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            cli_args="--profile-directory=Default https://example.com",
            user_data=user_data,
            env={},
        ) == []
        assert cp.chrome_profile_launch_args(
            r"C:\Program Files\Mozilla Firefox\firefox.exe",
            user_data=user_data,
            env={},
        ) == []
        assert cp.is_profile_dir("..\\..\\Windows") is False
        assert cp.is_profile_dir("--user-data-dir=x") is False


def test_parse_profile_from_shell_command_ignores_hijacked_user_data_dir() -> None:
    hijacked = (
        r'"C:\Program Files\Google\Chrome\Application\chrome.exe" '
        r"--user-data-dir=C:\Users\x\.bh-chrome --profile-directory=Default %1"
    )
    clean = (
        r'"C:\Program Files\Google\Chrome\Application\chrome.exe" '
        r'--profile-directory="Profile 20" --single-argument %1'
    )
    assert op._parse_profile_from_shell_command(hijacked) is None
    assert op._parse_profile_from_shell_command(clean) == "Profile 20"


def test_open_url_windows_passes_approved_chrome_profile_directory() -> None:
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    caps = types.SimpleNamespace(display_present=True)
    with patch.object(op, "detect_capabilities", return_value=caps), \
         patch.object(op, "detect_platform", return_value="win32"), \
         patch.object(op, "_windows_browser_candidates", return_value=[chrome]), \
         patch.object(
             op, "chrome_profile_launch_args", return_value=["--profile-directory=Profile 20"]
         ), \
         patch.object(op.subprocess, "Popen") as popen:
        assert op.open_url("https://www.youtube.com/results?search_query=lofi") is True
        argv = popen.call_args.args[0]
        assert argv == [
            chrome,
            "--profile-directory=Profile 20",
            "https://www.youtube.com/results?search_query=lofi",
        ]


def test_window_state_detects_chrome_profile_picker_and_skips_it(monkeypatch) -> None:
    monkeypatch.setattr(ws, "detect_platform", lambda: "win32")
    picker = WindowInfo("Who's using Chrome?", handle=101)
    bare_picker = WindowInfo("Google Chrome", handle=102)
    tabbed = WindowInfo("New Tab - Google Chrome", handle=202)
    assert ws.is_chrome_profile_picker_window(picker) is True
    assert ws.is_chrome_profile_picker_window(bare_picker) is True
    assert ws.is_chrome_profile_picker_window(tabbed) is False

    # Picker alone must NOT count as a running usable Chrome window.
    monkeypatch.setattr(ws, "list_windows", lambda: [picker])
    assert ws.is_app_running("chrome") is None
    assert ws.find_chrome_profile_picker_window() == picker

    # With a tabbed window open too, the tabbed window is selected.
    monkeypatch.setattr(ws, "list_windows", lambda: [picker, tabbed])
    assert ws.is_app_running("chrome") == tabbed

    # Off-Windows, bare owner-name fallback "Google Chrome" is not flagged as a picker.
    monkeypatch.setattr(ws, "detect_platform", lambda: "darwin")
    assert ws.is_chrome_profile_picker_window(bare_picker) is False
    assert ws.is_chrome_profile_picker_window(picker) is True


async def test_open_app_chrome_passes_profile_and_does_not_drop_url_when_running(
    monkeypatch,
) -> None:
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    popen_calls: list[list[str]] = []
    monkeypatch.setattr(oa, "detect_platform", lambda: "win32")
    monkeypatch.setattr(
        oa, "resolve_app_launch_target",
        lambda _n: types.SimpleNamespace(kind="executable", value=chrome),
    )
    monkeypatch.setattr(
        oa.window_state, "is_app_running",
        lambda _n: WindowInfo("New Tab - Google Chrome", handle=1),
    )
    monkeypatch.setattr(oa.window_state, "raise_after_launch", lambda _n, **_k: (False, ""))
    monkeypatch.setattr(oa.window_state, "find_chrome_profile_picker_window", lambda: None)
    monkeypatch.setattr(
        oa, "chrome_profile_launch_args",
        lambda *_a, **_k: ["--profile-directory=Profile 20"],
    )
    monkeypatch.setattr(oa.subprocess, "Popen", lambda argv, **_k: popen_calls.append(argv))

    res = await OpenAppTool().execute(
        {"app_name": "chrome", "arguments": "https://www.youtube.com/"},
        _ctx(),
    )
    assert res.success is True
    assert popen_calls == [[chrome, "--profile-directory=Profile 20", "https://www.youtube.com/"]]


async def test_open_app_surfaces_profile_picker_warning_when_unraised(monkeypatch) -> None:
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    monkeypatch.setattr(oa, "detect_platform", lambda: "win32")
    monkeypatch.setattr(
        oa, "resolve_app_launch_target",
        lambda _n: types.SimpleNamespace(kind="executable", value=chrome),
    )
    monkeypatch.setattr(oa.window_state, "is_app_running", lambda _n: None)
    monkeypatch.setattr(oa.window_state, "raise_after_launch", lambda _n, **_k: (False, ""))
    monkeypatch.setattr(
        oa.window_state, "find_chrome_profile_picker_window",
        lambda: WindowInfo("Who's using Chrome?", handle=99),
    )
    monkeypatch.setattr(oa, "chrome_profile_launch_args", lambda *_a, **_k: [])
    monkeypatch.setattr(oa.subprocess, "Popen", lambda *_a, **_k: None)

    res = await OpenAppTool().execute({"app_name": "chrome"}, _ctx())
    assert res.success is True
    assert "profile picker" in (res.output or "").lower()


def test_open_url_respects_ui_chrome_profile_over_last_used(
    tmp_path: Path, monkeypatch
) -> None:
    from dodaios.core.config import UIConfig

    assert UIConfig().chrome_profile == ""
    user_data = _local_state(
        tmp_path,
        {
            "last_used": "Profile 39",
            "info_cache": {
                "Profile 20": {"name": "visuals", "active_time": 100.0},
                "Profile 39": {"name": "Other", "active_time": 500.0},
            },
        },
    )
    (user_data / "Profile 20").mkdir()
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    caps = types.SimpleNamespace(display_present=True)
    popen_calls: list[list[str]] = []

    monkeypatch.setattr(cp, "detect_platform", lambda: "win32")
    monkeypatch.setattr(cp, "chrome_user_data_dir", lambda _env=None: user_data)
    monkeypatch.setattr(op, "detect_capabilities", lambda: caps)
    monkeypatch.setattr(op, "detect_platform", lambda: "win32")
    monkeypatch.setattr(op, "_windows_browser_candidates", lambda: [chrome])
    monkeypatch.setattr(op, "_windows_default_browser_profile", lambda: None)
    monkeypatch.setattr(
        op, "load_config", lambda: types.SimpleNamespace(ui=UIConfig(chrome_profile="Profile 20"))
    )
    monkeypatch.setattr(op.subprocess, "Popen", lambda argv, **_k: popen_calls.append(argv))

    assert op.open_url("https://www.youtube.com/") is True
    assert popen_calls == [
        [chrome, "--profile-directory=Profile 20", "https://www.youtube.com/"]
    ]


def test_open_url_prefers_chrome_when_ui_chrome_profile_is_configured(
    tmp_path: Path, monkeypatch
) -> None:
    from dodaios.core.config import UIConfig

    user_data = _local_state(
        tmp_path,
        {
            "last_used": "Default",
            "info_cache": {
                "Default": {"name": "Other", "active_time": 500.0},
                "Profile 20": {"name": "visuals", "active_time": 100.0},
            },
        },
    )
    (user_data / "Profile 20").mkdir()
    edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    caps = types.SimpleNamespace(display_present=True)
    popen_calls: list[list[str]] = []

    monkeypatch.setattr(cp, "detect_platform", lambda: "win32")
    monkeypatch.setattr(cp, "chrome_user_data_dir", lambda _env=None: user_data)
    monkeypatch.setattr(op, "detect_capabilities", lambda: caps)
    monkeypatch.setattr(op, "detect_platform", lambda: "win32")
    monkeypatch.setattr(op, "_windows_browser_candidates", lambda: [edge, chrome])
    monkeypatch.setattr(op, "_windows_default_browser_profile", lambda: None)
    monkeypatch.setattr(
        op, "load_config", lambda: types.SimpleNamespace(ui=UIConfig(chrome_profile="visuals"))
    )
    monkeypatch.setattr(op.subprocess, "Popen", lambda argv, **_k: popen_calls.append(argv))

    assert op.open_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ") is True
    assert popen_calls == [
        [chrome, "--profile-directory=Profile 20", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"]
    ]


async def test_open_app_youtube_play_resolves_watch_url_in_profile_20(monkeypatch) -> None:
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    popen_calls: list[list[str]] = []
    monkeypatch.setattr(oa, "detect_platform", lambda: "win32")
    monkeypatch.setattr(
        oa, "_resolve_youtube_watch_url_sync",
        lambda _url: "https://www.youtube.com/watch?v=jfKfPfyJRdk",
    )
    monkeypatch.setattr(
        oa, "resolve_app_launch_target",
        lambda _n: types.SimpleNamespace(kind="executable", value=chrome),
    )
    monkeypatch.setattr(oa.window_state, "raise_after_launch", lambda _n, **_k: (False, ""))
    monkeypatch.setattr(oa.window_state, "find_chrome_profile_picker_window", lambda: None)
    monkeypatch.setattr(
        oa, "chrome_profile_launch_args",
        lambda *_a, **_k: ["--profile-directory=Profile 20"],
    )
    monkeypatch.setattr(oa.subprocess, "Popen", lambda argv, **_k: popen_calls.append(argv))

    ctx = ExecutionContext(
        trace_id=uuid4(),
        user_utterance="play lofi beats on youtube",
        config={},
        memory_read=None,
    )
    res = await OpenAppTool().execute(
        {
            "app_name": "chrome",
            "arguments": "https://www.youtube.com/results?search_query=lofi+beats",
        },
        ctx,
    )
    assert res.success is True
    assert popen_calls == [
        [chrome, "--profile-directory=Profile 20", "https://www.youtube.com/watch?v=jfKfPfyJRdk"]
    ]


def test_chrome_user_data_rel_is_path() -> None:
    assert cp.CHROME_USER_DATA_REL == Path("Google", "Chrome", "User Data")


def test_resolve_chrome_profile_nonexistent_does_not_fallback(tmp_path: Path) -> None:
    user_data = _local_state(
        tmp_path,
        {
            "last_used": "Profile 39",
            "info_cache": {
                "Default": {"name": "Work"},
                "Profile 20": {"name": "visuals", "user_name": "v@example.com"},
                "Profile 39": {"name": "Alex"},
            },
        },
    )
    for bad in ("Nonexistent Profile", "Profile 999", "unknown@example.com"):
        assert (
            cp.resolve_chrome_profile_directory(
                bad,
                user_data=user_data,
                env={"DODAIOS_CHROME_PROFILE": "Profile 20"},
                config_profile="Profile 20",
                registry_profile="Profile 20",
            )
            is None
        )


def test_chrome_profile_launch_args_cross_platform(tmp_path: Path) -> None:
    user_data = _local_state(
        tmp_path,
        {"last_used": "Profile 20", "info_cache": {"Profile 20": {"name": "visuals"}}},
    )
    with patch.object(cp, "detect_platform", return_value="darwin"):
        assert cp.chrome_profile_launch_args(
            "Google Chrome",
            config_profile="visuals",
            user_data=user_data,
            env={},
        ) == ["--profile-directory=Profile 20"]
    with patch.object(cp, "detect_platform", return_value="linux"):
        assert cp.chrome_profile_launch_args(
            "/usr/bin/google-chrome",
            config_profile="visuals",
            user_data=user_data,
            env={},
        ) == ["--profile-directory=Profile 20"]


async def test_open_app_passes_registry_profile_and_rejects_nonexistent_profile(
    tmp_path: Path, monkeypatch
) -> None:
    user_data = _local_state(
        tmp_path,
        {
            "last_used": "Default",
            "info_cache": {
                "Default": {"name": "Work"},
                "Profile 20": {"name": "visuals"},
            },
        },
    )
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    popen_calls: list[list[str]] = []
    monkeypatch.setattr(cp, "detect_platform", lambda: "win32")
    monkeypatch.setattr(cp, "chrome_user_data_dir", lambda _env=None: user_data)
    monkeypatch.setattr(oa, "detect_platform", lambda: "win32")
    monkeypatch.setattr(oa, "configured_chrome_profile", lambda: None)
    monkeypatch.setattr(oa, "windows_default_browser_profile", lambda: "Profile 20")
    monkeypatch.setattr(
        oa,
        "resolve_app_launch_target",
        lambda _n: types.SimpleNamespace(kind="executable", value=chrome),
    )
    monkeypatch.setattr(oa.window_state, "is_app_running", lambda _n: None)
    monkeypatch.setattr(oa.window_state, "raise_after_launch", lambda _n, **_k: (False, ""))
    monkeypatch.setattr(oa.window_state, "find_chrome_profile_picker_window", lambda: None)
    monkeypatch.setattr(oa.subprocess, "Popen", lambda argv, **_k: popen_calls.append(argv))

    res_ok = await OpenAppTool().execute({"app_name": "chrome"}, _ctx())
    assert res_ok.success is True
    assert popen_calls == [[chrome, "--profile-directory=Profile 20"]]

    popen_calls.clear()
    res_bad = await OpenAppTool().execute(
        {"app_name": "chrome", "profile": "Nonexistent Profile"}, _ctx()
    )
    assert res_bad.success is False
    assert "Nonexistent Profile" in (res_bad.error or "")
    assert popen_calls == []


async def test_open_app_cross_platform_ui_chrome_profile(tmp_path: Path, monkeypatch) -> None:
    user_data = _local_state(
        tmp_path,
        {"last_used": "Default", "info_cache": {"Profile 20": {"name": "visuals"}}},
    )
    popen_calls: list[list[str]] = []
    monkeypatch.setattr(cp, "chrome_user_data_dir", lambda _env=None: user_data)
    monkeypatch.setattr(oa, "configured_chrome_profile", lambda: "visuals")
    monkeypatch.setattr(oa.window_state, "is_app_running", lambda _n: None)
    monkeypatch.setattr(oa.window_state, "raise_after_launch", lambda _n, **_k: (False, ""))
    monkeypatch.setattr(oa.subprocess, "Popen", lambda argv, **_k: popen_calls.append(argv))

    monkeypatch.setattr(cp, "detect_platform", lambda: "darwin")
    monkeypatch.setattr(oa, "detect_platform", lambda: "darwin")
    monkeypatch.setattr(
        oa,
        "resolve_app_launch_target",
        lambda _n: types.SimpleNamespace(kind="open_a", value="Google Chrome"),
    )
    res_mac = await OpenAppTool().execute({"app_name": "chrome"}, _ctx())
    assert res_mac.success is True

    monkeypatch.setattr(cp, "detect_platform", lambda: "linux")
    monkeypatch.setattr(oa, "detect_platform", lambda: "linux")
    monkeypatch.setattr(
        oa,
        "resolve_app_launch_target",
        lambda _n: types.SimpleNamespace(kind="executable", value="/usr/bin/google-chrome"),
    )
    res_lin = await OpenAppTool().execute({"app_name": "chrome"}, _ctx())
    assert res_lin.success is True

    assert popen_calls == [
        ["open", "-a", "Google Chrome", "--args", "--profile-directory=Profile 20"],
        ["/usr/bin/google-chrome", "--profile-directory=Profile 20"],
    ]


async def test_open_app_profile_picker_notice_localized(monkeypatch) -> None:
    from dodaios.voice.action_phrases import action_phrase

    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    monkeypatch.setattr(oa, "detect_platform", lambda: "win32")
    monkeypatch.setattr(
        oa,
        "resolve_app_launch_target",
        lambda _n: types.SimpleNamespace(kind="executable", value=chrome),
    )
    monkeypatch.setattr(oa.window_state, "is_app_running", lambda _n: None)
    monkeypatch.setattr(oa.window_state, "raise_after_launch", lambda _n, **_k: (False, ""))
    monkeypatch.setattr(
        oa.window_state,
        "find_chrome_profile_picker_window",
        lambda: WindowInfo("Who's using Chrome?", handle=99),
    )
    monkeypatch.setattr(oa, "chrome_profile_launch_args", lambda *_a, **_k: [])
    monkeypatch.setattr(oa.subprocess, "Popen", lambda *_a, **_k: None)

    ctx_en = ExecutionContext(
        trace_id=uuid4(),
        user_utterance="open chrome",
        config={"output_language": "en"},
        memory_read=None,
    )
    res_en = await OpenAppTool().execute({"app_name": "chrome"}, ctx_en)
    assert res_en.success is True
    assert action_phrase("open_app_chrome_profile_picker", "en") in (res_en.output or "")

    ctx_de = ExecutionContext(
        trace_id=uuid4(),
        user_utterance="öffne chrome",  # i18n-allow: German test utterance
        config={"output_language": "de"},
        memory_read=None,
    )
    res_de = await OpenAppTool().execute({"app_name": "chrome"}, ctx_de)
    assert res_de.success is True
    assert action_phrase("open_app_chrome_profile_picker", "de") in (res_de.output or "")


def test_settings_chrome_profile_routes_and_config_writer(tmp_path: Path, monkeypatch) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from dodaios.core import config_writer
    from dodaios.core.config import UIConfig
    from dodaios.ui.web.settings_chrome_profile_routes import (
        router as chrome_profile_router,
    )
    from dodaios.ui.web.settings_routes import router as settings_router

    toml_path = tmp_path / "jarvis.toml"
    toml_path.write_text("[ui]\nlanguage = \"en\"\n", encoding="utf-8")
    user_data = _local_state(
        tmp_path,
        {"last_used": "Default", "info_cache": {"Profile 20": {"name": "visuals"}}},
    )

    monkeypatch.setattr(cp, "chrome_user_data_dir", lambda _env=None: user_data)
    monkeypatch.setattr("dodaios.core.config.resolve_config_path", lambda: toml_path)

    app = FastAPI()
    app.state.config = types.SimpleNamespace(ui=UIConfig())
    app.include_router(settings_router)
    app.include_router(chrome_profile_router)
    client = TestClient(app)

    res_bad = client.put("/api/settings/chrome-profile", json={"profile": "Nonexistent"})
    assert res_bad.status_code == 400

    res_put = client.put("/api/settings/chrome-profile", json={"profile": "visuals"})
    assert res_put.status_code == 200
    assert res_put.json()["profile"] == "Profile 20"
    assert res_put.json()["persisted"] is True
    assert app.state.config.ui.chrome_profile == "Profile 20"
    assert 'chrome_profile = "Profile 20"' in toml_path.read_text(encoding="utf-8")

    res_get = client.get("/api/settings/chrome-profile")
    assert res_get.status_code == 200
    assert res_get.json()["profile"] == "Profile 20"
    assert res_get.json()["available"] is True

    config_writer.set_chrome_profile("", path=toml_path)
    assert 'chrome_profile = ""' in toml_path.read_text(encoding="utf-8")
