"""Unit tests for Chromium/Brave/Edge profile resolution & picker guard (13.2c)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.core.protocols import ExecutionContext
from dodaios.platform import chromium_profile as cp
from dodaios.plugins.tool import open_app as open_app_mod


def _write_local_state(tmp_path: Path, payload: dict) -> Path:
    (tmp_path / "Local State").write_text(json.dumps(payload), encoding="utf-8")
    return tmp_path


def test_detect_chromium_browser_and_aliases() -> None:
    assert cp.detect_chromium_browser("chrome.exe") == "chrome"
    assert cp.detect_chromium_browser(r"C:\Program Files\Google\Chrome\chrome.exe") == "chrome"
    assert cp.detect_chromium_browser("brave-browser") == "brave"
    assert cp.detect_chromium_browser("msedge") == "edge"
    assert cp.detect_chromium_browser("notepad.exe") is None
    assert cp.is_chromium_browser("brave") is True
    assert cp.is_chrome_exe("chrome") is True
    assert cp.is_chrome_exe("brave") is False


def test_is_profile_dir_rejects_traversal_and_flags() -> None:
    assert cp.is_profile_dir("Default") is True
    assert cp.is_profile_dir("Profile 1") is True
    assert cp.is_profile_dir("Work Profile") is True
    for bad in ("", "../etc", "--remote-debugging-port=9222", ".hidden", "trail.", " lead"):
        assert cp.is_profile_dir(bad) is False


def test_extract_and_build_profile_directory_arg() -> None:
    assert cp.extract_profile_directory_arg('--profile-directory="Profile 2"') == "Profile 2"
    assert cp.extract_profile_directory_arg("--profile-directory=Default") == "Default"
    assert cp.extract_profile_directory_arg("--profile-directory=../evil") is None
    assert cp.build_profile_directory_arg("Default") == "--profile-directory=Default"
    assert cp.build_profile_directory_arg("Work Profile") == '--profile-directory="Work Profile"'


def test_read_and_resolve_profiles_from_local_state(tmp_path: Path) -> None:
    _write_local_state(
        tmp_path,
        {
            "profile": {
                "last_used": "Profile 2",
                "info_cache": {
                    "Default": {
                        "name": "Personal",
                        "gaia_name": "Alex",
                        "user_name": "alex@example.com",
                        "active_time": 100.0,
                    },
                    "Profile 2": {
                        "name": "Work",
                        "gaia_name": "Alex Work",
                        "user_name": "work@example.com",
                        "active_time": 200.0,
                    },
                    "Guest Profile": {"name": "Guest", "active_time": 999.0},
                    "Profile 3": {"name": "Temp", "is_ephemeral": True, "active_time": 999.0},
                },
            }
        },
    )
    profiles = cp.read_chromium_profiles("brave", user_data=tmp_path)
    assert [p.directory for p in profiles] == ["Profile 2", "Default"]
    assert cp.resolve_chromium_profile_dir("brave", user_data=tmp_path) == "Profile 2"
    assert (
        cp.resolve_chromium_profile_dir(
            "brave", requested="alex@example.com", user_data=tmp_path
        )
        == "Default"
    )
    assert (
        cp.resolve_chromium_profile_dir("brave", requested="Work", user_data=tmp_path)
        == "Profile 2"
    )
    assert (
        cp.resolve_chromium_profile_dir("brave", requested="Missing", user_data=tmp_path)
        is None
    )


def test_single_profile_and_corrupt_json_degrade_cleanly(tmp_path: Path) -> None:
    _write_local_state(
        tmp_path,
        {"profile": {"info_cache": {"Default": {"name": "Only", "active_time": 10.0}}}},
    )
    assert cp.resolve_chromium_profile_dir("chrome", user_data=tmp_path) is None

    (tmp_path / "Local State").write_text("{not json", encoding="utf-8")
    assert cp.read_chromium_profiles("chrome", user_data=tmp_path) == []
    assert cp.resolve_chromium_profile_dir("chrome", user_data=tmp_path) is None


def test_profile_picker_detection_ignores_tabbed_windows() -> None:
    assert cp.is_profile_picker_title("Who's using Chrome?") is True
    assert cp.is_profile_picker_title("Who's using Brave?") is True
    assert cp.is_profile_picker_title("Google Chrome") is True
    assert cp.is_profile_picker_title("Example Domain - Google Chrome") is False
    windows = [
        SimpleNamespace(title="Example Domain - Google Chrome"),
        SimpleNamespace(title="Who's using Brave?"),
    ]
    picked = cp.find_chromium_profile_picker_window(windows)
    assert picked is not None
    assert picked.title == "Who's using Brave?"


@pytest.mark.asyncio
async def test_open_app_appends_chromium_profile_and_picker_suffix(monkeypatch) -> None:
    spawned: list[tuple[object, str]] = []
    monkeypatch.setattr(open_app_mod, "_is_plausible_app_name", lambda _n: (True, "", ""))
    monkeypatch.setattr(
        open_app_mod,
        "resolve_app_launch_target",
        lambda _n: SimpleNamespace(kind="executable", value="chrome.exe"),
    )
    monkeypatch.setattr(
        open_app_mod,
        "_spawn_launch_target",
        lambda target, cli_args: spawned.append((target.value, cli_args)),
    )
    monkeypatch.setattr(
        open_app_mod.window_state, "is_app_running", lambda _n: None,
    )
    monkeypatch.setattr(
        open_app_mod.window_state, "raise_after_launch", lambda _n, maximize=True: (False, ""),
    )
    monkeypatch.setattr(
        cp, "resolve_chromium_profile_dir", lambda browser, requested="": "Profile 2",
    )
    monkeypatch.setattr(
        cp, "find_chromium_profile_picker_window", lambda: SimpleNamespace(title="Chrome"),
    )

    tool = open_app_mod.OpenAppTool()
    ctx = ExecutionContext(
        trace_id=uuid.uuid4(),
        user_utterance="open chrome",
        config={"output_language": "en"},
        memory_read=None,
    )
    res = await tool.execute(
        {"app_name": "chrome", "profile": "Work", "reuse_existing": False},
        ctx,
    )
    assert res.success is True
    assert spawned == [("chrome.exe", '--profile-directory="Profile 2"')]
    assert "profile picker is open" in (res.output or "").lower()
