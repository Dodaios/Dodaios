"""Unit tests for the click_element tool.

A fake vision source feeds a hand-built UIAutomation Observation so the
tool can be exercised without a live desktop. ``_click_windows`` is
patched on the click_element module namespace to record the coordinates
it would have clicked.
"""
from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from dodaios.core.protocols import ExecutionContext, Observation, UIANode
from dodaios.plugins.tool.click_element import ClickElementTool


def _ctx() -> ExecutionContext:
    return ExecutionContext(
        trace_id=uuid4(),
        user_utterance="test",
        config={},
        memory_read=None,
        approved_by="auto",
    )


class _FakeVisionSource:
    """Returns a fixed Observation built from the given nodes."""

    def __init__(self, nodes: tuple[UIANode, ...]) -> None:
        self._nodes = nodes

    async def observe(self) -> Observation:
        return Observation(
            trace_id=uuid4(),
            timestamp_ns=0,
            screenshot_path=None,
            screenshot_hash="",
            nodes=self._nodes,
            window_title="Test",
        )


@pytest.fixture(autouse=True)
def stable_foreground(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "dodaios.plugins.tool.click_element._foreground_window_signature",
        lambda: ("handle", 11, (0, 0, 800, 600)),
    )


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int, str, bool]]:
    """Patch _click_windows so the test runs cross-platform and records calls."""
    calls: list[tuple[int, int, str, bool]] = []

    def _record(
        x: int,
        y: int,
        button: str,
        double: bool,
        **_kwargs,
    ) -> None:
        calls.append((x, y, button, double))

    monkeypatch.setattr(
        "dodaios.plugins.tool.click_element._click_windows", _record
    )
    # Force the Windows native path so the recorder is hit on every platform.
    monkeypatch.setattr("dodaios.plugins.tool.click_element.os", SimpleNamespace(name="nt"))
    return calls


@pytest.mark.asyncio
async def test_click_by_name_hits_center_of_node(
    recorder: list[tuple[int, int, str, bool]],
) -> None:
    nodes = (
        UIANode(role="Button", name="Save", bounds=(10, 20, 100, 40), enabled=True),
        UIANode(role="Button", name="Cancel", bounds=(200, 20, 80, 40), enabled=True),
    )
    tool = ClickElementTool(vision_source=_FakeVisionSource(nodes))

    result = await tool.execute({"name": "save"}, _ctx())

    assert result.success is True
    # Center of (10, 20, 100, 40) -> (10 + 50, 20 + 20) = (60, 40).
    assert recorder == [(60, 40, "left", False)]
    assert "Save" in result.output


@pytest.mark.asyncio
async def test_role_filter_narrows_correctly(
    recorder: list[tuple[int, int, str, bool]],
) -> None:
    nodes = (
        UIANode(role="Edit", name="Item", bounds=(0, 0, 50, 50), enabled=True),
        UIANode(role="Button", name="Item", bounds=(300, 100, 60, 20), enabled=True),
    )
    tool = ClickElementTool(vision_source=_FakeVisionSource(nodes))

    result = await tool.execute({"name": "item", "role": "Button"}, _ctx())

    assert result.success is True
    # Only the Button "Item" should match -> center of (300, 100, 60, 20).
    assert recorder == [(330, 110, "left", False)]
    assert "Button" in result.output


@pytest.mark.asyncio
async def test_nth_selects_second_match(
    recorder: list[tuple[int, int, str, bool]],
) -> None:
    nodes = (
        UIANode(role="ListItem", name="Row", bounds=(0, 0, 100, 20), enabled=True),
        UIANode(role="ListItem", name="Row", bounds=(0, 30, 100, 20), enabled=True),
        UIANode(role="ListItem", name="Row", bounds=(0, 60, 100, 20), enabled=True),
    )
    tool = ClickElementTool(vision_source=_FakeVisionSource(nodes))

    result = await tool.execute({"name": "row", "nth": 1}, _ctx())

    assert result.success is True
    # Second match -> center of (0, 30, 100, 20) = (50, 40).
    assert recorder == [(50, 40, "left", False)]


@pytest.mark.asyncio
async def test_no_match_lists_available_names(
    recorder: list[tuple[int, int, str, bool]],
) -> None:
    nodes = (
        UIANode(role="Button", name="Save", bounds=(0, 0, 50, 20), enabled=True),
        UIANode(role="Button", name="Cancel", bounds=(0, 30, 50, 20), enabled=True),
        # Disabled and zero-area nodes must not appear in the candidate set.
        UIANode(role="Button", name="Hidden", bounds=(0, 0, 0, 0), enabled=True),
        UIANode(role="Button", name="Disabled", bounds=(0, 0, 50, 20), enabled=False),
    )
    tool = ClickElementTool(vision_source=_FakeVisionSource(nodes))

    result = await tool.execute({"name": "DoesNotExist"}, _ctx())

    assert result.success is False
    assert recorder == []
    assert result.error is not None
    assert "Save" in result.error
    assert "Cancel" in result.error


@pytest.mark.asyncio
async def test_posix_unavailable_backend_reports_actionable_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-Windows without an input backend: the capability-probe message
    (Wayland/headless/extras missing) must reach the model — not a raw
    pyautogui ImportError (§3 honest degradation)."""
    from dodaios.cu.actuate.base import ActuationUnavailable

    monkeypatch.setattr("dodaios.plugins.tool.click_element.os.name", "posix")

    def _unavailable() -> None:
        raise ActuationUnavailable(
            "Cannot control mouse/keyboard: no input backend is installed. "
            "Install the desktop extras (pip install "
            "'dodaios[desktop]') to get pynput/pyautogui."
        )

    monkeypatch.setattr("dodaios.cu.actuate.base.get_actuator", _unavailable)

    nodes = (
        UIANode(role="Button", name="Save", bounds=(10, 20, 100, 40), enabled=True),
    )
    tool = ClickElementTool(vision_source=_FakeVisionSource(nodes))

    result = await tool.execute({"name": "save"}, _ctx())

    assert result.success is False
    assert "desktop extras" in (result.error or "")


@pytest.mark.asyncio
async def test_refuses_engine_capture_from_a_different_foreground_window(
    monkeypatch: pytest.MonkeyPatch,
    recorder: list[tuple[int, int, str, bool]],
) -> None:
    current = ("handle", 22, (0, 0, 800, 600))
    captured = ("handle", 11, (0, 0, 800, 600))
    monkeypatch.setattr(
        "dodaios.plugins.tool.click_element._foreground_window_signature",
        lambda: current,
    )
    tool = ClickElementTool(vision_source=_FakeVisionSource((
        UIANode(role="Button", name="Save", bounds=(10, 20, 100, 40)),
    )))

    result = await tool.execute(
        {"name": "save", "_expected_window_signature": captured},
        _ctx(),
    )

    assert result.success is False
    assert "foreground window changed" in (result.error or "")
    assert recorder == []


@pytest.mark.asyncio
async def test_refuses_switch_during_async_ui_tree_observation(
    monkeypatch: pytest.MonkeyPatch,
    recorder: list[tuple[int, int, str, bool]],
) -> None:
    signatures = iter((
        ("handle", 11, (0, 0, 800, 600)),
        ("handle", 22, (0, 0, 800, 600)),
    ))
    monkeypatch.setattr(
        "dodaios.plugins.tool.click_element._foreground_window_signature",
        lambda: next(signatures),
    )
    tool = ClickElementTool(vision_source=_FakeVisionSource((
        UIANode(role="Button", name="Save", bounds=(10, 20, 100, 40)),
    )))

    result = await tool.execute({"name": "save"}, _ctx())

    assert result.success is False
    assert "while its UI tree was being observed" in (result.error or "")
    assert recorder == []


@pytest.mark.asyncio
async def test_deep_lookup_rescues_missed_web_link(
    monkeypatch: pytest.MonkeyPatch,
    recorder: list[tuple[int, int, str, bool]],
) -> None:
    """Shallow miss + deep Hyperlink hit => click proceeds with stability=deep."""
    import dodaios.plugins.tool.click_element as ce

    nodes = (
        UIANode(role="Button", name="Close", bounds=(0, 0, 20, 20), enabled=True),
    )
    tool = ClickElementTool(vision_source=_FakeVisionSource(nodes))

    async def _deep(name: str, role: str, automation_id: str):
        assert name == "Learn more"
        return [
            UIANode(
                role="Hyperlink",
                name="Learn more",
                bounds=(950, 700, 120, 24),
                enabled=True,
            )
        ]

    monkeypatch.setattr(ce, "_deep_web_lookup", _deep)
    result = await tool.execute({"name": "Learn more"}, _ctx())

    assert result.success is True
    assert "stability=deep" in (result.output or "")
    assert recorder == [(1010, 712, "left", False)]


@pytest.mark.asyncio
async def test_deep_lookup_miss_keeps_honest_error(
    monkeypatch: pytest.MonkeyPatch,
    recorder: list[tuple[int, int, str, bool]],
) -> None:
    """Shallow miss + deep miss => the original no-match error, no click."""
    import dodaios.plugins.tool.click_element as ce

    nodes = (
        UIANode(role="Button", name="Close", bounds=(0, 0, 20, 20), enabled=True),
    )
    tool = ClickElementTool(vision_source=_FakeVisionSource(nodes))

    async def _empty(name: str, role: str, automation_id: str):
        return []

    monkeypatch.setattr(ce, "_deep_web_lookup", _empty)
    result = await tool.execute({"name": "Ghost"}, _ctx())

    assert result.success is False
    assert "No matching element" in (result.error or "")
    assert recorder == []


@pytest.mark.asyncio
async def test_deep_lookup_never_runs_on_shallow_hit(
    monkeypatch: pytest.MonkeyPatch,
    recorder: list[tuple[int, int, str, bool]],
) -> None:
    """Shallow hit => deep lookup is never consulted and stability=shallow."""
    import dodaios.plugins.tool.click_element as ce

    async def _boom(name: str, role: str, automation_id: str):
        raise AssertionError("deep lookup must not run on a shallow hit")

    monkeypatch.setattr(ce, "_deep_web_lookup", _boom)
    nodes = (
        UIANode(role="Button", name="Save", bounds=(10, 20, 100, 40), enabled=True),
    )
    tool = ClickElementTool(vision_source=_FakeVisionSource(nodes))

    result = await tool.execute({"name": "save"}, _ctx())

    assert result.success is True
    assert "stability=shallow" in (result.output or "")
    assert recorder == [(60, 40, "left", False)]


@pytest.mark.asyncio
async def test_tree_sources_honor_depth_ladder_override() -> None:
    """All three OS tree sources honor an explicit depth_ladder via injected traversers."""
    from dodaios.vision.atspi_tree import AtspiTreeSource
    from dodaios.vision.ax_tree import AXTreeSource
    from dodaios.vision.pruning import RawNode
    from dodaios.vision.uia_tree import UIATreeSource

    seen: dict[str, list[int]] = {"uia": [], "ax": [], "atspi": []}

    def _make_traverser(key: str):
        def _traverse(depth: int, _title: str | None):
            seen[key].append(depth)
            return (
                "Win",
                1,
                [
                    RawNode(
                        role="Button",
                        name="Deep",
                        automation_id="",
                        bounds=(10, 10, 40, 20),
                        enabled=True,
                        is_offscreen=False,
                        depth=min(depth, 8),
                        parent_index=-1,
                    )
                ],
            )

        return _traverse

    bounds = (0, 0, 800, 600)
    uia = UIATreeSource(monitor_bounds=bounds, traverser=_make_traverser("uia"), depth_ladder=(12,))
    ax = AXTreeSource(
        monitor_bounds=bounds,
        traverser=_make_traverser("ax"),
        permission_check=lambda: True,
        depth_ladder=(12,),
    )
    atspi = AtspiTreeSource(
        monitor_bounds=bounds,
        traverser=_make_traverser("atspi"),
        bus_check=lambda: True,
        depth_ladder=(12,),
    )
    for src in (uia, ax, atspi):
        obs = await src.observe()
        assert obs.pruning_stats["depth_used"] == 12
        await src.close()
    assert seen == {"uia": [12], "ax": [12], "atspi": [12]}
