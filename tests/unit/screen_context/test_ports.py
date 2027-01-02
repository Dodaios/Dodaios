"""Cross-platform capability guards for Screen Context ports."""
from __future__ import annotations

import ast
from contextlib import nullcontext
from pathlib import Path

import pytest

from dodaios.platform.window_state import WindowInfo
from dodaios.screen_context import ports


def test_wayland_display_enumeration_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ports, "_is_wayland", lambda: True)

    assert ports.MssDisplayEnumerator().monitors() == []


def test_wayland_capture_refuses_before_mss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ports, "_is_wayland", lambda: True)

    with pytest.raises(ports.CaptureUnavailable, match="Wayland"):
        ports.NativeSurfaceCapturer().grab((0, 0, 100, 100))


def test_wayland_permission_probe_is_actionable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ports, "_is_wayland", lambda: True)

    issue = ports.capture_permission_error()

    assert issue is not None
    assert issue.code == "wayland_portal"
    # The engine has no portal capture path: the honest remedy is an X11 login.
    assert "X11" in issue.message and "portal" not in issue.message.lower()


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_window_capture_never_falls_back_to_desktop_rect(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    """The window-alone path guards a denylisted overlap: a rect grab would show it.

    Linux has no window-only capture, so before this it photographed the
    denylisted window through the desktop-rectangle fallback.
    """
    monkeypatch.setattr("dodaios.platform.window_capture.detect_platform", lambda: platform)
    monkeypatch.setattr(ports, "_input_space", nullcontext)
    monkeypatch.setattr(
        "dodaios.cu.indicator.capture_guard.indicator_suppressed",
        nullcontext,
    )
    monkeypatch.setattr("dodaios.platform.window_capture.grab_window", lambda *_a, **_k: None)

    with pytest.raises(ports.CaptureUnavailable, match="refused"):
        ports.NativeSurfaceCapturer().grab(
            (0, 0, 100, 100),
            window_handle=0x1_0000_1234,
        )


def test_visible_windows_retains_untitled_password_manager_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ports, "_is_wayland", lambda: False)
    monkeypatch.setattr(
        "dodaios.platform.window_state.list_windows",
        lambda: [WindowInfo(title="", handle=7, pid=303)],
    )
    # macOS lists panels apart from the windows; the Dock of the test machine is one.
    monkeypatch.setattr(ports, "_floating_macos_windows", lambda _ws: [])
    monkeypatch.setattr(
        "dodaios.platform.window_state.window_frame_rect",
        lambda _window: (0, 0, 500, 500),
    )
    monkeypatch.setattr(
        "dodaios.platform.window_state.window_rect",
        lambda _window: None,
    )
    monkeypatch.setattr(ports, "_app_name_for_pid", lambda _pid: "1Password.exe")

    visible = ports.PlatformWindowProbe().visible_windows()

    assert visible is not None
    assert len(visible) == 1
    assert visible[0].app_name == "1Password.exe"
    assert visible[0].title == ""


def test_foreground_snapshot_reads_the_app_window_not_an_overlay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BUG-228: a click on the mascot must not make it the appshot's window."""
    monkeypatch.setattr(ports, "_input_space", nullcontext)
    monkeypatch.setattr(
        "dodaios.platform.window_state.foreground_window",
        lambda: WindowInfo(title="JarvisOrb", handle=1, pid=11),
    )
    monkeypatch.setattr(
        "dodaios.platform.window_state.foreground_app_window",
        lambda: WindowInfo(title="Editor", handle=2, pid=22),
    )
    monkeypatch.setattr(
        "dodaios.platform.window_state.window_frame_rect",
        lambda _window: (0, 0, 1200, 800),
    )
    monkeypatch.setattr(ports, "_app_name_for_pid", lambda _pid: "Code.exe")

    snapshot = ports.PlatformWindowProbe().foreground_snapshot()

    assert snapshot is not None
    assert snapshot.handle == 2
    assert snapshot.facts.title == "Editor"
    assert snapshot.facts.frame_rect == (0, 0, 1200, 800)


def test_bar_locator_reads_the_saved_position_from_below_ui(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg = tmp_path / "jarvis.toml"
    cfg.write_text("[jarvisbar]\nplacement = 'pill'\npos_x = 640\npos_y = 874\n", encoding="utf-8")
    monkeypatch.setattr("dodaios.core.config_writer.DEFAULT_CONFIG_FILE", cfg)

    assert ports.PersistedBarLocator().position() == (640, 874)


def test_ports_reach_the_bar_position_without_importing_ui() -> None:
    source = Path(ports.__file__).read_bytes()
    imported: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported += [f"{node.module}.{alias.name}" for alias in node.names]

    assert "dodaios.desktop_shell.bar_placement" in imported
    assert [name for name in imported if name.startswith("dodaios.ui")] == []
