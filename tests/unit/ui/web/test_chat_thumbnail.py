"""Small display copies must leave full downloads, privacy and animation intact."""

from __future__ import annotations

import asyncio
import io
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from dodaios.ui.web import chat_thumbnail
from dodaios.ui.web.outputs_routes import router

_SLUG = "chat-media-" + "a" * 24
_RECOVERED = "20261214T120000__generated-image__" + "b" * 16


def _asset(root: Path, slug: str, name: str = "media.png") -> tuple[Path, str]:
    rel = f"tasks/chat/artifacts/files/{name}"
    target = root / slug / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    return target, f"/api/outputs/{slug}/files/{rel}/download"


@pytest.fixture
def client(tmp_path):
    app = FastAPI()
    app.include_router(router)
    app.state.outputs_root = tmp_path
    with TestClient(app) as opened:
        yield opened


@pytest.mark.parametrize(
    ("slug", "name"), [(_SLUG, "media.png"), (_RECOVERED, "generated-image.png")]
)
def test_archive_preview_is_small_bounded_cached_and_private(
    tmp_path, client, slug, name, monkeypatch
):
    file, url = _asset(tmp_path, slug, name)
    Image.effect_noise((1600, 900), 64).save(file, compress_level=1)
    original = file.read_bytes()
    opened = []
    real_open = Image.open

    def track(*args, **kwargs):
        opened.append(threading.get_ident())
        return real_open(*args, **kwargs)

    monkeypatch.setattr(Image, "open", track)
    preview = url + "?disposition=inline&preview=chat"
    first = client.get(preview)
    assert first.status_code == 200
    assert len(first.content) < len(original) // 10
    assert first.headers["content-type"] == "image/jpeg"
    assert first.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert first.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in first.headers["content-security-policy"]
    with real_open(io.BytesIO(first.content)) as thumb:
        assert thumb.size == (512, 288)
    assert client.get(preview).content == first.content
    assert len(opened) == 1 and opened[0] != client.portal.call(threading.get_ident)
    assert client.get(url + "?disposition=inline").content == original
    assert client.get(url + "?preview=chat").content == original
    assert client.get(preview, headers={"Range": "bytes=0-63"}).content == original[:64]
    file.unlink()
    assert client.get(preview).status_code == 404


def test_preview_preserves_transparency(tmp_path, client):
    file, url = _asset(tmp_path, _SLUG)
    Image.new("RGBA", (1440, 900), (40, 100, 210, 77)).save(file, compress_level=0)
    response = client.get(url + "?disposition=inline&preview=chat")
    with Image.open(io.BytesIO(response.content)) as thumb:
        assert thumb.size == (512, 320)
        assert thumb.getpixel((0, 0))[3] == 77


def test_preview_respects_camera_orientation_and_strips_exif(tmp_path, client):
    file, url = _asset(tmp_path, _SLUG, "media.jpg")
    image = Image.effect_noise((1600, 900), 64)
    exif = Image.Exif()
    exif[274] = 6
    image.save(file, quality=91, exif=exif)
    response = client.get(url + "?disposition=inline&preview=chat")
    with Image.open(io.BytesIO(response.content)) as thumb:
        assert thumb.size == (288, 512)
        assert not thumb.getexif()


def test_preview_bypasses_unsupported_or_small_images_and_other_deliverables(tmp_path, client):
    for slug, name in [(_SLUG, "media.png"), (_SLUG, "media.svg"), ("mission_001", "media.png")]:
        file, url = _asset(tmp_path, slug, name)
        if name.endswith(".svg"):
            file.write_bytes(b"<svg/>")
        else:
            width = 32 if slug == _SLUG else 1000
            Image.new("RGB", (width, width)).save(file, compress_level=0)
        response = client.get(url + "?disposition=inline&preview=chat")
        assert response.content == file.read_bytes()
    file, url = _asset(tmp_path, _SLUG)
    file.write_bytes(b"not an image")
    assert client.get(url + "?disposition=inline&preview=chat").content == file.read_bytes()


def test_preview_does_not_decode_large_or_animated_files(tmp_path, client, monkeypatch):
    file, url = _asset(tmp_path, _SLUG)
    image = Image.new("RGB", (700, 600))
    image.save(file, save_all=True, append_images=[Image.new("RGB", image.size, "blue")])
    preview = url + "?disposition=inline&preview=chat"
    assert client.get(preview).content == file.read_bytes()
    image.save(file, compress_level=0)
    monkeypatch.setattr(chat_thumbnail, "_MAX_PIXELS", 10_000)
    assert client.get(preview).content == file.read_bytes()


def test_thumbnail_cannot_bypass_the_existing_deliverable_allowlist(tmp_path, client):
    file = tmp_path / _SLUG / "private" / "media.png"
    file.parent.mkdir(parents=True)
    Image.new("RGB", (750, 750)).save(file)
    url = f"/api/outputs/{_SLUG}/files/private/media.png/download?disposition=inline&preview=chat"
    assert client.get(url).status_code == 404


@pytest.mark.asyncio
async def test_many_slow_tiles_leave_shared_workers_available(tmp_path, monkeypatch):
    ready = threading.Event()
    release = threading.Event()
    lock = threading.Lock()
    workers: set[int] = set()
    peak = 0

    def hold(_file):
        nonlocal peak
        with lock:
            workers.add(threading.get_ident())
            peak = max(peak, len(workers))
            if len(workers) == 2:
                ready.set()
        try:
            assert release.wait(5)
        finally:
            with lock:
                workers.remove(threading.get_ident())
        return None

    monkeypatch.setattr(chat_thumbnail, "_read", hold)
    requests = [
        asyncio.create_task(chat_thumbnail.thumbnail(_SLUG, tmp_path / str(i) / "media.png"))
        for i in range(12)
    ]
    try:
        assert await asyncio.to_thread(ready.wait, 3)
        ordinary = await asyncio.wait_for(asyncio.to_thread(threading.get_ident), timeout=1)
        assert ordinary not in workers
    finally:
        release.set()
        await asyncio.gather(*requests)
    assert peak == 2
