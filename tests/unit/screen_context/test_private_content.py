"""What a look must keep back: the whole path from the OS walk to the picture and the text."""

from __future__ import annotations

import asyncio
import gc
import io
from dataclasses import is_dataclass, replace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from dodaios.appshot.store import Appshot, AppshotStore
from dodaios.core.image_references import ImageReferences
from dodaios.core.protocols import UIANode
from dodaios.screen_context import service as service_module
from dodaios.screen_context import turn
from dodaios.screen_context.models import IntentVerdict, VisualIntent, WindowFacts
from dodaios.screen_context.ports import AccessibilityTextReader, WindowSnapshot
from dodaios.ui.web import appshot_routes, screen_context_routes
from dodaios.vision.pruning import RawNode
from dodaios.vision.uia_tree import UIATreeSource
from tests.unit.screen_context.test_service import make_service

RECT, BOX = (0, 0, 1200, 800), (100, 100, 300, 40)
CARD = "4111 1111 1111 1111"
ADDRESS = "https://social.example/bob/status/1766780000123456789"
WINDOW = IntentVerdict(intent=VisualIntent.WINDOW)


class Desktop:
    """One window; every port of the service that looks at the screen."""

    def __init__(self, title="Sign in", nodes=(), focus=None):
        self.front = WindowFacts(app_name="browser", title=title, pid=42, frame_rect=RECT)
        self.nodes, self.window_title, self.active_pid = nodes, title, 42
        self.focus = focus

    def monitors(self):
        return [{"left": 0, "top": 0, "width": 1200, "height": 800}] * 2

    def position(self):
        return (100, 100)

    def foreground_snapshot(self):
        return WindowSnapshot(self.focus or self.front, 7)

    def visible_windows(self):
        return (self.front,)

    def grab(self, bbox, *, window_handle=None):
        return (bbox[2], bbox[3]), b"\xc8" * (bbox[2] * bbox[3] * 3)

    async def read(self, *, window_title_filter=None):
        return self


async def look(monkeypatch, desktop, reader=None):
    monkeypatch.setattr(service_module, "accessibility_permission_error", lambda: None)
    monkeypatch.setattr(service_module.screen_access, "verify_frame_is_real", lambda *a, **k: None)
    service = make_service(
        cursor=desktop, bar=desktop, displays=desktop, window_probe=desktop, capturer=desktop,
        ui_text_reader=reader or desktop,
    )
    service.set_shutter_hook(lambda *_: None)  # No border, so no unrelated limitation.
    context = (await service.capture(verdict=WINDOW)).context
    pixel = Image.open(io.BytesIO(context.image)).convert("L").getpixel((250, 120))
    return context, pixel < 20


def raw(role="Edit", name="", value="", depth=1, box=BOX, is_password=False):
    return RawNode(role=role, name=name, value=value, bounds=box, depth=depth,
                   parent_index=0, is_password=is_password)


CROWD = tuple(raw("Text", f"row {i}", box=(600, i % 30 * 20, 50, 15)) for i in range(150))
SHELL = tuple(raw("Pane", depth=depth, box=RECT) for depth in range(1, 7))


@pytest.mark.parametrize(
    ("nodes", "black", "told"),
    [
        ((raw(name="Password", is_password=True),), True, False),
        # What the model's short view of the window leaves out is still blacked out.
        ((raw(is_password=True),), True, False),
        ((raw(name="Password", is_password=True), *CROWD), True, False),
        ((raw("Document", "Text editor", CARD),), True, False),
        ((raw("DataItem", CARD),), True, False),
        # The page's address is not drawn where the page is; the address field is its own.
        ((raw("Document", "Post", ADDRESS, box=RECT),), False, False),
        ((raw("Edit", "Address", ADDRESS),), True, False),
        # What is scrolled out of sight blackens nothing that is in view.
        ((replace(raw("Text", CARD), is_offscreen=True),), False, False),
        # What the walk never reached or cannot place is named instead.
        ((*SHELL, raw(name="Password", is_password=True, depth=7)), False, True),
        ((raw(name="Password", is_password=True, box=(0, 0, 0, 0)),), False, True),
    ],
    ids=["control", "unnamed", "crowded", "document", "cell", "page address", "address field",
         "off-screen", "deep", "unplaced"],
)
async def test_a_private_field_is_black_or_the_look_says_it_could_not_check(
    monkeypatch, nodes, black, told
):
    reader = AccessibilityTextReader()
    root = raw("Window", "Sign in", depth=0, box=RECT)
    reader._source = UIATreeSource(
        monitor_bounds=RECT,
        traverser=lambda depth, _f=None: (
            "Sign in", 42, [node for node in (root, *nodes) if node.depth <= depth]
        ),
    )
    context, is_black = await look(monkeypatch, Desktop(), reader)
    codes = {str(degradation.code) for degradation in context.degradations}
    assert is_black is black
    assert ("redaction_incomplete" in codes) is told


class Unreadable:
    """An accessibility tree that is missing, or takes longer than a turn waits."""

    def __init__(self, seconds):
        self.seconds = seconds

    async def read(self, *, window_title_filter=None):
        await asyncio.sleep(self.seconds)


@pytest.mark.parametrize("seconds", [0, 5], ids=["missing", "slow"])
async def test_a_look_without_a_readable_window_says_nothing_was_blacked_out(monkeypatch, seconds):
    monkeypatch.setattr(service_module, "_UI_TEXT_TIMEOUT_S", 0.05)
    context, is_black = await look(monkeypatch, Desktop(), Unreadable(seconds))
    codes = [str(degradation.code) for degradation in context.degradations]
    assert not is_black and codes.count("redaction_incomplete") == 1


def node(name="", value="", bounds=BOX, is_password=False):
    return UIANode(role="Edit" if value else "Text", name=name, automation_id="", bounds=bounds,
                   enabled=True, parent_index=-1, value=value, is_password=is_password)


@pytest.mark.parametrize(
    "card",
    [CARD, "4111\u00a01111\u00a01111\u00a01111", "4111  1111  1111  1111", "4111 1111\n1111 1111"],
    ids=["control", "no-break", "two-spaces", "two-lines"],
)
async def test_what_is_replaced_in_the_text_is_black_in_the_picture(monkeypatch, card):
    context, is_black = await look(monkeypatch, Desktop(nodes=(node(card),)))
    assert "[redacted:card]" in context.ui_text and is_black


async def test_a_value_behind_a_repeated_label_never_reaches_the_text(monkeypatch):
    nodes = (
        node("Password:", bounds=(10, 10, 80, 20)), node("Hint", bounds=(10, 40, 80, 20)),
        node("Password:", "hunter2-canary"),
    )
    context, is_black = await look(monkeypatch, Desktop(nodes=nodes))
    assert is_black and "hunter2-canary" not in context.ui_text


async def test_a_focus_change_after_the_shutter_keeps_the_black_boxes(monkeypatch):
    desktop = Desktop(nodes=(node("Password", is_password=True),))

    async def read(*, window_title_filter=None):
        desktop.focus = WindowFacts(app_name="mail", title="Inbox", pid=9, frame_rect=RECT)
        return desktop

    desktop.read = read
    context, is_black = await look(monkeypatch, desktop)
    assert is_black and context.ui_text == ""


async def test_a_key_in_the_window_title_is_not_sent_with_the_picture(monkeypatch):
    key = "sk-" + "canary0" * 4
    context, _ = await look(monkeypatch, Desktop(title=f"notes {key}"))
    assert key not in turn.model_note(context) and "[redacted:api_key]" in turn.model_note(context)


# ------------------------------------------------------------------ what stays in memory


@pytest.fixture
def stores(monkeypatch):
    shots, references = AppshotStore(), ImageReferences(schedule_expiry=False)
    monkeypatch.setattr("dodaios.appshot.store._STORE", shots)
    monkeypatch.setattr("dodaios.core.image_references.get_store", lambda: references)
    return shots, references


async def test_a_settings_change_drops_every_picture_taken_under_the_old_rules(stores):
    shots, references = stores
    shot = Appshot(
        id="a", image=b"old rules", mime="image/jpeg", width=1, height=1, label="active window",
        app_name="editor", note="CANARY", ui_text="CANARY", trigger="hotkey", taken_at=0.0,
    )
    shots.remember(shot, keep_s=120)
    shots.park(shot, ttl_s=120)
    references.add("chat", b"old rules", "image/jpeg", source="appshot")
    references.add("chat", b"an upload", "image/jpeg", source="attachment")

    turn.reset_service()  # what every screen-context settings change calls

    assert shots.latest() is None
    assert [row["source"] for row in references.available("chat")] == ["attachment"]
    result = await turn.screen_context_for_turn("how are you today?", locale="en")
    assert result.status == "none" and result.image is None


def test_discard_all_leaves_no_route_that_returns_the_picture(monkeypatch, stores):
    service = make_service()
    monkeypatch.setattr(turn, "_service", service)
    taken = asyncio.run(turn.screen_context_for_turn("look at this", locale="en"))
    assert taken.has_image and stores[0].latest() is not None
    app = FastAPI()
    app.include_router(screen_context_routes.router)
    app.include_router(appshot_routes.router)
    with TestClient(app) as client:
        assert client.delete("/api/screen-context").status_code == 200
        assert client.get("/api/appshot/latest/image").status_code == 404


async def test_a_consumed_look_is_held_nowhere_else():
    service = make_service()
    outcome = await service.capture_for_turn("look at this", locale="en")
    image = service.consume(outcome.handle_id).image
    del outcome
    assert [held for held in gc.get_referrers(image) if is_dataclass(held)] == []
