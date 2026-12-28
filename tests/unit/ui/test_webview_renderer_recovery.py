"""The window reloads by itself when WebView2 reports that its page process ended."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.ui import webview_renderer_recovery as recovery


class _Event:
    def __init__(self) -> None:
        self.handlers: list[Any] = []

    def __iadd__(self, handler: Any) -> _Event:
        self.handlers.append(handler)
        return self


class _Core:
    def __init__(self) -> None:
        self.ProcessFailed = _Event()
        self.reloads = 0

    def Reload(self) -> None:  # noqa: N802 - .NET shape
        self.reloads += 1

    def fail(self, kind: str) -> None:
        for handler in self.ProcessFailed.handlers:
            handler(self, SimpleNamespace(ProcessFailedKind=kind))


def test_an_ended_page_process_reloads_the_window() -> None:
    core = _Core()
    assert recovery.enable_on_core(core) is True
    core.fail("RenderProcessExited")
    assert core.reloads == 1


@pytest.mark.parametrize(
    "kind", ["FrameRenderProcessExited", "GpuProcessExited", "RenderProcessUnresponsive"]
)
def test_other_process_failures_leave_the_page_alone(kind: str) -> None:
    core = _Core()
    recovery.enable_on_core(core)
    core.fail(kind)
    assert core.reloads == 0


def test_a_page_that_keeps_dying_is_not_reloaded_forever(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(recovery.time, "monotonic", lambda: now[0])
    core = _Core()
    recovery.enable_on_core(core)
    for _ in range(10):
        core.fail("RenderProcessExited")
    assert core.reloads == recovery.MAX_RELOADS
    now[0] += recovery.RELOAD_WINDOW_S
    core.fail("RenderProcessExited")
    assert core.reloads == recovery.MAX_RELOADS + 1


def test_a_failing_reload_never_reaches_the_ui_thread() -> None:
    core = _Core()
    recovery.enable_on_core(core)

    def _boom() -> None:
        raise RuntimeError("web view is gone")

    core.Reload = _boom  # type: ignore[method-assign]
    core.fail("RenderProcessExited")


def test_a_runtime_without_the_event_keeps_the_old_behaviour() -> None:
    assert recovery.enable_on_core(SimpleNamespace()) is False
