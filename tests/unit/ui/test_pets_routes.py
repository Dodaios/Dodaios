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
    assert set(body) == {"active", "active_id", "pets"}  # no desktop settings any more
    assert body["active"] == DEFAULT_PET_ID
    assert body["active_id"] == DEFAULT_PET_ID
    ids = [p["id"] for p in body["pets"]]
    assert ids == [DEFAULT_PET_ID]  # single official Dodaios pet
    dodaios_pet = body["pets"][0]
    assert dodaios_pet["builtin"] is True
    assert dodaios_pet["frame_size"] == FRAME
    assert dodaios_pet["sheet_url"] == f"/api/pets/{DEFAULT_PET_ID}/sheet.png"
    # Every state is resolved, so no client repeats the fallback table.
    assert set(dodaios_pet["animations"]) == set(PET_STATES)
    assert dodaios_pet["animations"]["sleeping"] == dodaios_pet["animations"]["idle"]
    assert set(dodaios_pet) == {
        "id", "name", "description", "builtin", "frame_size", "animations", "sheet_url"
    }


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


def test_acts_sheet_is_404_when_pet_has_no_acts(env) -> None:
    assert env.client.get(f"/api/pets/{DEFAULT_PET_ID}/acts.png").status_code == 404
    assert env.client.get("/api/pets/nope/acts.png").status_code == 404


def test_acts_metadata_and_sheet_are_served_when_present(env) -> None:
    folder = env.builtin / DEFAULT_PET_ID
    (folder / "acts.png").write_bytes(_sheet_png(rows=2, cols=4))
    manifest_path = folder / "pet.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["acts_sheet"] = "acts.png"
    data["acts"] = {
        "work_turbo": {"row": 0, "frames": 4, "fps": 10, "loop": False},
        "work_sip": {"row": 1, "frames": 4, "fps": 7, "loop": False},
    }
    manifest_path.write_text(json.dumps(data), encoding="utf-8")

    body = env.client.get("/api/pets").json()
    dodaios_pet = body["pets"][0]
    assert dodaios_pet["acts_sheet_url"] == f"/api/pets/{DEFAULT_PET_ID}/acts.png"
    assert dodaios_pet["acts"] == {
        "work_turbo": {"row": 0, "frames": 4, "fps": 10, "loop": False},
        "work_sip": {"row": 1, "frames": 4, "fps": 7, "loop": False},
    }

    r = env.client.get(f"/api/pets/{DEFAULT_PET_ID}/acts.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-cache"
    assert r.content == (folder / "acts.png").read_bytes()


# ---------------------------------------------------------------------------
# PUT /active
# ---------------------------------------------------------------------------


def test_put_active_saves_and_announces(env) -> None:
    r = env.client.put("/api/pets/active", json={"pet_id": "Miso"})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "ok": True,
        "active": DEFAULT_PET_ID,
        "active_id": DEFAULT_PET_ID,
        "persisted": True,
    }
    assert _toml_ui(env)["pet_id"] == DEFAULT_PET_ID
    assert _toml_ui(env)["orb_style"] == "jarvis_bar"
    assert env.app.state.config.ui.pet_id == DEFAULT_PET_ID
    (event,) = env.app.state.bus.events
    assert isinstance(event, PetChanged)
    assert (event.pet_id, event.source) == (DEFAULT_PET_ID, "settings")


def test_put_active_maps_legacy_none_to_official_pet(env) -> None:
    r = env.client.put("/api/pets/active", json={"pet_id": "none"})
    assert r.status_code == 200
    assert r.json()["active"] == DEFAULT_PET_ID
    assert _toml_ui(env)["pet_id"] == DEFAULT_PET_ID


def test_put_active_refuses_malformed_id(env) -> None:
    r = env.client.put("/api/pets/active", json={"pet_id": "../x"})
    assert r.status_code == 400
    assert "pet_id" not in _toml_ui(env)
    assert env.app.state.bus.events == []


@pytest.mark.parametrize("pet_id", ["does-not-exist", "u0123456789abcdef"])
def test_put_active_maps_legacy_ids_to_official_pet(env, pet_id: str) -> None:
    r = env.client.put("/api/pets/active", json={"pet_id": pet_id})
    assert r.status_code == 200
    assert r.json()["active"] == DEFAULT_PET_ID
    assert _toml_ui(env)["pet_id"] == DEFAULT_PET_ID


def test_a_dev_instance_does_not_change_the_shared_pet(env, monkeypatch) -> None:
    monkeypatch.setenv("JARVIS_INSTANCE", "dev")
    assert env.client.put("/api/pets/active", json={"pet_id": "miso"}).status_code == 409
    assert "pet_id" not in _toml_ui(env)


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
# POST (create) and DELETE — disabled under single official pet contract
# ---------------------------------------------------------------------------


def test_upload_is_disabled_with_405(env) -> None:
    r = _upload(env)
    assert r.status_code == 405, r.text
    assert "single official pet" in r.json()["detail"]
    assert not any(env.data.glob("pets/u*"))


def test_a_body_declared_too_large_is_refused_before_parsing(env) -> None:
    r = env.client.post(
        "/api/pets",
        content=b"x" * (MAX_REQUEST_BYTES + 1),
        headers={"content-type": "multipart/form-data; boundary=pets"},
    )
    assert r.status_code == 413
    assert "too large" in r.json()["detail"]
    assert not any(env.data.glob("pets/u*"))


@pytest.mark.parametrize("pet_id", [DEFAULT_PET_ID, "u0123456789abcdef", "..", "none"])
def test_delete_is_disabled_with_405(env, pet_id: str) -> None:
    r = env.client.delete(f"/api/pets/{pet_id}")
    assert r.status_code in (404, 405)
    assert (env.builtin / DEFAULT_PET_ID / "pet.json").is_file()


def test_delete_is_flagged_dangerous_for_the_cli(env) -> None:
    spec = env.app.openapi()
    operation = spec["paths"]["/api/pets/{pet_id}"]["delete"]
    assert operation.get("x-jarvis-dangerous") is True
    assert operation["tags"] == ["pets"]
