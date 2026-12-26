"""Unit tests for fixed 'Dodaios' assistant name and single official Dodaios pet."""
from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from dodaios.brain.assistant_name import (
    FIXED_ASSISTANT_NAME,
    agent_brand,
    agent_brand_from_name,
    resolve_assistant_name,
)
from dodaios.core import config as config_module
from dodaios.core.config import UIConfig
from dodaios.core.events import PetChanged
from dodaios.core.pet_defaults import DEFAULT_PET_ID
from dodaios.ui.pets import loader
from dodaios.ui.pets.states import PET_STATES
from dodaios.ui.web.pets_routes import router

FRAME = 32


def _sheet_png(rows: int = 1, cols: int = 2) -> bytes:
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
    (folder / "sheet.png").write_bytes(_sheet_png())
    (folder / "pet.json").write_text(
        json.dumps(
            {
                "format": "jarvis-pet/1",
                "id": pet_id,
                "name": pet_id.title(),
                "description": f"Official {pet_id} pet.",
                "frame_size": FRAME,
                "sheet": "sheet.png",
                "animations": {"idle": {"row": 0, "frames": 2, "fps": 4, "loop": True}},
            }
        ),
        encoding="utf-8",
    )


class _RecordingBus:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def publish(self, event: Any) -> None:
        self.events.append(event)


@pytest.fixture()
def pets_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    builtin = tmp_path / "builtin"
    _write_builtin(builtin, "dodaios")
    _write_builtin(builtin, "gigi")
    _write_builtin(builtin, "miso")
    monkeypatch.setattr(loader, "builtin_root", lambda: builtin)

    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config_module, "DATA_DIR", data)

    toml = tmp_path / "dodaios.toml"
    toml.write_text('[ui]\norb_style = "jarvis_bar"\n', encoding="utf-8")
    monkeypatch.setenv("JARVIS_CONFIG", str(toml))
    monkeypatch.delenv("JARVIS_INSTANCE", raising=False)

    app = FastAPI()
    app.include_router(router)
    app.state.config = SimpleNamespace(ui=UIConfig())
    app.state.bus = _RecordingBus()
    return SimpleNamespace(client=TestClient(app), app=app, toml=toml, builtin=builtin)


# ---------------------------------------------------------------------------
# Fixed assistant name
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cfg",
    [
        None,
        SimpleNamespace(),
        SimpleNamespace(trigger=SimpleNamespace(wake_word=SimpleNamespace(phrase="Hey Jarvis"))),
        SimpleNamespace(trigger=SimpleNamespace(wake_word=SimpleNamespace(phrase="Hey Athena"))),
        SimpleNamespace(persona=SimpleNamespace(name="Friday")),
    ],
)
def test_assistant_name_is_always_dodaios(cfg: Any) -> None:
    assert FIXED_ASSISTANT_NAME == "Dodaios"
    assert resolve_assistant_name(cfg) == "Dodaios"
    assert agent_brand(cfg) == "Dodaios-Agent"
    assert agent_brand_from_name("Anything") == "Dodaios-Agent"
    assert agent_brand_from_name("") == "Dodaios-Agent"


# ---------------------------------------------------------------------------
# Single official Dodaios pet
# ---------------------------------------------------------------------------


def test_default_pet_id_is_dodaios() -> None:
    assert DEFAULT_PET_ID == "dodaios"


def test_get_pets_returns_only_dodaios(pets_env: SimpleNamespace) -> None:
    # Even if config holds a legacy pet_id, API always reports dodaios.
    pets_env.app.state.config.ui.pet_id = "gigi"
    resp = pets_env.client.get("/api/pets")
    assert resp.status_code == 200
    body = resp.json()

    assert body["active"] == "dodaios"
    assert body["active_id"] == "dodaios"
    assert len(body["pets"]) == 1
    pet = body["pets"][0]
    assert pet["id"] == "dodaios"
    assert pet["sheet_url"] == "/api/pets/dodaios/sheet.png"
    assert set(pet["animations"]) == set(PET_STATES)


def test_sheet_serves_only_dodaios(pets_env: SimpleNamespace) -> None:
    ok = pets_env.client.get("/api/pets/dodaios/sheet.png")
    assert ok.status_code == 200
    assert ok.headers["content-type"] == "image/png"

    assert pets_env.client.get("/api/pets/gigi/sheet.png").status_code == 404
    assert pets_env.client.get("/api/pets/miso/sheet.png").status_code == 404


def test_put_and_post_active_map_to_dodaios(pets_env: SimpleNamespace) -> None:
    for method, requested in [("put", "dodaios"), ("put", "gigi"), ("post", "miso")]:
        resp = getattr(pets_env.client, method)("/api/pets/active", json={"pet_id": requested})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True
        assert data["active"] == "dodaios"
        assert data["active_id"] == "dodaios"
        assert pets_env.app.state.config.ui.pet_id == "dodaios"

    events = pets_env.app.state.bus.events
    assert len(events) == 3
    assert all(isinstance(ev, PetChanged) and ev.pet_id == "dodaios" for ev in events)


def test_create_and_delete_pet_return_405(pets_env: SimpleNamespace) -> None:
    create_resp = pets_env.client.post("/api/pets")
    assert create_resp.status_code == 405
    assert "single official pet" in create_resp.json()["detail"].lower()

    delete_resp = pets_env.client.delete("/api/pets/dodaios")
    assert delete_resp.status_code == 405
    assert "single official pet" in delete_resp.json()["detail"].lower()
