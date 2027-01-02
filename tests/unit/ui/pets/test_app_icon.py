"""The active pet's face as the app icon (``dodaios/ui/pets/app_icon.py``, docs/pets.md)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from PIL import Image

from dodaios.ui.pets import app_icon, loader
from dodaios.ui.pets.app_icon import ICO_SIZES, MASTER_PX, crop_box, pet_app_icon

PET_ID = "u0123456789abcdef"


def _write_motion_pet(data: Path, *, frame: str = "circle", colour=(200, 40, 40)) -> Path:
    folder = data / "pets" / PET_ID
    folder.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (120, 80), colour).save(folder / "poster.png")
    (folder / "clip-0.mp4").write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 32)
    manifest = {
        "format": "jarvis-motion/1",
        "id": PET_ID,
        "name": "Me",
        "description": "",
        "poster": "poster.png",
        "frame": frame,
        "focal": [0.5, 0.4],
        "zoom": 1.5,
        "motions": {"idle": {"file": "clip-0.mp4", "loop": True}},
    }
    (folder / "pet.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


def _write_sprite_pet(root: Path, pet_id: str = "blob") -> None:
    folder = root / pet_id
    folder.mkdir(parents=True)
    sheet = Image.new("RGBA", (64, 32), (0, 0, 0, 0))
    sheet.paste((20, 120, 220, 255), (8, 8, 24, 24))
    sheet.paste((20, 120, 220, 255), (40, 8, 56, 24))
    buf = io.BytesIO()
    sheet.save(buf, "PNG")
    (folder / "sheet.png").write_bytes(buf.getvalue())
    (folder / "pet.json").write_text(
        json.dumps({
            "format": "jarvis-pet/1", "id": pet_id, "name": "Blob", "description": "",
            "frame_size": 32, "sheet": "sheet.png",
            "animations": {"idle": {"row": 0, "frames": 2, "fps": 4, "loop": True}},
        }),
        encoding="utf-8",
    )


def test_crop_box_matches_cover_then_zoom_around_the_focal_point() -> None:
    # Square image, no zoom: everything.
    assert crop_box(100, 100, (0.5, 0.5), 1.0) == (0, 0, 100, 100)
    # Zoom 2 around the centre keeps the middle half.
    assert crop_box(100, 100, (0.5, 0.5), 2.0) == (25, 25, 75, 75)
    # A wide image: cover keeps a square slid to the focal point.
    assert crop_box(200, 100, (1.0, 0.5), 1.0) == (100, 0, 200, 100)
    # Out-of-range input is clamped, never a box outside the image.
    assert crop_box(100, 100, (-3.0, 9.0), 0.2) == (0, 0, 100, 100)


def test_a_motion_pet_becomes_a_round_multi_size_icon(tmp_path: Path) -> None:
    _write_motion_pet(tmp_path)
    icon = pet_app_icon(PET_ID, data_dir=tmp_path)
    assert icon is not None
    assert icon.ico.parent == tmp_path / "app-icon"
    with Image.open(icon.png) as png:
        assert png.size == (MASTER_PX, MASTER_PX)
        assert png.getpixel((0, 0))[3] == 0  # outside the circle
        assert png.getpixel((MASTER_PX // 2, MASTER_PX // 2)) == (200, 40, 40, 255)
    with Image.open(icon.ico) as ico:
        assert set(ico.info["sizes"]) == {(s, s) for s in ICO_SIZES}


def test_a_square_frame_keeps_its_corners(tmp_path: Path) -> None:
    _write_motion_pet(tmp_path, frame="square")
    icon = pet_app_icon(PET_ID, data_dir=tmp_path)
    assert icon is not None
    with Image.open(icon.png) as png:
        assert png.getpixel((0, 0))[3] == 255


def test_the_icon_is_cached_and_redrawn_when_the_pet_changes(tmp_path: Path) -> None:
    _write_motion_pet(tmp_path)
    first = pet_app_icon(PET_ID, data_dir=tmp_path)
    assert pet_app_icon(PET_ID, data_dir=tmp_path) == first
    _write_motion_pet(tmp_path, colour=(10, 200, 10))  # a new poster
    second = pet_app_icon(PET_ID, data_dir=tmp_path)
    assert second is not None and second != first
    assert not first.ico.exists() and not first.png.exists()  # the stale files are gone
    with Image.open(second.png) as png:
        assert png.getpixel((MASTER_PX // 2, MASTER_PX // 2)) == (10, 200, 10, 255)


def test_a_sprite_pet_becomes_its_first_idle_cell_with_hard_edges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builtin = tmp_path / "builtin"
    _write_sprite_pet(builtin)
    monkeypatch.setattr(loader, "builtin_root", lambda: builtin)
    icon = pet_app_icon("blob", data_dir=tmp_path)
    assert icon is not None
    with Image.open(icon.png) as png:
        colours = {c for _n, c in png.getcolors(MASTER_PX * MASTER_PX)}
    assert colours <= {(0, 0, 0, 0), (20, 120, 220, 255)}  # no blur between pixels


def test_an_unknown_or_broken_pet_gives_no_icon(tmp_path: Path) -> None:
    assert pet_app_icon(PET_ID, data_dir=tmp_path) is None
    folder = _write_motion_pet(tmp_path)
    (folder / "poster.png").write_bytes(b"not a png")
    assert pet_app_icon(PET_ID, data_dir=tmp_path) is None
    assert not (tmp_path / app_icon.CACHE_DIR_NAME).exists() or not any(
        (tmp_path / app_icon.CACHE_DIR_NAME).iterdir()
    )
