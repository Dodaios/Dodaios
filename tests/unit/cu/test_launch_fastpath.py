"""Unit tests for the deterministic Computer-Use launch-only fast-path."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.control import CancelToken
from dodaios.core.protocols import HarnessTask
from dodaios.cu import engine as cu_engine
from dodaios.cu.launch_fastpath import (
    detect_launch_only_goal,
    try_launch_only_fastpath,
    verify_app_launched,
)


class TestDetectLaunchOnlyGoal:
    @pytest.mark.parametrize(
        ("goal", "expected_app"),
        [
            ("open Notepad", "Notepad"),
            ("Launch Calculator!", "Calculator"),
            ("please open Spotify.", "Spotify"),
            ("can you start Visual Studio Code", "Visual Studio Code"),
            ("abrir Spotify", "Spotify"),
            ("por favor abrir Calculadora", "Calculadora"),
            ("abre Terminal", "Terminal"),
            ("iniciar Chrome", "Chrome"),
            ("starten Firefox", "Firefox"),  # i18n-allow
            ("open the Slack app", "Slack"),
            ("\u6253\u5f00 Safari", "Safari"),
        ],
    )
    def test_detects_pure_app_launch_goals(self, goal: str, expected_app: str) -> None:
        intent = detect_launch_only_goal(goal)
        assert intent is not None
        assert intent.app_name == expected_app

    @pytest.mark.parametrize(
        "goal",
        [
            "",
            "   ",
            "open Notepad and type hello world",
            "launch Chrome then navigate to docs",
            "open Spotify, play jazz",
            "open https://example.com",
            "open github.com",
            "open C:\\Users\\demo\\notes.txt",
            "open /etc/hosts",
            "click the save button",
            "open it",
            "open settings",
            "open a very long application name with too many words",
            "abrir Chrome e pesquisar clima",
        ],
    )
    def test_rejects_multi_step_urls_paths_and_ambiguous_goals(self, goal: str) -> None:
        assert detect_launch_only_goal(goal) is None


async def test_verify_app_launched_polls_until_match() -> None:
    calls = 0

    def probe(name: str) -> str | None:
        nonlocal calls
        calls += 1
        return f"{name} - Window" if calls >= 2 else None

    ok, title = await verify_app_launched(
        "Notepad",
        timeout_s=1.0,
        poll_interval_s=0.01,
        window_probe=probe,
    )
    assert ok is True
    assert title == "Notepad - Window"
    assert calls == 2


async def test_verify_app_launched_respects_cancel_token() -> None:
    token = CancelToken()
    token.cancel("user_stop")
    ok, title = await verify_app_launched(
        "Notepad",
        timeout_s=1.0,
        cancel_token=token,
        window_probe=lambda _name: "Notepad",
    )
    assert ok is False
    assert title == ""


async def test_fastpath_completes_without_vision_calls() -> None:
    dispatched: list[tuple[str, dict[str, Any]]] = []

    async def fake_dispatch(
        _ctx: Any, tool_name: str, args: dict[str, Any], _trace_id: Any
    ) -> tuple[bool, str]:
        dispatched.append((tool_name, args))
        return True, "launched Notepad"

    ctx = SimpleNamespace(tools={"open_app": object()}, tool_executor=object())
    res = await try_launch_only_fastpath(
        "open Notepad",
        ctx,
        trace_id="t1",
        settle_scale=0.1,
        dispatch_tool=fake_dispatch,
        permission_block=lambda _d: None,
        window_probe=lambda name: f"Untitled - {name}",
    )
    assert res is not None
    assert res.status == "verified"
    assert res.app_name == "Notepad"
    assert "Untitled - Notepad" in res.proof
    assert dispatched == [("open_app", {"app_name": "Notepad"})]


async def test_fastpath_fails_open_when_verification_misses() -> None:
    async def fake_dispatch(
        _ctx: Any, _tool_name: str, _args: dict[str, Any], _trace_id: Any
    ) -> tuple[bool, str]:
        return True, "launched"

    ctx = SimpleNamespace(tools={"open_app": object()}, tool_executor=object())
    res = await try_launch_only_fastpath(
        "open Calculator",
        ctx,
        trace_id="t1",
        settle_scale=0.0,
        dispatch_tool=fake_dispatch,
        permission_block=lambda _d: None,
        window_probe=lambda _name: None,
    )
    assert res is None


async def test_fastpath_surfaces_permission_block() -> None:
    async def fake_dispatch(
        _ctx: Any, _tool_name: str, _args: dict[str, Any], _trace_id: Any
    ) -> tuple[bool, str]:
        return False, "[permission_needed:screen_recording] denied"

    ctx = SimpleNamespace(tools={"open_app": object()}, tool_executor=object())
    res = await try_launch_only_fastpath(
        "open Notes",
        ctx,
        trace_id="t1",
        dispatch_tool=fake_dispatch,
        permission_block=lambda detail: (
            "Screen Recording is required." if "permission_needed" in detail else None
        ),
        window_probe=lambda _name: "Notes",
    )
    assert res is not None
    assert res.status == "blocked_permission"
    assert "Screen Recording" in res.detail


async def test_run_cu_loop_uses_fastpath_and_skips_vision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.cu import launch_fastpath

    vision_called = False

    async def boom_vision(*_a: Any, **_kw: Any) -> Any:
        nonlocal vision_called
        vision_called = True
        raise AssertionError("vision brain must not be called on fast-path hit")

    async def fake_dispatch(
        _ctx: Any, tool_name: str, args: dict[str, Any], _trace_id: Any
    ) -> tuple[bool, str]:
        assert tool_name == "open_app"
        assert args == {"app_name": "Notepad"}
        return True, "opened"

    monkeypatch.setattr(cu_engine, "_wayland_refusal", lambda: None)
    monkeypatch.setattr(cu_engine, "_dispatch_tool", fake_dispatch)
    monkeypatch.setattr(cu_engine, "call_vision_brain", boom_vision)
    monkeypatch.setattr(launch_fastpath, "_default_window_probe", lambda name: f"Untitled - {name}")

    ctx = SimpleNamespace(
        tools={"open_app": object()},
        tool_executor=object(),
        brain_manager=object(),
        bus=None,
        settle_scale=0.0,
    )
    task = HarnessTask(prompt="open Notepad", timeout_s=30)
    chunks = [chunk async for chunk in cu_engine.run_cu_loop(task, ctx)]

    assert vision_called is False
    assert chunks[-1].is_final is True
    assert chunks[-1].exit_code == 0
    assert "Untitled - Notepad" in chunks[-1].stdout
