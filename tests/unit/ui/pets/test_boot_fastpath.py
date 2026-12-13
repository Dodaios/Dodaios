"""Tests for the stdlib-only warm-up fastpath serving /api/pets during boot."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from dodaios.ui.pets import boot_fastpath
from dodaios.ui.web.fast_bootstrap import FastBootstrap


def _make_motion_pet(data_dir: Path, pet_id: str = "u0123456789abcdef") -> Path:
    folder = data_dir / "pets" / pet_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "poster.png").write_bytes(b"\x89PNG\r\n\x1a\nposter")
    (folder / "clip-0.mp4").write_bytes(b"0123456789abcdef")
    manifest = {
        "format": "jarvis-motion/1",
        "id": pet_id,
        "name": "Nelson",
        "description": "Animated face.",
        "poster": "poster.png",
        "frame": "circle",
        "min_motion_px": 32,
        "focal": [0.5, 0.35],
        "zoom": 1.15,
        "motions": {"idle": {"file": "clip-0.mp4", "loop": True}},
    }
    (folder / "pet.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


async def _call_asgi(
    app: Any,
    method: str,
    path: str,
    *,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> tuple[int, dict[bytes, bytes], bytes]:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": headers or [(b"host", b"127.0.0.1:47821")],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 47821),
    }
    status = 0
    resp_headers: dict[bytes, bytes] = {}
    chunks: list[bytes] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg: dict[str, Any]) -> None:
        nonlocal status
        if msg["type"] == "http.response.start":
            status = msg["status"]
            resp_headers.update({k.lower(): v for k, v in msg.get("headers", [])})
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))

    await app(scope, receive, send)
    return status, resp_headers, b"".join(chunks)


def test_boot_fastpath_serves_active_motion_pet_and_range_during_warmup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pet_id = "u0123456789abcdef"
    _make_motion_pet(tmp_path, pet_id)
    cfg = tmp_path / "dodaios.toml"
    cfg.write_text(
        f'[ui]\npet_id = "{pet_id}"\npet_expressiveness = "lively"\npet_app_icon = true\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(boot_fastpath, "_DATA_DIR_OVERRIDE", tmp_path)
    monkeypatch.setattr(boot_fastpath, "_CONFIG_PATH_OVERRIDE", cfg)
    monkeypatch.setattr(boot_fastpath, "_BUILTIN_DIR_OVERRIDE", tmp_path / "no-builtins")

    server = FastBootstrap(hold_timeout=0.05)

    # 1. GET /api/pets answers immediately while still warming (self._ready not set).
    status, _hdrs, body = asyncio.run(_call_asgi(server._asgi, "GET", "/api/pets"))
    assert status == 200
    payload = json.loads(body)
    assert payload["active"] == pet_id
    assert payload["expressiveness"] == "lively"
    assert payload["app_icon"] is True
    assert len(payload["pets"]) == 1
    pet = payload["pets"][0]
    assert pet["kind"] == "motion"
    assert pet["motion"]["states"]["idle"]["clip"] == "clip-0.mp4"

    # 2. Full media fetch works with nosniff and accept-ranges.
    status, hdrs, body = asyncio.run(
        _call_asgi(server._asgi, "GET", f"/api/pets/{pet_id}/media/clip-0.mp4")
    )
    assert status == 200
    assert hdrs[b"content-type"] == b"video/mp4"
    assert hdrs[b"x-content-type-options"] == b"nosniff"
    assert hdrs[b"accept-ranges"] == b"bytes"
    assert body == b"0123456789abcdef"

    # 3. Byte-range request returns 206 Partial Content for <video> playback.
    status, hdrs, body = asyncio.run(
        _call_asgi(
            server._asgi,
            "GET",
            f"/api/pets/{pet_id}/media/clip-0.mp4",
            headers=[(b"host", b"127.0.0.1:47821"), (b"range", b"bytes=2-5")],
        )
    )
    assert status == 206
    assert hdrs[b"content-range"] == b"bytes 2-5/16"
    assert body == b"2345"

    # 4. Unlisted file or traversal returns 404.
    status, _hdrs, _body = asyncio.run(
        _call_asgi(server._asgi, "GET", f"/api/pets/{pet_id}/media/pet.json")
    )
    assert status == 404
    status, _hdrs, _body = asyncio.run(
        _call_asgi(server._asgi, "GET", f"/api/pets/{pet_id}/sheet.png")
    )
    assert status == 404


def test_boot_fastpath_holds_writes_and_untrusted_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(boot_fastpath, "_DATA_DIR_OVERRIDE", tmp_path)
    monkeypatch.setattr(boot_fastpath, "_CONFIG_PATH_OVERRIDE", tmp_path / "missing.toml")
    monkeypatch.setattr(boot_fastpath, "_BUILTIN_DIR_OVERRIDE", tmp_path / "no-builtins")

    async def _run() -> None:
        server = FastBootstrap(hold_timeout=0.02)
        # PUT falls through to hold -> 503 warming after timeout.
        status, _hdrs, _body = await _call_asgi(server._asgi, "PUT", "/api/pets/active")
        assert status == 503

        # Foreign Host falls through to hold -> 503 warming after timeout.
        status, _hdrs, _body = await _call_asgi(
            server._asgi,
            "GET",
            "/api/pets",
            headers=[(b"host", b"evil.example.com")],
        )
        assert status == 503

    asyncio.run(_run())
