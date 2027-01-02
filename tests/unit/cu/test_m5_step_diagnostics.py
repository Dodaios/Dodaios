"""M5 per-step diagnostics regressions (offline, no GUI, no billable calls)."""

from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

import dodaios.cu.engine as engine_mod
from dodaios.core.protocols import ExecutionContext, HarnessTask, Observation, UIANode
from dodaios.cu.brain_call import BrainReply
from dodaios.cu.capture import Frame
from dodaios.cu.geometry import CoordinateMapper, MonitorInfo
from dodaios.plugins.tool import click_element as ce


def test_judge_prompt_has_navigation_addendum_without_hardcoded_shortcut() -> None:
    assert "FOLLOW-THE-LINK" in engine_mod._NAVIGATION_JUDGE_ADDENDUM
    assert "intermediate" in engine_mod._NAVIGATION_JUDGE_ADDENDUM.lower()
    assert "iana.org" not in engine_mod._JUDGE_SYSTEM
    assert "example.com" not in engine_mod._JUDGE_SYSTEM


@pytest.mark.asyncio
async def test_click_element_success_carries_uia_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    node = UIANode(
        role="Hyperlink",
        name="Learn more",
        bounds=(950, 700, 120, 24),
        enabled=True,
    )

    class _Vision:
        async def observe(self) -> Observation:
            return Observation(
                trace_id=uuid.uuid4(),
                timestamp_ns=0,
                screenshot_path=None,
                screenshot_hash="",
                nodes=(node,),
                window_title="Example Domain",
            )

    recorded: list[tuple[int, int, str, bool]] = []

    def _fake_click(x: int, y: int, button: str, double: bool, **_kw: Any) -> None:
        recorded.append((x, y, button, double))

    monkeypatch.setattr(ce, "_click_windows", _fake_click)
    monkeypatch.setattr(
        ce, "_foreground_window_signature", lambda: ("handle", 4242, (0, 0, 100, 100)),
    )
    monkeypatch.setattr(ce, "os", SimpleNamespace(name="nt"))

    tool = ce.ClickElementTool(vision_source=_Vision())
    ctx = ExecutionContext(trace_id=uuid.uuid4(), user_utterance="cu", config={}, memory_read=None)
    result = await tool.execute({"name": "Learn more"}, ctx)

    assert result.success is True
    out = str(result.output or "")
    assert "Learn more" in out
    assert "role=Hyperlink" in out
    assert "rect=(950,700,120,24)" in out
    assert "window=4242" in out
    assert "matches=1" in out
    assert "stability=shallow" in out
    assert "sk-" not in out and "token" not in out.lower()
    assert recorded == [(1010, 712, "left", False)]


def test_step_diag_is_privacy_conscious() -> None:
    proof = engine_mod._redact_proof("  line1\nline2  with   spaces  ", 220)
    assert proof == "line1 line2 with spaces"
    long_proof = engine_mod._redact_proof("x" * 500, 220)
    assert len(long_proof) <= 220


@pytest.mark.asyncio
async def test_run_cu_loop_emits_step_diag_log_without_extra_progress_chunk(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monitor = MonitorInfo(left=0, top=0, width=800, height=600, is_primary=True)
    frame = Frame(
        jpeg=b"\xff\xd8\xff",
        sha256="f1",
        thumb=b"same",
        image_width=800,
        image_height=600,
        mapper=CoordinateMapper(0, 0, 800, 600, 800, 600),
        captured_at_ns=0,
        stable=True,
    )
    replies = iter([
        BrainReply(
            text='{"action": "click_element", "name": "Learn more"}',
            provider="fake",
            model="m1",
        ),
        BrainReply(text='{"action": "done", "reason": "ok"}', provider="fake", model="m1"),
        BrainReply(text='{"done": true, "proof": "shown"}', provider="fake", model="m1"),
    ])

    async def _fake_call_vision(_manager: Any, **_kwargs: Any) -> BrainReply:
        return next(replies)

    async def _fake_snapshot(**_kw: Any) -> tuple[list[str], str, str | None, list[Any]]:
        return (["Learn more"], "", None, [])

    async def _fake_dispatch(
        _ctx: Any, _tool: str, _args: dict[str, Any], _trace: Any,
    ) -> tuple[bool, str]:
        return (
            True,
            "Clicked element 'Learn more' at (10,20) "
            "[role=Hyperlink rect=(0,10,20,20) window=42 matches=1 stability=shallow]",
        )

    sig = ("handle", 42, (0, 0, 800, 600))
    target = SimpleNamespace(
        window=SimpleNamespace(handle=42), rect=(0, 0, 800, 600), signature=sig,
    )

    async def _async_sig() -> tuple[Any, ...]:
        return sig

    monkeypatch.setattr(engine_mod, "_wayland_refusal", lambda: None)
    monkeypatch.setattr(engine_mod, "list_monitors", lambda: [monitor])
    monkeypatch.setattr(engine_mod, "select_capture_target", lambda *_a, **_kw: monitor)
    monkeypatch.setattr(engine_mod, "read_foreground_target", lambda: target)
    monkeypatch.setattr(engine_mod, "foreground_matches_or_same_app", lambda *_a, **_kw: True)
    monkeypatch.setattr(engine_mod, "capture_stable_frame", lambda *_a, **_kw: frame)
    monkeypatch.setattr(engine_mod, "foreground_ui_snapshot", _fake_snapshot)
    monkeypatch.setattr(engine_mod, "_foreground_title", lambda: "Browser")
    monkeypatch.setattr(engine_mod, "_live_window_state_signature", _async_sig)
    monkeypatch.setattr(engine_mod, "_dispatch_tool", _fake_dispatch)
    monkeypatch.setattr(engine_mod, "call_vision_brain", _fake_call_vision)

    task = HarnessTask(prompt="Click Learn more")
    ctx = SimpleNamespace(
        brain_manager=object(),
        tool_executor=object(),
        bus=None,
        step_budget=5,
        settle_scale=0.0,
    )
    with caplog.at_level(logging.INFO, logger="dodaios.cu.engine"):
        results = [r async for r in engine_mod.run_cu_loop(task, ctx)]

    assert results[-1].exit_code == 0
    assert not any("local-only" in (r.stdout or "") for r in results)
    diag_records = [rec.message for rec in caplog.records if "diag:" in rec.message]
    assert len(diag_records) == 1
    assert "brain=fake(m1)" in diag_records[0]
    assert "role=Hyperlink" in diag_records[0]
    assert "window=('handle', 42" in diag_records[0]
