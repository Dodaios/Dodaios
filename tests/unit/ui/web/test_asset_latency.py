"""Serve the desktop bundle without repeated path lookups or blocking the event loop."""

import asyncio
import gzip
import os
import threading

import pytest

from dodaios.ui.web.fast_bootstrap import FastBootstrap
from dodaios.ui.web.server_parts.static_assets import _ImmutableAssets


def scope(path, accept=b"identity"):
    return {
        "type": "http",
        "method": "GET",
        "path": "/" + path,
        "headers": [(b"accept-encoding", accept)],
    }


@pytest.mark.asyncio
async def test_real_gzip_sidecar_is_reused_and_stale_bytes_are_never_served(tmp_path):
    file = tmp_path / "bundle.js"
    raw = b"const value = 2;\n" * 1000
    file.write_bytes(raw)
    sidecar = tmp_path / "bundle.js.gz"
    packed = gzip.compress(raw, compresslevel=8, mtime=0)
    sidecar.write_bytes(packed)
    assets = _ImmutableAssets(str(tmp_path))
    result = await assets.get_response(file.name, scope(file.name, b"gzip"))
    assert result.body == packed
    assert result.headers["content-encoding"] == "gzip"
    os.utime(sidecar, (1, 1))
    updated = raw + b"// changed"
    file.write_bytes(updated)
    result = await assets.get_response(file.name, scope(file.name, b"gzip"))
    assert gzip.decompress(result.body) == updated


@pytest.mark.asyncio
async def test_one_validated_lookup_per_uncompressed_image(tmp_path, monkeypatch):
    (tmp_path / "card.png").write_bytes(b"fixture")
    assets = _ImmutableAssets(str(tmp_path))
    lookups = []
    original = assets.lookup_path

    def counted(path):
        lookups.append(path)
        return original(path)

    monkeypatch.setattr(assets, "lookup_path", counted)
    response = await assets.get_response("card.png", scope("card.png"))
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert lookups == ["card.png"]


@pytest.mark.asyncio
async def test_cold_asset_resolution_never_blocks_the_desktop_loop(tmp_path, monkeypatch):
    (tmp_path / "icon.png").write_bytes(b"asset")
    server = FastBootstrap(dist_dir=tmp_path)
    original = server._resolve_static_file
    entered, finish = threading.Event(), threading.Event()

    def slow(path):
        entered.set()
        assert finish.wait(3)
        return original(path)

    frames = []

    async def collect(frame):
        frames.append(frame)

    monkeypatch.setattr(server, "_resolve_static_file", slow)
    task = asyncio.create_task(server._serve_static(scope("icon.png"), collect))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        assert not task.done()
    finally:
        finish.set()
    assert await task
    assert frames[-1]["body"] == b"asset"
