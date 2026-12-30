"""A real browser shows that a page of an agent or a look never leaves for a web address.

A link the reader clicks still opens, and a page in a tab stays an ordinary page.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler

import pytest
import uvicorn
import websockets
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from dodaios.core import config
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.ui.web import artifact_share, looks_routes, surface_security
from dodaios.ui.web.outputs_routes import router
from tests.fakes.loopback_http import LoopbackHTTPServer
from tests.unit.ui.web.test_outputs_routes import _make_deliverable

BROWSER = os.environ.get("JARVIS_BROWSER_TEST_EXECUTABLE") or shutil.which("chromium")
pytestmark = pytest.mark.skipif(not BROWSER, reason="requires Chromium")

LOOK = {
    "format": "dodaios-look/1", "id": "leaver", "name": "L", "author": "a",
    "version": "1.0.0", "license": "MIT", "preview": "preview.svg",
}  # fmt: skip
ESCAPES = {
    "script": "<script>location.href='http://outside.test:{tcp}/out?d=canary'</script>",
    "meta": '<meta http-equiv="refresh" content="0;url=http://outside.test:{tcp}/out">',
    "the way out for links, without a click": """<script>addEventListener("load",()=>{{
        const key=document.documentElement.innerHTML.match(/key=[\\w-]+/)[0];
        location.href="/api/outputs/leave?"+key+"&to=http://outside.test:{tcp}/out";}})</script>""",
}
LINKS = {
    "plain": '<a href="{to}" style="position:fixed;inset:0">Source</a>',
    "without a scheme": '<a href="//{to}" style="position:fixed;inset:0">Source</a>',
    "svg": '<svg style="position:fixed;inset:0"><a xlink:href="{to}"><rect width="99" height="99"/>'
    "</a></svg>",
    "shadow tree": """<div></div><script>document.querySelector("div").attachShadow({{mode:"open"}})
        .innerHTML='<a href="{to}" style="position:fixed;inset:0"><b>Source</b></a>'</script>""",
    "in a card that keeps its clicks": '<div onclick="event.stopPropagation()">'
    '<a href="{to}" style="position:fixed;inset:0">Source</a></div>',
}


@contextlib.contextmanager
def _shown(tmp_path, monkeypatch, shown: str, body: str):
    """The page in a browser; yields what other servers were asked for, and the profile."""
    left: list[str] = []
    served: list[str] = []

    class Outside(BaseHTTPRequestHandler):
        def do_GET(self):
            left.append(self.path)
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            """Keep the test output quiet."""

    outside = LoopbackHTTPServer(("127.0.0.1", 0), Outside)
    threading.Thread(target=outside.serve_forever, daemon=True).start()
    listening = socket.socket()
    listening.bind(("127.0.0.1", 0))
    port = listening.getsockname()[1]

    body = body.format(tcp=outside.server_address[1])
    page = f"<!doctype html><html><head><title>My report</title></head><body>{body}</body></html>"
    rel = _make_deliverable(tmp_path, "019ed2dfd0fab1234", "report.html", page)
    url = f"/api/outputs/mission_019ed2dfd0fab/files/{rel}/page?theme=dark"
    if shown == "look":
        monkeypatch.setattr(config, "DATA_DIR", tmp_path)
        pack = tmp_path / "looks" / "leaver"
        pack.mkdir(parents=True)
        (pack / "preview.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
        (pack / "look.json").write_text(json.dumps(LOOK), encoding="utf-8")
        (pack / "index.html").write_text(page, encoding="utf-8")
        url = "/looks-frame/leaver/index.html"
    app = FastAPI()
    app.include_router(router)
    app.include_router(looks_routes.frame_router)
    app.state.outputs_root = tmp_path

    @app.get("/shell")
    def shell():
        frame = f'<iframe sandbox="allow-scripts" src="{url}"></iframe>'
        opens = "if(e.data.type==='dodaios-open-link')location.href=e.data.href"  # as the app does
        return HTMLResponse(f"{frame}<script>addEventListener('message',e=>{{{opens}}})</script>")

    @app.middleware("http")
    async def note(request, call_next):
        if request.url.path == url.partition("?")[0]:
            served.append(request.url.path)
        return await call_next(request)

    monkeypatch.setattr(surface_security, "_BROWSER_LOGIN_REQUIRED", False)
    secured = surface_security.SurfaceSecurity(app)
    server = uvicorn.Server(uvicorn.Config(secured, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listening]}, daemon=True)
    thread.start()
    try:
        browser = subprocess.Popen(
            [BROWSER, "--headless", "--no-sandbox", "--no-proxy-server", "--disable-gpu",
             "--remote-debugging-port=0", f"--user-data-dir={tmp_path / 'profile'}",
             "--host-resolver-rules=MAP outside.test 127.0.0.1",
             f"http://127.0.0.1:{port}{url if shown == 'artifact in a tab' else '/shell'}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        end = time.monotonic() + 30
        while not served and time.monotonic() < end:
            time.sleep(0.1)
        yield left, tmp_path / "profile"
        browser.terminate()
        browser.wait(20)
    finally:
        server.should_exit = True
        thread.join(5)
        outside.shutdown()
        outside.server_close()
    assert served, "the browser never loaded the page"


@pytest.mark.parametrize("shown", ["artifact in the app", "artifact in a tab", "look"])
@pytest.mark.parametrize("way", ESCAPES)
def test_the_page_reaches_no_other_server(tmp_path, monkeypatch, way, shown):
    with _shown(tmp_path, monkeypatch, shown, ESCAPES[way]) as (left, _profile):
        end = time.monotonic() + 3
        while not left and time.monotonic() < end:
            time.sleep(0.1)
    assert left == []


@pytest.mark.parametrize("shown", ["artifact in a tab", "look"])
def test_a_page_opens_no_webrtc_connection(tmp_path, monkeypatch, shown):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as stun:
        stun.bind(("127.0.0.1", 0))
        stun.settimeout(3)
        script = """<script>
            const pc=new RTCPeerConnection({{iceServers:[{{urls:"stun:127.0.0.1:%d"}}]}});
            pc.createDataChannel("x");pc.createOffer().then(o=>pc.setLocalDescription(o))</script>"""
        page = script % stun.getsockname()[1]
        with _shown(tmp_path, monkeypatch, shown, page):
            with pytest.raises(TimeoutError):
                stun.recv(2048)


@contextlib.asynccontextmanager
async def _tab(profile):
    """DevTools of the tab the browser opened."""
    end = time.monotonic() + 20
    port = await asyncio.to_thread(artifact_share._devtools_port, profile, end)
    address = await asyncio.to_thread(artifact_share._page_socket_url, port, end)
    async with websockets.connect(address) as connection:
        cdp = artifact_share._Cdp(connection)
        pump = asyncio.ensure_future(cdp.pump())
        yield cdp
        pump.cancel()


async def _click_once(cdp, button, modifiers=0) -> None:
    click = {"x": 60, "y": 60, "button": button, "modifiers": modifiers, "clickCount": 1}
    for kind in ("mousePressed", "mouseReleased"):
        await cdp.call("Input.dispatchMouseEvent", {"type": kind, **click})
    await asyncio.sleep(1)


async def _click(profile, left, button, modifiers=0) -> int:
    """Click into the page until its link was opened; how many tabs there are then."""
    end = time.monotonic() + 20
    async with _tab(profile) as cdp:
        while not left and time.monotonic() < end:
            await _click_once(cdp, button, modifiers)
        found = await cdp.call("Target.getTargets", {})
    return sum(target["type"] == "page" for target in found["targetInfos"])


@pytest.mark.parametrize("shown", ["artifact in the app", "artifact in a tab"])
@pytest.mark.parametrize(("kind", "button"), [*((k, "left") for k in LINKS), ("plain", "middle")])
def test_a_link_without_the_page_kit_goes_to_its_address(
    tmp_path, monkeypatch, kind, button, shown
):
    to = ("" if kind == "without a scheme" else "http://") + "outside.test:{tcp}/link"
    link = LINKS[kind].replace("{to}", to)
    with _shown(tmp_path, monkeypatch, shown, link) as (left, profile):
        asyncio.run(_click(profile, left, button))
    assert left[0] == "/link"


CTRL, SHIFT = 2, 8  # as DevTools counts them


@pytest.mark.parametrize(
    ("button", "modifiers"), [("left", CTRL), ("left", SHIFT), ("middle", 0)],
    ids=["ctrl", "shift", "middle button"],
)  # fmt: skip
def test_a_click_for_a_new_tab_is_opened_by_the_app_alone(
    tmp_path, monkeypatch, button, modifiers
):
    link = LINKS["plain"].replace("{to}", "http://outside.test:{tcp}/link")
    with _shown(tmp_path, monkeypatch, "artifact in the app", link) as (left, profile):
        tabs = asyncio.run(_click(profile, left, button, modifiers))
    assert left == ["/link"]
    assert tabs == 1  # the browser opened none of its own beside it


async def _is_there(cdp) -> bool:
    """Whether the page still sends its messages."""
    heard = """new Promise(done=>{addEventListener("message",e=>e.data==="here"&&done(true));
        setTimeout(done,2000,false)})"""
    try:
        answer = await cdp.call("Runtime.evaluate", {"expression": heard, "awaitPromise": True})
    except artifact_share.ShareExportError:  # the browser is between two pages
        return False
    return answer["result"].get("value") is True


async def _outlives_a_click(profile) -> bool:
    end = time.monotonic() + 20
    async with _tab(profile) as cdp:
        while not await _is_there(cdp):
            assert time.monotonic() < end, "the page never ran"
        await _click_once(cdp, "left")
        return await _is_there(cdp)


@pytest.mark.parametrize("shown", ["artifact in the app", "artifact in a tab"])
@pytest.mark.parametrize("address", ["mailto:anna@example.org", "tel:+4930123"])
def test_a_page_outlives_a_click_on_a_mail_address_or_phone_number(
    tmp_path, monkeypatch, address, shown
):
    contact = LINKS["plain"].replace("{to}", address)
    alive = """<script>setInterval(()=>parent.postMessage("here","*"),100)</script>"""
    with _shown(tmp_path, monkeypatch, shown, contact + alive) as (_left, profile):
        assert asyncio.run(_outlives_a_click(profile))


async def _read(profile) -> tuple[float, str, bytes]:
    """How far the Page Down key scrolls the page, its last element, and its printout."""
    scrolled, end = 0, time.monotonic() + 10
    async with _tab(profile) as cdp:
        while not scrolled and time.monotonic() < end:
            press = {"type": "rawKeyDown", "key": "PageDown", "windowsVirtualKeyCode": 34}
            await cdp.call("Input.dispatchKeyEvent", press)
            await asyncio.sleep(0.5)
            answer = await cdp.call("Runtime.evaluate", {"expression": "scrollY"})
            scrolled = answer["result"]["value"]
        last = await cdp.call(
            "Runtime.evaluate", {"expression": "document.body.lastElementChild.localName"}
        )
        printed = await cdp.call("Page.printToPDF", {})
    return scrolled, last["result"]["value"], base64.b64decode(printed["data"])


def test_a_page_in_a_tab_keeps_its_keys_its_elements_and_its_printout(tmp_path, monkeypatch):
    page = "<p style='height:5000px'>Long</p>"
    with _shown(tmp_path, monkeypatch, "artifact in a tab", page) as (_left, profile):
        scrolled, last, pdf = asyncio.run(_read(profile))
    assert scrolled > 0
    assert last == "p"
    assert len(re.findall(rb"/Type /Page\b", pdf)) > 3
