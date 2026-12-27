"""REST contract of the pets (``dodaios/ui/web/pets_routes.py``, docs/pets.md).

Everything runs against the real pet engine and the real TOML writers, pointed
at a tmp directory: one hand-built "built-in" pet under a tmp built-in root,
user pets under a tmp data directory, and ``JARVIS_CONFIG`` at a tmp
``jarvis.toml``. The bus is a hand-written recorder. Pets live in the app
only, so nothing here reaches a desktop overlay.
"""
from __future__ import annotations

import io
import json
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from dodaios.core import config as config_module
from dodaios.core.config import UIConfig
from dodaios.core.events import PetChanged
from dodaios.core.pet_defaults import DEFAULT_PET_ID
from dodaios.ui.pets import loader
from dodaios.ui.pets import store as store_module
from dodaios.ui.pets.manifest import MAX_SHEET_BYTES
from dodaios.ui.pets.states import PET_STATES
from dodaios.ui.web.pets_routes import MAX_REQUEST_BYTES, router

FRAME = 32


def _sheet_png(rows: int = len(PET_STATES), cols: int = 2) -> bytes:
    """A sheet whose every cell holds an opaque square (so rows are non-empty)."""
    image = Image.new("RGBA", (cols * FRAME, rows * FRAME), (0, 0, 0, 0))
    for row in range(rows):
        for col in range(cols):
            left, top = col * FRAME + 8, row * FRAME + 8
            for x in range(left, left + 16):
                for y in range(top, top + 16):
                    image.putpixel((x, y), (40 + row * 20, 120, 200, 255))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def _write_builtin(root: Path, pet_id: str) -> None:
    folder = root / pet_id
    folder.mkdir(parents=True)
    (folder / "sheet.png").write_bytes(_sheet_png(rows=1, cols=2))
    (folder / "pet.json").write_text(
        json.dumps(
            {
                "format": "jarvis-pet/1",
                "id": pet_id,
                "name": pet_id.title(),
                "description": "A test pet.",
                "frame_size": FRAME,
                "sheet": "sheet.png",
                "animations": {"idle": {"row": 0, "frames": 2, "fps": 4, "loop": True}},
            }
        ),
        encoding="utf-8",
    )


class RecordingBus:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def publish(self, event: Any) -> None:
        self.events.append(event)


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    builtin = tmp_path / "builtin"
    _write_builtin(builtin, DEFAULT_PET_ID)
    _write_builtin(builtin, "miso")
    monkeypatch.setattr(loader, "builtin_root", lambda: builtin)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config_module, "DATA_DIR", data)
    toml = tmp_path / "jarvis.toml"
    toml.write_text("[ui]\norb_style = \"jarvis_bar\"\n", encoding="utf-8")
    monkeypatch.setenv("JARVIS_CONFIG", str(toml))
    monkeypatch.delenv("JARVIS_INSTANCE", raising=False)

    app = FastAPI()
    app.include_router(router)
    app.state.config = SimpleNamespace(ui=UIConfig())
    app.state.bus = RecordingBus()
    return SimpleNamespace(
        client=TestClient(app), app=app, toml=toml, data=data, builtin=builtin
    )


def _toml_ui(env: SimpleNamespace) -> dict:
    return tomllib.loads(env.toml.read_text(encoding="utf-8")).get("ui", {})


def _upload(env: SimpleNamespace, **fields: str) -> Any:
    data = {"name": "Pixel", "description": "My own pet."}
    data.update(fields)
    return env.client.post(
        "/api/pets",
        files={"sheet": ("sheet.png", _sheet_png(), "image/png")},
        data=data,
    )


# ---------------------------------------------------------------------------
# GET
# ---------------------------------------------------------------------------


def test_list_returns_the_active_pet_and_every_pet(env) -> None:
    body = env.client.get("/api/pets").json()
    assert set(body) == {"active", "pets", "expressiveness", "app_icon"}  # no desktop settings
    assert body["active"] == DEFAULT_PET_ID
    assert body["expressiveness"] == "normal"
    assert body["app_icon"] is False
    ids = [p["id"] for p in body["pets"]]
    assert ids[0] == DEFAULT_PET_ID  # the default pet leads
    assert "miso" in ids
    gigi = body["pets"][0]
    assert gigi["builtin"] is True
    assert gigi["frame_size"] == FRAME
    assert gigi["sheet_url"] == f"/api/pets/{DEFAULT_PET_ID}/sheet.png"
    # Every state is resolved, so no client repeats the fallback table.
    assert set(gigi["animations"]) == set(PET_STATES)
    assert gigi["animations"]["sleeping"] == gigi["animations"]["idle"]
    assert set(gigi) == {
        "id", "name", "description", "builtin", "kind", "frame_size", "animations", "sheet_url"
    }
    assert gigi["kind"] == "sprite"


def test_list_reports_the_default_when_the_configured_pet_is_gone(env) -> None:
    env.app.state.config.ui.pet_id = "u0123456789abcdef"
    assert env.client.get("/api/pets").json()["active"] == DEFAULT_PET_ID
    # An old install's "none" (no figure on the desktop) is drawn as the default.
    env.app.state.config.ui.pet_id = "none"
    assert env.client.get("/api/pets").json()["active"] == DEFAULT_PET_ID


def test_sheet_is_served_with_safe_headers(env) -> None:
    r = env.client.get(f"/api/pets/{DEFAULT_PET_ID}/sheet.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-cache"  # built-ins change with updates
    assert r.content == (env.builtin / DEFAULT_PET_ID / "sheet.png").read_bytes()


def test_template_is_the_shipped_sheet_template(env) -> None:
    r = env.client.get("/api/pets/template.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "pet-template.png" in r.headers["content-disposition"]
    shipped = Path(loader.__file__).parent / "template" / "template.png"
    assert r.content == shipped.read_bytes()


@pytest.mark.parametrize(
    "pet_id", ["nope", "..", "..%2F..%2Fjarvis.toml", "none", "u0123456789abcdef", "GIGI.png"]
)
def test_unknown_or_malformed_sheet_ids_are_404(env, pet_id: str) -> None:
    assert env.client.get(f"/api/pets/{pet_id}/sheet.png").status_code == 404


# ---------------------------------------------------------------------------
# PUT /active
# ---------------------------------------------------------------------------


def test_put_active_saves_and_announces(env) -> None:
    r = env.client.put("/api/pets/active", json={"pet_id": "Miso"})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "active": "miso", "persisted": True}
    assert _toml_ui(env)["pet_id"] == "miso"
    assert _toml_ui(env)["orb_style"] == "jarvis_bar"
    assert env.app.state.config.ui.pet_id == "miso"
    (event,) = env.app.state.bus.events
    assert isinstance(event, PetChanged)
    assert (event.pet_id, event.source) == ("miso", "settings")


def test_put_active_refuses_none(env) -> None:
    r = env.client.put("/api/pets/active", json={"pet_id": "none"})
    assert r.status_code == 400
    assert "pet_id" not in _toml_ui(env)


@pytest.mark.parametrize(
    "pet_id,status", [("does-not-exist", 404), ("../x", 400), ("u0123456789abcdef", 404)]
)
def test_put_active_refuses_what_is_not_a_pet(env, pet_id: str, status: int) -> None:
    r = env.client.put("/api/pets/active", json={"pet_id": pet_id})
    assert r.status_code == status
    assert "pet_id" not in _toml_ui(env)
    assert env.app.state.bus.events == []


def test_a_dev_instance_does_not_change_the_shared_pet(env, monkeypatch) -> None:
    monkeypatch.setenv("JARVIS_INSTANCE", "dev")
    assert env.client.put("/api/pets/active", json={"pet_id": "miso"}).status_code == 409
    assert "pet_id" not in _toml_ui(env)


# ---------------------------------------------------------------------------
# PUT /app-icon
# ---------------------------------------------------------------------------


@pytest.fixture()
def icon_refreshes(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Record what the routes ask the desktop shell to show, instead of touching windows."""
    from dodaios.ui import app_icon

    calls: list[dict] = []
    monkeypatch.setattr(app_icon, "refresh_app_icon", lambda **kw: calls.append(kw))
    return calls


def test_put_app_icon_saves_and_applies(env, icon_refreshes) -> None:
    r = env.client.put("/api/pets/app-icon", json={"enabled": True})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "app_icon": True, "persisted": True}
    assert _toml_ui(env)["pet_app_icon"] is True
    assert env.client.get("/api/pets").json()["app_icon"] is True
    assert icon_refreshes == [{"enabled": True, "pet_id": DEFAULT_PET_ID}]


def test_changing_the_pet_reapplies_the_icon_only_when_it_is_on(env, icon_refreshes) -> None:
    env.client.put("/api/pets/active", json={"pet_id": "miso"})
    assert icon_refreshes == []
    env.client.put("/api/pets/app-icon", json={"enabled": True})
    env.client.put("/api/pets/active", json={"pet_id": DEFAULT_PET_ID})
    assert icon_refreshes[-1] == {"enabled": True, "pet_id": DEFAULT_PET_ID}
    assert len(icon_refreshes) == 2


def test_a_dev_instance_does_not_change_the_shared_app_icon(
    env, monkeypatch, icon_refreshes
) -> None:
    monkeypatch.setenv("JARVIS_INSTANCE", "dev")
    assert env.client.put("/api/pets/app-icon", json={"enabled": True}).status_code == 409
    assert "pet_app_icon" not in _toml_ui(env)
    assert icon_refreshes == []


# ---------------------------------------------------------------------------
# PUT /expressiveness
# ---------------------------------------------------------------------------


def test_put_expressiveness_saves_and_announces(env) -> None:
    from dodaios.core.events import PetExpressivenessChanged

    r = env.client.put("/api/pets/expressiveness", json={"level": "Lively"})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "expressiveness": "lively", "persisted": True}
    assert _toml_ui(env)["pet_expressiveness"] == "lively"
    assert env.app.state.config.ui.pet_expressiveness == "lively"
    assert env.client.get("/api/pets").json()["expressiveness"] == "lively"
    (event,) = env.app.state.bus.events
    assert isinstance(event, PetExpressivenessChanged)
    assert event.level == "lively"


def test_put_expressiveness_refuses_an_unknown_level(env) -> None:
    r = env.client.put("/api/pets/expressiveness", json={"level": "hyper"})
    assert r.status_code == 400
    assert "pet_expressiveness" not in _toml_ui(env)
    assert env.app.state.bus.events == []


# ---------------------------------------------------------------------------
# The removed desktop endpoints
# ---------------------------------------------------------------------------


def test_the_desktop_settings_and_visibility_endpoints_are_gone(env) -> None:
    assert env.client.put("/api/pets/settings", json={"scale": 1.5}).status_code in (404, 405)
    assert env.client.post("/api/pets/visibility", json={"visible": False}).status_code in (
        404,
        405,
    )
    paths = env.app.openapi()["paths"]
    assert "/api/pets/settings" not in paths
    assert "/api/pets/visibility" not in paths
    assert env.app.state.bus.events == []


# ---------------------------------------------------------------------------
# POST (create) and DELETE
# ---------------------------------------------------------------------------


def test_upload_creates_a_pet_that_lists_and_serves(env) -> None:
    r = _upload(env)
    assert r.status_code == 201, r.text
    pet = r.json()
    assert pet["id"].startswith("u") and len(pet["id"]) == 17
    assert pet["name"] == "Pixel"
    assert pet["builtin"] is False
    assert pet["sheet_url"] == f"/api/pets/{pet['id']}/sheet.png"

    ids = [p["id"] for p in env.client.get("/api/pets").json()["pets"]]
    assert pet["id"] in ids
    sheet = env.client.get(pet["sheet_url"])
    assert sheet.status_code == 200
    assert "immutable" in sheet.headers["cache-control"]


def test_upload_with_a_manifest_and_frame_size(env) -> None:
    manifest = json.dumps(
        {"animations": {"idle": {"row": 0, "frames": 2, "fps": 6, "loop": True}}}
    )
    r = _upload(env, manifest=manifest, frame_size="32")
    assert r.status_code == 201, r.text
    assert r.json()["animations"]["idle"]["fps"] == 6


@pytest.mark.parametrize(
    "sheet",
    [b"", b"GIF89a not a png", b"\x89PNG\r\n\x1a\n" + b"x" * (MAX_SHEET_BYTES + 10)],
    # Explicit ids: the default id of a 2 MB bytes value is the value itself,
    # and pytest plugins put the test id into an environment variable, which
    # Windows caps at 32 767 characters.
    ids=["empty", "not-a-png", "oversize"],
)
def test_upload_refusals_are_400_with_a_sentence(env, sheet: bytes) -> None:
    r = env.client.post(
        "/api/pets",
        files={"sheet": ("sheet.png", sheet, "image/png")},
        data={"name": "Pixel", "description": ""},
    )
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str) and r.json()["detail"]
    assert not any(env.data.glob("pets/u*"))


def test_upload_rejects_a_frame_size_that_is_not_a_number(env) -> None:
    assert _upload(env, frame_size="big").status_code == 400


def test_a_body_declared_too_large_is_refused_before_parsing(env) -> None:
    r = env.client.post(
        "/api/pets",
        content=b"x" * (MAX_REQUEST_BYTES + 1),
        headers={"content-type": "multipart/form-data; boundary=pets"},
    )
    assert r.status_code == 413
    assert "too large" in r.json()["detail"]
    assert not any(env.data.glob("pets/u*"))


def test_a_chunked_body_is_cut_off_at_the_ceiling(env) -> None:
    chunk = b"y" * (64 * 1024)
    chunks = (MAX_REQUEST_BYTES // len(chunk)) + 4

    def _stream():
        for _ in range(chunks):
            yield chunk

    r = env.client.post(
        "/api/pets",
        content=_stream(),
        headers={"content-type": "multipart/form-data; boundary=pets"},
    )
    assert r.status_code == 413
    assert not any(env.data.glob("pets/u*"))


def test_the_pet_cap_is_a_400_with_a_sentence(env, monkeypatch) -> None:
    monkeypatch.setattr(store_module, "MAX_USER_PETS", 1)
    assert _upload(env).status_code == 201
    r = _upload(env)
    assert r.status_code == 400
    assert "already have 1 pets" in r.json()["detail"]


def test_upload_rejects_a_manifest_that_is_not_json(env) -> None:
    r = _upload(env, manifest="{not json")
    assert r.status_code == 400
    assert "JSON" in r.json()["detail"]


def test_delete_removes_a_user_pet(env) -> None:
    pet_id = _upload(env).json()["id"]
    r = env.client.delete(f"/api/pets/{pet_id}")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "deleted": pet_id, "active": DEFAULT_PET_ID}
    assert env.client.get(f"/api/pets/{pet_id}/sheet.png").status_code == 404
    assert env.app.state.bus.events == []  # the active pet did not change


def test_deleting_the_active_pet_falls_back_to_the_default(env) -> None:
    pet_id = _upload(env).json()["id"]
    env.client.put("/api/pets/active", json={"pet_id": pet_id})
    env.app.state.bus.events.clear()

    r = env.client.delete(f"/api/pets/{pet_id}")
    assert r.status_code == 200
    assert r.json()["active"] == DEFAULT_PET_ID
    assert _toml_ui(env)["pet_id"] == DEFAULT_PET_ID
    (event,) = env.app.state.bus.events
    assert (event.pet_id, event.source) == (DEFAULT_PET_ID, "pet_deleted")


def test_built_in_pets_cannot_be_deleted(env) -> None:
    r = env.client.delete(f"/api/pets/{DEFAULT_PET_ID}")
    assert r.status_code == 400
    assert (env.builtin / DEFAULT_PET_ID / "pet.json").is_file()


@pytest.mark.parametrize("pet_id", ["u0123456789abcdef", "..", "none"])
def test_deleting_something_that_is_not_a_user_pet_changes_nothing(env, pet_id: str) -> None:
    assert env.client.delete(f"/api/pets/{pet_id}").status_code in (400, 404)


def test_delete_is_flagged_dangerous_for_the_cli(env) -> None:
    spec = env.app.openapi()
    operation = spec["paths"]["/api/pets/{pet_id}"]["delete"]
    assert operation.get("x-jarvis-dangerous") is True
    assert operation["tags"] == ["pets"]


# ---------------------------------------------------------------------------
# motion pets (jarvis-motion/1)
# ---------------------------------------------------------------------------

_MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 64
_WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01" + b"\x00" * 64


def _poster_png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (80, 60), (210, 190, 170)).save(out, "PNG")
    return out.getvalue()


def _upload_motion(env: SimpleNamespace, motions: dict | None = None) -> Any:
    table = motions or {
        "motions": {
            "idle": {"clip": 0},
            "working": {"clip": 1, "zoom": 1.5},
            "success": {"clip": 0, "loop": False, "max_ms": 3000},
        }
    }
    return env.client.post(
        "/api/pets/motion",
        files=[
            ("poster", ("poster.png", _poster_png(), "image/png")),
            ("clips", ("a.mp4", _MP4, "video/mp4")),
            ("clips", ("b.webm", _WEBM, "video/webm")),
        ],
        data={"name": "Me", "description": "My face.", "motions": json.dumps(table)},
    )


def test_motion_upload_creates_a_pet_that_lists_and_serves(env) -> None:
    r = _upload_motion(env)
    assert r.status_code == 201, r.text
    pet = r.json()
    assert pet["kind"] == "motion"
    assert pet["frame_size"] == 0 and pet["sheet_url"] == "" and pet["animations"] == {}
    motion = pet["motion"]
    assert motion["frame"] == "circle"
    assert set(motion["states"]) == set(PET_STATES)  # every state resolved
    assert motion["states"]["searching"]["from"] == "working"
    assert motion["states"]["working"]["zoom"] == 1.5
    assert motion["states"]["success"]["url"].startswith(
        f"/api/pets/{pet['id']}/media/clip-0.mp4?v="
    )
    assert motion["states"]["success"] == {
        "clip": "clip-0.mp4",
        "label": "clip-0.mp4",  # no label sent: the stored name stands in
        "url": motion["states"]["success"]["url"],
        "loop": False,
        "max_ms": 3000,
        "from": "success",
        "focal": [0.5, 0.5],
        "zoom": 1.0,
    }

    listed = {p["id"]: p for p in env.client.get("/api/pets").json()["pets"]}
    assert listed[pet["id"]] == pet

    clip = env.client.get(motion["states"]["working"]["url"])
    assert clip.status_code == 200
    assert clip.headers["content-type"] == "video/webm"
    assert clip.headers["x-content-type-options"] == "nosniff"
    assert clip.content == _WEBM
    poster = env.client.get(motion["poster_url"])
    assert poster.headers["content-type"] == "image/png"
    # A motion pet has no sheet, and the media route serves only listed files.
    assert env.client.get(f"/api/pets/{pet['id']}/sheet.png").status_code == 404
    assert env.client.get(f"/api/pets/{pet['id']}/media/pet.json").status_code == 404


def test_a_motion_pet_can_become_the_active_pet(env) -> None:
    pet_id = _upload_motion(env).json()["id"]
    r = env.client.put("/api/pets/active", json={"pet_id": pet_id})
    assert r.status_code == 200
    assert env.client.get("/api/pets").json()["active"] == pet_id


def test_motion_pet_can_be_edited_and_media_urls_change(env) -> None:
    original = _upload_motion(env).json()
    pet_id = original["id"]
    updated = env.client.put(
        f"/api/pets/{pet_id}/motion",
        files=[("clips", ("new.mp4", _MP4, "video/mp4"))],
        data={
            "name": "Gabriel", "description": "New description",
            "motions": json.dumps({"motions": {
                "idle": {"clip": "clip-0.mp4", "label": "blink.mp4"},
                "working": {"clip": 0, "label": "new.mp4"},
            }}),
        },
    )
    assert updated.status_code == 200, updated.text
    pet = updated.json()
    assert pet["id"] == pet_id and pet["name"] == "Gabriel"
    assert pet["motion"]["states"]["idle"]["clip"] == "clip-0.mp4"
    assert pet["motion"]["states"]["working"]["clip"] != "clip-1.webm"
    # The stored name is the app's; the person still sees the name they gave.
    assert pet["motion"]["states"]["idle"]["label"] == "blink.mp4"
    assert pet["motion"]["states"]["working"]["label"] == "new.mp4"
    assert pet["motion"]["poster_url"] != original["motion"]["poster_url"]
    assert env.client.get(pet["motion"]["states"]["working"]["url"]).status_code == 200
    assert env.client.get(f"/api/pets/{pet_id}/media/clip-1.webm").status_code == 404


@pytest.mark.parametrize("name", ["..%2Fpet.json", "clip-9.mp4", "sheet.png", "pet.json"])
def test_media_route_refuses_unlisted_names(env, name: str) -> None:
    pet_id = _upload_motion(env).json()["id"]
    assert env.client.get(f"/api/pets/{pet_id}/media/{name}").status_code == 404


def test_media_route_serves_a_sprite_sheet_too(env) -> None:
    r = env.client.get(f"/api/pets/{DEFAULT_PET_ID}/media/sheet.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"


def test_motion_upload_refusals_are_400_with_a_sentence(env) -> None:
    r = _upload_motion(env, {"motions": {"listening": {"clip": 0}}})
    assert r.status_code == 400
    assert "idle" in r.json()["detail"]
    assert not any(env.data.glob("pets/u*"))


def test_motion_upload_has_its_own_higher_ceiling(env) -> None:
    from dodaios.ui.web.pets_routes import MAX_MOTION_REQUEST_BYTES

    assert MAX_MOTION_REQUEST_BYTES > MAX_REQUEST_BYTES
    r = env.client.post(
        "/api/pets/motion",
        content=b"x" * (MAX_MOTION_REQUEST_BYTES + 1),
        headers={"content-type": "multipart/form-data; boundary=pets"},
    )
    assert r.status_code == 413
    assert "too large" in r.json()["detail"]


def test_active_custom_motion_pet_persists_across_restart_and_ui_updates(
    env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chosen custom motion pet stays active across other [ui] writes and restarts."""
    import asyncio

    from dodaios.core import config_writer
    from dodaios.ui.pets import boot_fastpath

    pet_id = _upload_motion(env).json()["id"]
    pick = env.client.put("/api/pets/active", json={"pet_id": pet_id})
    assert pick.status_code == 200
    assert pick.json() == {"ok": True, "active": pet_id, "persisted": True}
    assert _toml_ui(env)["pet_id"] == pet_id

    # Updating unrelated [ui] preferences must never reset pet_id.
    assert env.client.put("/api/pets/expressiveness", json={"level": "lively"}).status_code == 200
    assert env.client.put("/api/pets/app-icon", json={"enabled": True}).status_code == 200
    config_writer.set_look_id("pulse-ring", path=env.toml)
    ui_table = _toml_ui(env)
    assert ui_table["pet_id"] == pet_id

    # Cold boot fastpath reads the persisted custom pet, not the built-in default.
    monkeypatch.setattr(boot_fastpath, "_DATA_DIR_OVERRIDE", env.data)
    monkeypatch.setattr(boot_fastpath, "_CONFIG_PATH_OVERRIDE", env.toml)
    monkeypatch.setattr(boot_fastpath, "_BUILTIN_DIR_OVERRIDE", env.builtin)
    chunks: list[bytes] = []

    async def _send(msg: dict[str, Any]) -> None:
        if msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))

    handled = asyncio.run(
        boot_fastpath.handle({"type": "http", "method": "GET", "path": "/api/pets"}, None, _send)
    )
    assert handled is True
    fastpath_body = json.loads(b"".join(chunks))
    assert fastpath_body["active"] == pet_id
    assert any(p["id"] == pet_id and p["kind"] == "motion" for p in fastpath_body["pets"])

    # Full app restart loads UIConfig from TOML and still serves the custom pet as active.
    restarted_app = FastAPI()
    restarted_app.include_router(router)
    restarted_app.state.config = SimpleNamespace(ui=UIConfig(**ui_table))
    restarted_app.state.bus = RecordingBus()
    restarted_body = TestClient(restarted_app).get("/api/pets").json()
    assert restarted_body["active"] == pet_id
    assert restarted_body["active"] != DEFAULT_PET_ID
