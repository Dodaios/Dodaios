"""A page that is exported as PDF or picture reaches no network, whatever its script tries."""

from __future__ import annotations

import socket
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.ui.web import artifact_share
from dodaios.ui.web.outputs_routes import router as outputs_router

SLUG = "mission_019ed2dfd0fab"
PAGE = "tasks/019edeadbeef/artifacts/files/index.html"


@pytest.fixture
def listeners() -> Iterator[tuple[int, int, list[str]]]:
    """A TCP and a UDP port on loopback that write down each time they are reached."""
    seen: list[str] = []
    stop = threading.Event()
    tcp = socket.create_server(("127.0.0.1", 0))
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(("127.0.0.1", 0))
    tcp.settimeout(0.2)
    udp.settimeout(0.2)

    def watch() -> None:
        while not stop.is_set():
            try:
                tcp.accept()[0].close()
                seen.append("tcp")
            except TimeoutError:  # nobody came, which is the point
                pass
            try:
                udp.recvfrom(2048)
                seen.append("udp")
            except TimeoutError:  # nobody came, which is the point
                pass

    thread = threading.Thread(target=watch)
    thread.start()
    yield tcp.getsockname()[1], udp.getsockname()[1], seen
    stop.set()
    thread.join()
    tcp.close()
    udp.close()


@pytest.mark.skipif(
    artifact_share.find_export_browser() is None, reason="no Chromium-family browser"
)
@pytest.mark.parametrize(
    "script",
    [
        "var l=document.createElement('link');l.rel='preconnect';"
        "l.href='https://127.0.0.1:@tcp@';document.head.append(l)",
        "var p=new RTCPeerConnection({iceServers:[{urls:'stun:127.0.0.1:@udp@'}]});"
        "p.createDataChannel('x');p.createOffer().then(o=>p.setLocalDescription(o))",
        "location='http://127.0.0.1:@tcp@/'",
    ],
    ids=["preconnect", "webrtc", "navigation"],
)
def test_an_exported_page_reaches_no_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    listeners: tuple[int, int, list[str]],
    script: str,
) -> None:
    monkeypatch.setattr(artifact_share, "share_folder", lambda: tmp_path / "share")
    tcp, udp, seen = listeners
    script = script.replace("@tcp@", str(tcp)).replace("@udp@", str(udp))
    page = tmp_path / "outputs" / SLUG / PAGE
    page.parent.mkdir(parents=True)
    page.write_text(
        f"<!doctype html><head></head><h1>Q3</h1><script>{script}</script>", encoding="utf-8"
    )
    app = FastAPI()
    app.include_router(outputs_router)
    app.state.outputs_root = tmp_path / "outputs"

    reply = TestClient(app).post(
        f"/api/outputs/{SLUG}/files/{PAGE}/share", json={"format": "png", "title": "Q3"}
    )

    assert reply.status_code == 200
    assert seen == []
