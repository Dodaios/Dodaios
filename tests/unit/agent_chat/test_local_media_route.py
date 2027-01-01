"""GET /api/agent-chat/local-media streams a media file a chat link names.

The chat draws a linked picture, video or sound through this route. It serves
only what ``prepare_chat_open`` resolves — the same rules as ``/open-path`` —
and only to the app's own window: a request another site started, or one that
did not come from this machine, gets a 404.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.ui.web.agent_chat_routes import router

pytestmark = pytest.mark.no_auto_web_auth

# A one-pixel PNG — real bytes, so the mime guess behaves.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000100" + "05fe02fe" + "0000000049454e44ae426082"
)

_BASE_URL = "http://127.0.0.1:47821"


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app, base_url=_BASE_URL, client=("127.0.0.1", 50_000))


def test_a_linked_media_file_is_served_for_inline_play(tmp_path: Path) -> None:
    folder = tmp_path / "project"
    folder.mkdir()
    shot = folder / "out" / "shot.png"
    shot.parent.mkdir()
    shot.write_bytes(PNG)
    clip = folder / "clip.mp4"
    clip.write_bytes(b"video")

    with _client() as client:
        res = client.get(
            "/api/agent-chat/local-media",
            params={"path": "out/shot.png", "cwd": str(folder)},
        )
        assert res.status_code == 200, res.text
        assert res.headers["content-type"] == "image/png"
        assert res.headers["content-security-policy"] == "default-src 'none'; sandbox"
        assert res.content == PNG
        # An absolute path and a bare name inside the folder serve the same way.
        for params in (
            {"path": str(clip)},
            {"path": "clip.mp4", "cwd": str(folder)},
            *([{"path": "/" + clip.as_posix()}] if clip.drive else []),
        ):
            res = client.get("/api/agent-chat/local-media", params=params)
            assert res.status_code == 200, params
            assert res.headers["content-type"] == "video/mp4"


def test_the_local_media_route_serves_nothing_it_should_not(tmp_path: Path) -> None:
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "logo.svg").write_text("<svg/>", encoding="utf-8")
    (folder / "notes.txt").write_text("not media", encoding="utf-8")
    (folder / "run.exe").write_bytes(b"nope")
    (tmp_path / "outside.png").write_bytes(PNG)

    with _client() as client:
        refused = [
            {"path": "logo.svg", "cwd": str(folder)},  # script-capable
            {"path": "notes.txt", "cwd": str(folder)},  # not media
            {"path": "run.exe", "cwd": str(folder)},  # a program
            {"path": "../outside.png", "cwd": str(folder)},  # climbs out
            {"path": "gone.png", "cwd": str(folder)},  # not there
            {"path": "https://example.test/a.png"},  # a web address
        ]
        for params in refused:
            res = client.get("/api/agent-chat/local-media", params=params)
            assert res.status_code == 404, params


def test_the_local_media_route_refuses_a_foreign_site(tmp_path: Path) -> None:
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "shot.png").write_bytes(PNG)

    with _client() as client:
        res = client.get(
            "/api/agent-chat/local-media",
            params={"path": "shot.png", "cwd": str(folder)},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        assert res.status_code == 404
        # A non-loopback Host is not the app's own window either.
        other = FastAPI()
        other.include_router(router)
        res = TestClient(other).get(
            "/api/agent-chat/local-media",
            params={"path": "shot.png", "cwd": str(folder)},
        )
        assert res.status_code == 404
