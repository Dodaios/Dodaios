"""Live end-to-end verification of the Dodaios Electron desktop shell.

Spawns the real Electron 45 binary (`BaseWindow` + `WebContentsView`) against
an in-process loopback HTTP test page and verifies:
  - Authenticated loopback control server handshake and window controls
  - Native multi-tab `WebContentsView` creation, bounds, navigation, and snapshots
  - Clean Chrome user-agent (no `Electron/` leak)
  - Real mouse-drag text selection (`window.getSelection().toString()`)
  - Real `mousedown` / `mouseup` / `click` button interactions & `<input>` typing
  - Strict CDP target isolation between browser surfaces and the host Dodaios UI

Skipped automatically on CI runners without an Electron binary or display.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import os
import secrets
import socketserver
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from dodaios.ui.electron_host import ElectronDesktopHost, ElectronLaunchConfig
from dodaios.ui.electron_runtime import find_electron_executable

_HOST_HTML = """<!doctype html>
<html><head><title>Dodaios Host UI</title></head>
<body><div id="root">Host Shell</div></body></html>
"""

_TEST_PAGE_HTML = """<!doctype html>
<html>
<head>
  <title>Dodaios Browser E2E</title>
  <style>
    body { margin: 24px; font: 20px/1.6 sans-serif; background: #fff; color: #111; }
    #sel-target { display: inline-block; padding: 4px; user-select: text; }
    #action-btn { margin-top: 16px; padding: 8px 16px; font-size: 16px; }
    #text-input { margin-top: 16px; padding: 6px; font-size: 16px; width: 260px; }
  </style>
</head>
<body>
  <p id="sel-target">Dodaios Native Browser Selection Test</p>
  <div>
    <button id="action-btn" type="button">Press Me</button>
    <span id="btn-events"></span>
  </div>
  <div>
    <input id="text-input" type="text" value="" />
  </div>
  <script>
    const log = [];
    const btn = document.getElementById("action-btn");
    const out = document.getElementById("btn-events");
    for (const ev of ["mousedown", "mouseup", "click"]) {
      btn.addEventListener(ev, () => {
        log.push(ev);
        out.textContent = log.join(",");
      });
    }
    window.__btnEvents = log;
  </script>
</body>
</html>
"""

_PAGE2_HTML = """<!doctype html>
<html><head><title>Dodaios Page Two</title></head>
<body><h1 id="p2">Second Page Loaded</h1></body></html>
"""


class _TestHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/host"):
            body = _HOST_HTML
        elif self.path.startswith("/page2"):
            body = _PAGE2_HTML
        else:
            body = _TEST_PAGE_HTML
        encoded = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


class _ThreadingServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _has_display_and_electron() -> bool:
    if find_electron_executable() is None:
        return False
    has_disp = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return sys.platform != "linux" or has_disp


async def _cdp_call(ws: object, call_id: int, method: str, params: dict | None = None) -> dict:
    payload = json.dumps({"id": call_id, "method": method, "params": params or {}})
    await ws.send(payload)  # type: ignore[attr-defined]
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=10.0)  # type: ignore[attr-defined]
        msg = json.loads(raw)
        if msg.get("id") == call_id:
            if "error" in msg:
                raise AssertionError(f"CDP {method} failed: {msg['error']}")
            return dict(msg.get("result") or {})


async def _cdp_eval(ws: object, cid: list[int], expression: str) -> object:
    call_id = cid[0]
    cid[0] += 1
    res = await _cdp_call(
        ws, call_id, "Runtime.evaluate", {"expression": expression, "returnByValue": True}
    )
    return res.get("result", {}).get("value")


async def _cdp_mouse(ws: object, cid: list[int], **params: object) -> None:
    call_id = cid[0]
    cid[0] += 1
    await _cdp_call(ws, call_id, "Input.dispatchMouseEvent", dict(params))


@pytest.mark.skipif(
    not _has_display_and_electron(),
    reason="Requires installed Electron runtime and active display (e.g. xvfb-run)",
)
@pytest.mark.asyncio
async def test_live_electron_shell_selection_controls_and_cdp_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import websockets

    if sys.platform == "linux":
        monkeypatch.setenv("DODAIOS_ELECTRON_NO_SANDBOX", "1")

    server = _ThreadingServer(("127.0.0.1", 0), _TestHandler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    host = ElectronDesktopHost(
        ElectronLaunchConfig(
            app_url=f"http://127.0.0.1:{port}/host",
            window_title="Dodaios E2E",
            theme_background="#111111",
            session_token=secrets.token_hex(12),
            broker_token=secrets.token_hex(12),
            user_data_dir=tmp_path / "electron-profile",
            frameless=False,
            allow_cdp=True,
        )
    )
    try:
        host.start(timeout_s=25.0)
        assert host.is_running
        assert host.control_url.startswith("http://127.0.0.1:")
        assert host.cdp_url.startswith("http://127.0.0.1:")

        # 1. Verify window chrome, zoom, detached tool windows
        chrome = host.window_chrome_snapshot()
        assert chrome["ok"] is True
        assert chrome["shell"] == "electron"
        assert host.set_window_zoom(1.0)["ok"] is True

        det = host.open_detached_window(
            "appshot-editor", title="Dodaios — Editor", url_path="/host"
        )
        assert det["ok"] is True
        assert "appshot-editor" in host.detached_views_snapshot()
        assert host.close_detached_window("appshot-editor")["ok"] is True

        # 2. Ensure a native WebContentsView browser surface on the test page
        page1_url = f"http://127.0.0.1:{port}/page1"
        ensured = host.ensure_browser_surface("ide-browser", url=page1_url)
        assert ensured["ok"] is True

        bounds_res = host._rpc(
            "POST",
            "/browser/bounds",
            {
                "surface_id": "ide-browser",
                "bounds": {"x": 20, "y": 40, "width": 960, "height": 640},
                "visible": True,
                "occluded": False,
            },
        )
        assert bounds_res.get("ok") is True

        target_info: dict = {}
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            target_info = host.browser_cdp_target("ide-browser")
            if target_info.get("ok") and target_info.get("cdpTargetId"):
                break
            await asyncio.sleep(0.2)

        assert target_info.get("ok") is True
        surface_target_id = str(target_info["cdpTargetId"])
        assert surface_target_id

        # 3. Verify strict CDP target isolation against /json/list
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{host.cdp_url}/json/list")
            resp.raise_for_status()
            targets = resp.json()
        surface_target = next((t for t in targets if t.get("id") == surface_target_id), None)
        host_targets = [t for t in targets if "/host" in str(t.get("url") or "")]
        assert surface_target is not None, f"Missing surface target {surface_target_id}"
        assert all(t["id"] != surface_target_id for t in host_targets)

        ws_url = str(surface_target["webSocketDebuggerUrl"])
        async with websockets.connect(ws_url, max_size=8 * 1024 * 1024) as ws:
            cid = [1]
            await _cdp_call(ws, cid[0], "Runtime.enable")
            cid[0] += 1

            for _ in range(40):
                ready = await _cdp_eval(
                    ws, cid, "Boolean(document.getElementById('sel-target'))"
                )
                if ready is True:
                    break
                await asyncio.sleep(0.1)

            # 4. Verify sanitized Chrome User-Agent (no Electron/ token)
            ua = str(await _cdp_eval(ws, cid, "navigator.userAgent"))
            assert "Chrome/" in ua
            assert "Electron/" not in ua

            # 5. Focus WebContentsView and perform real mouse-drag text selection
            host._rpc("POST", "/browser/action", {"surface_id": "ide-browser", "op": "focus"})
            await asyncio.sleep(0.15)
            rect = await _cdp_eval(
                ws,
                cid,
                "(() => { const r = document.getElementById('sel-target')"
                ".getBoundingClientRect();"
                " return { left: r.left, right: r.right, y: r.top + r.height / 2 }; })()",
            )
            assert isinstance(rect, dict)
            start_x = float(rect["left"]) + 4.0
            end_x = float(rect["right"]) - 4.0
            mid_x = (start_x + end_x) / 2.0
            row_y = float(rect["y"])
            await _cdp_mouse(
                ws, cid, type="mouseMoved", x=start_x, y=row_y, button="none", buttons=0
            )
            await _cdp_mouse(
                ws,
                cid,
                type="mousePressed",
                x=start_x,
                y=row_y,
                button="left",
                buttons=1,
                clickCount=1,
            )
            for drag_x in (mid_x, end_x):
                await _cdp_mouse(
                    ws, cid, type="mouseMoved", x=drag_x, y=row_y, button="left", buttons=1
                )
            await _cdp_mouse(
                ws,
                cid,
                type="mouseReleased",
                x=end_x,
                y=row_y,
                button="left",
                buttons=0,
                clickCount=1,
            )
            sel = await _cdp_eval(ws, cid, "window.getSelection().toString()")
            selected_text = str(sel).strip()
            assert "Dodaios" in selected_text and "Selection" in selected_text

            # 6. Real mousedown -> mouseup -> click button interaction
            btn = await _cdp_eval(
                ws,
                cid,
                "(() => { const r = document.getElementById('action-btn')"
                ".getBoundingClientRect();"
                " return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()",
            )
            assert isinstance(btn, dict)
            bx, by = float(btn["x"]), float(btn["y"])
            await _cdp_mouse(ws, cid, type="mousePressed", x=bx, y=by, button="left", clickCount=1)
            await _cdp_mouse(ws, cid, type="mouseReleased", x=bx, y=by, button="left", clickCount=1)
            btn_events = await _cdp_eval(
                ws, cid, "document.getElementById('btn-events').textContent"
            )
            assert btn_events == "mousedown,mouseup,click"

            # 7. Real text input focus + typing
            focused = await _cdp_eval(
                ws, cid, "(() => { document.getElementById('text-input').focus(); return true; })()"
            )
            assert focused is True
            call_id = cid[0]
            cid[0] += 1
            await _cdp_call(ws, call_id, "Input.insertText", {"text": "Hello Dodaios"})
            val = await _cdp_eval(ws, cid, "document.getElementById('text-input').value")
            assert val == "Hello Dodaios"

        # 8. Verify per-tab zoom, occlusion PNG snapshot, and multi-tab lifecycle
        zoom_res = host._rpc(
            "POST",
            "/browser/action",
            {"surface_id": "ide-browser", "op": "zoom", "args": {"factor": 1.25}},
        )
        assert zoom_res.get("ok") is True and zoom_res.get("zoomFactor") == 1.25

        snap_res = host._rpc("POST", "/browser/snapshot", {"surface_id": "ide-browser"})
        assert snap_res.get("ok") is True
        assert str(snap_res.get("dataUrl") or "").startswith("data:image/png;base64,")

        tab2 = host._rpc(
            "POST",
            "/browser/new-tab",
            {"surface_id": "ide-browser", "url": f"http://127.0.0.1:{port}/page2"},
        )
        assert tab2.get("ok") is True
        assert len(tab2["state"]["tabs"]) == 2
        tab1_id = tab2["state"]["tabs"][0]["id"]
        tab2_id = tab2["tabId"]
        switched = host._rpc(
            "POST", "/browser/switch-tab", {"surface_id": "ide-browser", "tab_id": tab1_id}
        )
        assert switched.get("ok") is True and switched["state"]["activeTabId"] == tab1_id
        closed = host._rpc(
            "POST", "/browser/close-tab", {"surface_id": "ide-browser", "tab_id": tab2_id}
        )
        assert closed.get("ok") is True and len(closed["state"]["tabs"]) == 1

        surfaces = host.list_browser_surfaces()
        assert any(s.get("surfaceId") == "ide-browser" for s in surfaces)

        # 9. Reloading the main window immediately hides native browser surfaces
        #    while preserving their tabs so they never linger over loading screens.
        reload_res = host.reload_windows()
        assert reload_res.get("ok") is True
        reloaded_surfaces = host.list_browser_surfaces()
        ide_surface = next(
            (s for s in reloaded_surfaces if s.get("surfaceId") == "ide-browser"), None
        )
        assert ide_surface is not None
        assert ide_surface.get("visible") is False
        assert len(ide_surface.get("tabs") or []) == 1

        # 10. A renderer-initiated location.reload() (not via /window/reload)
        #     also triggers did-start-navigation and hides the native view.
        host_target: dict | None = None
        deadline = time.monotonic() + 5.0
        async with httpx.AsyncClient(timeout=5.0) as client:
            while time.monotonic() < deadline:
                resp = await client.get(f"{host.cdp_url}/json/list")
                resp.raise_for_status()
                host_target = next(
                    (
                        t
                        for t in resp.json()
                        if t.get("type") == "page" and "/host" in str(t.get("url") or "")
                    ),
                    None,
                )
                if host_target is not None:
                    break
                await asyncio.sleep(0.1)
        assert host_target is not None
        assert (
            host._rpc(
                "POST",
                "/browser/bounds",
                {
                    "surface_id": "ide-browser",
                    "bounds": {"x": 20, "y": 40, "width": 960, "height": 640},
                    "visible": True,
                    "occluded": False,
                },
            ).get("ok")
            is True
        )
        async with websockets.connect(
            str(host_target["webSocketDebuggerUrl"]), max_size=4 * 1024 * 1024
        ) as host_ws:
            await _cdp_call(host_ws, 1, "Runtime.evaluate", {"expression": "location.reload()"})
        hidden_after_js_reload = False
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = next(
                (
                    s
                    for s in host.list_browser_surfaces()
                    if s.get("surfaceId") == "ide-browser"
                ),
                None,
            )
            if cur is not None and cur.get("visible") is False:
                hidden_after_js_reload = True
                break
            await asyncio.sleep(0.1)
        assert hidden_after_js_reload is True
    finally:
        host.shutdown()
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(
    sys.platform != "win32" or not _has_display_and_electron(),
    reason="Windows-only live Win32 AppUserModelID verification against Electron",
)
def test_live_electron_shell_stamps_windows_app_user_model_id(tmp_path: Path) -> None:
    """Prove main + detached Electron windows carry the configured AUMID & relaunch info."""
    import ctypes
    from ctypes import wintypes

    pywintypes = pytest.importorskip("pywintypes")
    propsys_mod = pytest.importorskip("win32com.propsys.propsys")

    from dodaios.ui.icon_utils import project_icon_path

    ico = project_icon_path()
    assert ico.is_file()
    test_aumid = "PersonalJarvis.PersonalJarvis.E2EProbe"
    test_cmd = f'"{sys.executable}" -m dodaios.ui.web.launcher'
    test_name = "Dodaios E2E"

    server = _ThreadingServer(("127.0.0.1", 0), _TestHandler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    host = ElectronDesktopHost(
        ElectronLaunchConfig(
            app_url=f"http://127.0.0.1:{port}/host",
            window_title=test_name,
            theme_background="#111111",
            session_token=secrets.token_hex(12),
            broker_token=secrets.token_hex(12),
            user_data_dir=tmp_path / "electron-profile-aumid",
            icon_path=ico,
            frameless=False,
            allow_cdp=False,
            app_name=test_name,
            app_user_model_id=test_aumid,
            relaunch_command=test_cmd,
            relaunch_display_name=test_name,
        )
    )
    try:
        host.start(timeout_s=25.0)
        assert host._proc is not None
        electron_pid = host._proc.pid

        det = host.open_detached_window(
            "appshot-editor", title="Dodaios E2E — Detached", url_path="/host"
        )
        assert det["ok"] is True

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _visible_hwnds_for_pid(target_pid: int) -> list[int]:
            found: list[int] = []

            def _cb(hwnd: int, _lparam: int) -> bool:
                if not user32.IsWindowVisible(hwnd):
                    return True
                wp = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wp))
                if wp.value == target_pid:
                    found.append(int(hwnd))
                return True

            user32.EnumWindows(enum_proc(_cb), 0)
            return found

        hwnds: list[int] = []
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            hwnds = _visible_hwnds_for_pid(electron_pid)
            if len(hwnds) >= 2:
                break
            time.sleep(0.1)
        assert len(hwnds) >= 2, f"Expected main + detached Electron HWNDs, found {hwnds}"

        fmtid = pywintypes.IID("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}")
        for hwnd in hwnds:
            store = propsys_mod.SHGetPropertyStoreForWindow(
                hwnd, propsys_mod.IID_IPropertyStore
            )
            assert store.GetValue((fmtid, 5)).GetValue() == test_aumid
            assert store.GetValue((fmtid, 2)).GetValue() == test_cmd
            assert store.GetValue((fmtid, 4)).GetValue() == test_name
            assert store.GetValue((fmtid, 3)).GetValue() == f"{ico},0"
    finally:
        host.shutdown()
        server.shutdown()
        server.server_close()
