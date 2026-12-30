"""A window on the privacy list is refused, however it appears over the look."""

from __future__ import annotations

import unicodedata

import pytest

from dodaios.platform import window_state
from dodaios.screen_context import ports
from dodaios.screen_context import service as service_module
from dodaios.screen_context.models import IntentVerdict, VisualIntent, WindowFacts
from dodaios.screen_context.ports import WindowSnapshot
from dodaios.screen_context.redaction import blocked_by_denylist
from dodaios.screen_context.service import ScreenContextSettings
from tests.unit.screen_context.test_service import make_service

NOTES = WindowFacts(app_name="editor", title="notes", pid=42, frame_rect=(0, 0, 600, 800))
VAULT = WindowFacts(app_name="1Password", title="Vault", pid=9, frame_rect=(300, 100, 500, 400))


class Desktop:
    def __init__(self, visible, handle=7):
        self.visible, self.handle, self.grabs = visible, handle, []

    def monitors(self):
        return [{"left": 0, "top": 0, "width": 1200, "height": 800}] * 2

    def position(self):
        return (100, 100)

    def foreground_snapshot(self):
        return WindowSnapshot(NOTES, self.handle)

    def visible_windows(self):
        return self.visible(self)

    async def read(self, *, window_title_filter=None):
        return None

    def grab(self, bbox, *, window_handle=None):
        self.grabs.append(window_handle)
        size = bbox[2] * bbox[3] * 3
        return (bbox[2], bbox[3]), (bytes(range(256)) * (size // 256 + 1))[:size]


def service_on(desktop, monkeypatch):
    monkeypatch.setattr(service_module.screen_access, "verify_frame_is_real", lambda *a, **k: None)
    return make_service(
        settings=ScreenContextSettings(denylist=("1Password",)), cursor=desktop, bar=desktop,
        displays=desktop, window_probe=desktop, capturer=desktop, ui_text_reader=desktop,
    )


@pytest.mark.parametrize("master", [False, True])
@pytest.mark.parametrize("intent", [VisualIntent.SCREEN, VisualIntent.WINDOW])
async def test_a_popup_that_opens_at_the_shutter_discards_the_picture(monkeypatch, intent, master):
    """It takes no focus, so only a second look at the visible windows finds it."""
    desktop = Desktop(lambda self: (NOTES, VAULT) if self.grabs else (NOTES,))
    outcome = await service_on(desktop, monkeypatch).capture(
        verdict=IntentVerdict(intent=intent), master=master
    )
    assert outcome.status == "refused" and outcome.reason_kind == "policy"
    assert outcome.context is None and desktop.grabs


async def test_a_window_without_a_native_handle_is_checked_too(monkeypatch):
    desktop = Desktop(lambda self: (NOTES, VAULT), handle=None)
    outcome = await service_on(desktop, monkeypatch).capture(
        verdict=IntentVerdict(intent=VisualIntent.WINDOW)
    )
    assert outcome.status == "refused" and desktop.grabs == []


async def test_a_window_that_closed_right_after_the_freeze_is_in_its_list(monkeypatch):
    desktop = Desktop(lambda self: (NOTES,) if self.grabs else (NOTES, VAULT))
    service = service_on(desktop, monkeypatch)
    frozen = await service.freeze_screens()
    assert VAULT in frozen.visible
    outcome = await service.capture(region=(350, 150, 50, 50), frozen=frozen)
    assert outcome.status == "refused"


@pytest.mark.parametrize(
    ("rule", "title"),
    [
        ("Microsoft Edge", "Bank - Personal - Microsoft\u200b Edge"),
        ("Private Bank", "Private\u00a0 Bank"),
        ("Schl\u00fcsselbund", unicodedata.normalize("NFD", "Schl\u00fcsselbund")),  # i18n-allow
    ],
)
def test_no_spelling_hides_a_title_from_its_rule(rule, title):
    assert blocked_by_denylist(WindowFacts(app_name="app", title=title), (rule,)) == rule


def test_a_floating_macos_panel_is_a_visible_window(monkeypatch):
    def entry(layer, pid, name, alpha=1.0, height=800):
        return {"kCGWindowLayer": layer, "kCGWindowOwnerPID": pid, "kCGWindowNumber": pid,
                "kCGWindowName": name, "kCGWindowAlpha": alpha,
                "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 600, "Height": height}}

    entries = [entry(0, 42, "notes"), entry(3, 9, "Quick Access"), entry(25, 7, "ghost", 0.0),
               entry(25, 8, "Item-0", height=24), entry(25, 9, "menu bar popup")]
    monkeypatch.setattr(window_state, "detect_platform", lambda: "darwin")
    monkeypatch.setattr(
        window_state, "_quartz_window_list", lambda *, on_screen_only=True: list(entries)
    )
    monkeypatch.setattr(ports, "_is_wayland", lambda: False)
    monkeypatch.setattr(ports, "_app_name_for_pid", {
        42: "editor", 9: "1Password", 7: "x", 8: "1Password",
    }.get)
    shown = ports.PlatformWindowProbe().visible_windows()
    # The icon in the menu bar is not the app's window; what opens from it is.
    assert [(window.app_name, window.title) for window in shown] == [
        ("editor", "notes"), ("1Password", "Quick Access"), ("1Password", "menu bar popup"),
    ]
