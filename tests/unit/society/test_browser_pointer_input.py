"""Unit tests for drag text selection pointer inputs, copy, HiDPI DPR, and CDP target pinning."""

from __future__ import annotations

import sys

import pytest

from dodaios.ui.web.society_browser_routes import ControlQueue, validate_control


def _import_worker():
    previous = sys.stdout
    try:
        from dodaios.society.browser.live_runner import Worker, panel_dpr

        return Worker, panel_dpr
    finally:
        sys.stdout = previous


def test_validate_control_accepts_pointer_drag_copy_and_viewport_dpr() -> None:
    down = {"x": 12.5, "y": 40, "button": "left"}
    assert validate_control({"op": "pointer_down", "args": down}) == ("pointer_down", down)
    move = {"x": 80, "y": 40, "button": "left"}
    assert validate_control({"op": "pointer_move", "args": move}) == ("pointer_move", move)
    assert validate_control({"op": "pointer_up", "args": move}) == ("pointer_up", move)
    assert validate_control({"op": "copy", "args": {}}) == ("copy", {})
    assert validate_control(
        {"op": "viewport", "args": {"width": 1200, "height": 800, "dpr": 2.0}}
    ) == ("viewport", {"width": 1200, "height": 800, "dpr": 2.0})


@pytest.mark.parametrize(
    "payload",
    [
        {"op": "pointer_down", "args": {"x": 10}},
        {"op": "pointer_move", "args": {}},
        {"op": "pointer_up", "args": {"y": 10}},
        {"op": "viewport", "args": {"width": 1200, "height": 800, "dpr": 0.5}},
        {"op": "viewport", "args": {"width": 1200, "height": 800, "dpr": 5.0}},
        {"op": "viewport", "args": {"width": 1200, "height": 800, "dpr": True}},
        {"op": "click", "args": {"x": 10, "y": 20, "dpr": 2.0}},
    ],
)
def test_validate_control_rejects_invalid_pointer_and_dpr_payloads(payload: dict) -> None:
    with pytest.raises(ValueError):
        validate_control(payload)


@pytest.mark.asyncio
async def test_control_queue_coalesces_pointer_move_without_dropping_down_or_up() -> None:
    q = ControlQueue()
    q.put("pointer_down", {"x": 10, "y": 20, "button": "left"}, "g1")
    q.put("pointer_move", {"x": 20, "y": 20, "button": "left"}, "g1")
    q.put("pointer_move", {"x": 45, "y": 22, "button": "left"}, "g1")
    q.put("pointer_move", {"x": 90, "y": 25, "button": "left"}, "g1")
    q.put("pointer_up", {"x": 90, "y": 25, "button": "left"}, "g1")

    items = [await q.get(), await q.get(), await q.get()]
    assert items == [
        ("pointer_down", {"x": 10, "y": 20, "button": "left"}, "g1"),
        ("pointer_move", {"x": 90, "y": 25, "button": "left"}, "g1"),
        ("pointer_up", {"x": 90, "y": 25, "button": "left"}, "g1"),
    ]


@pytest.mark.asyncio
async def test_worker_dispatches_pointer_drag_and_selection_copy() -> None:
    Worker, panel_dpr = _import_worker()
    assert panel_dpr({}) == 1.0
    assert panel_dpr({"dpr": 2.5}) == 2.5
    assert panel_dpr({"dpr": 9.0}) == 4.0

    calls: list[tuple] = []

    class FakeMouse:
        async def move(self, x: float, y: float) -> None:
            calls.append(("move", x, y))

        async def down(self, *, button: str = "left", click_count: int = 1) -> None:
            calls.append(("down", button, click_count))

        async def up(self, *, button: str = "left", click_count: int = 1) -> None:
            calls.append(("up", button, click_count))

    class FakePage:
        mouse = FakeMouse()

        async def evaluate(self, _expr: str) -> str:
            return "selected browser text"

    worker = Worker()
    page = FakePage()
    start = {"x": 10, "y": 20, "button": "left"}
    end = {"x": 90, "y": 20, "button": "left"}
    await worker._dispatch_pointer_or_copy(page, "pointer_down", start)
    await worker._dispatch_pointer_or_copy(page, "pointer_move", end)
    await worker._dispatch_pointer_or_copy(page, "pointer_up", end)
    copied = await worker._dispatch_pointer_or_copy(page, "copy", {})

    assert calls == [
        ("move", 10.0, 20.0),
        ("down", "left", 1),
        ("move", 90.0, 20.0),
        ("move", 90.0, 20.0),
        ("up", "left", 1),
    ]
    assert copied == {"copied": "selected browser text"}


def test_worker_filter_pinned_tabs_isolates_host_ui_page() -> None:
    Worker, _ = _import_worker()
    worker = Worker()
    host_page = object()
    browser_page = object()
    tabs = {"HOST-TARGET": host_page, "SURFACE-TARGET": browser_page}

    # Unpinned keeps all tabs
    assert worker._filter_pinned_tabs(tabs) == tabs

    # Pinned keeps ONLY the requested WebContentsView surface target
    worker.pinned_target_id = "SURFACE-TARGET"
    assert worker._filter_pinned_tabs(tabs) == {"SURFACE-TARGET": browser_page}


@pytest.mark.asyncio
async def test_worker_apply_page_dpr_uses_stream_cdp_and_restarts_screencast() -> None:
    Worker, _ = _import_worker()
    worker = Worker()
    page = object()
    cdp_calls: list[tuple[str, dict | None]] = []

    class FakeCdp:
        async def send(self, method: str, params: dict | None = None) -> None:
            cdp_calls.append((method, params))

    worker.cdp = FakeCdp()
    worker.target = "T1"
    worker.tabs = {"T1": page}
    worker.viewers = True
    worker.panel_view = (1000, 700)
    worker.panel_dpr = 2.0

    await worker._apply_page_dpr(page, 1000, 700)
    assert [method for method, _ in cdp_calls] == [
        "Emulation.setDeviceMetricsOverride",
        "Page.stopScreencast",
        "Page.startScreencast",
    ]
    assert cdp_calls[0][1] == {
        "width": 1000,
        "height": 700,
        "deviceScaleFactor": 2.0,
        "mobile": False,
    }
    assert cdp_calls[2][1]["maxWidth"] == 3840

    # Same size + same DPR is a no-op
    cdp_calls.clear()
    await worker._apply_page_dpr(page, 1000, 700)
    assert cdp_calls == []

    # Viewport resize with same DPR re-applies metrics and restarts screencast
    await worker._apply_page_dpr(page, 1200, 800)
    assert [method for method, _ in cdp_calls] == [
        "Emulation.setDeviceMetricsOverride",
        "Page.stopScreencast",
        "Page.startScreencast",
    ]

