"""REST routes of the IDE browser panel: honest answers without a desktop shell."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.ui import browser_embed
from dodaios.ui.web.ide_browser_routes import router


class FakeEmbed:
    def __init__(self, supported: bool = True) -> None:
        self._supported = supported
        self.calls: list[tuple[str, Any]] = []

    def supported(self) -> bool:
        return self._supported

    def status(self) -> dict[str, Any]:
        return {"available": self._supported, "state": "idle", "reason": "",
                "browser": "", "profile": "", "visible": False}

    def launch(self, browser: str, profile: str, url: str | None, host: int) -> dict[str, Any]:
        self.calls.append(("launch", (browser, profile, url, host)))
        return {**self.status(), "ok": True, "state": "embedded"}

    def place(self, owner: str, host: int, rect: Any, dpr: float, visible: bool) -> dict[str, Any]:
        self.calls.append(("place", (owner, host, rect, dpr, visible)))
        return {**self.status(), "ok": True}

    def open_tab(self, url: str) -> dict[str, Any]:
        self.calls.append(("open_tab", url))
        return {**self.status(), "ok": True, "state": "embedded"}

    def release(self, *, close: bool, focus: bool = False) -> dict[str, Any]:
        self.calls.append(("release", (close, focus)))
        return {**self.status(), "ok": True}


def _client(desktop: Any, embed: FakeEmbed, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(browser_embed, "get_embed", lambda: embed)
    app = FastAPI()
    app.include_router(router)
    app.state.desktop_app = desktop
    return TestClient(app)


def _desktop(hwnd: int | None = 4242) -> SimpleNamespace:
    seen: list[str | None] = []

    def host(view: str | None) -> int | None:
        seen.append(view)
        return hwnd

    return SimpleNamespace(browser_panel_host=host, seen=seen)


def test_status_without_a_desktop_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(None, FakeEmbed(), monkeypatch)
    body = client.get("/api/ide-browser/status").json()
    assert body["available"] is False
    assert body["reason"] == "no_desktop_shell"


def test_status_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(_desktop(), FakeEmbed(supported=False), monkeypatch)
    body = client.get("/api/ide-browser/status").json()
    assert body == {**body, "available": False, "reason": "unsupported_platform"}


def test_status_without_a_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dodaios.ui.browser_profiles.installed_browsers", lambda: [])
    client = _client(_desktop(), FakeEmbed(), monkeypatch)
    assert client.get("/api/ide-browser/status").json()["reason"] == "no_browser"


def test_status_lists_browsers(monkeypatch: pytest.MonkeyPatch) -> None:
    browsers = [{"id": "chrome", "label": "Google Chrome", "profiles": [], "last_used": None}]
    monkeypatch.setattr("dodaios.ui.browser_profiles.installed_browsers", lambda: browsers)
    client = _client(_desktop(), FakeEmbed(), monkeypatch)
    body = client.get("/api/ide-browser/status").json()
    assert body["available"] is True
    assert body["browsers"] == browsers


def test_launch_targets_the_window_of_the_view(monkeypatch: pytest.MonkeyPatch) -> None:
    desktop, embed = _desktop(), FakeEmbed()
    client = _client(desktop, embed, monkeypatch)
    body = client.post("/api/ide-browser/launch", json={
        "browser": "chrome", "profile": "Profile 3",
        "url": "https://github.com/", "view": "agentic-ide",
    }).json()
    assert body["ok"] is True
    assert desktop.seen == ["agentic-ide"]
    assert embed.calls == [("launch", ("chrome", "Profile 3", "https://github.com/", 4242))]


def test_launch_without_a_window(monkeypatch: pytest.MonkeyPatch) -> None:
    embed = FakeEmbed()
    client = _client(_desktop(hwnd=None), embed, monkeypatch)
    payload = {"browser": "chrome", "profile": "Default"}
    body = client.post("/api/ide-browser/launch", json=payload).json()
    assert body["ok"] is False
    assert embed.calls == []


def test_place_passes_the_rectangle(monkeypatch: pytest.MonkeyPatch) -> None:
    desktop, embed = _desktop(), FakeEmbed()
    client = _client(desktop, embed, monkeypatch)
    client.post("/api/ide-browser/place", json={
        "owner": "panel-1", "visible": True, "dpr": 1.5,
        "rect": {"x": 10, "y": 20, "width": 300, "height": 400},
    })
    assert embed.calls == [("place", (
        "panel-1", 4242, {"x": 10.0, "y": 20.0, "width": 300.0, "height": 400.0}, 1.5, True,
    ))]
    assert desktop.seen == [None]


def test_place_has_threads_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """A hide sent while another section loads must not queue behind its work."""
    embed, threads = FakeEmbed(), []
    record = embed.place

    def place(*args: Any) -> dict[str, Any]:
        threads.append(threading.current_thread().name)
        return record(*args)

    embed.place = place  # type: ignore[method-assign]
    client = _client(_desktop(), embed, monkeypatch)
    client.post("/api/ide-browser/place", json={"owner": "p", "visible": False})
    assert len(threads) == 1 and threads[0].startswith("ide-browser-place")


def test_place_without_a_window(monkeypatch: pytest.MonkeyPatch) -> None:
    embed = FakeEmbed()
    client = _client(_desktop(hwnd=None), embed, monkeypatch)
    body = client.post("/api/ide-browser/place", json={"owner": "p", "visible": False}).json()
    assert body["reason"] == "no_desktop_shell"
    assert embed.calls == []


def test_place_rejects_a_bad_ratio(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(_desktop(), FakeEmbed(), monkeypatch)
    response = client.post("/api/ide-browser/place", json={"owner": "p", "visible": True, "dpr": 0})
    assert response.status_code == 422


@pytest.mark.parametrize(("close", "focus"), [(True, False), (False, True)])
def test_release(monkeypatch: pytest.MonkeyPatch, close: bool, focus: bool) -> None:
    embed = FakeEmbed()
    client = _client(_desktop(), embed, monkeypatch)
    client.post("/api/ide-browser/release", json={"close": close})
    assert embed.calls == [("release", (close, focus))]


def test_embed_refuses_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_embed, "_is_windows", lambda: False)
    embed = browser_embed.ChromeEmbed()
    result = embed.launch("chrome", "Default", None, 1)
    assert result["ok"] is False
    assert result["reason"] == "unsupported"
    assert embed.place("p", 1, None, 1.0, True)["ok"] is False


def test_embed_rejects_bad_input_before_starting_anything(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_embed, "_is_windows", lambda: True)
    # A browser that never ran lists no profiles: only its Default may open.
    monkeypatch.setattr(browser_embed, "read_profiles", lambda _user_data: ([], None))
    embed = browser_embed.ChromeEmbed()
    assert embed.launch("netscape", "Default", None, 1)["reason"] == "unknown_browser"
    assert embed.launch("chrome", "Profile 5", None, 1)["reason"] == "bad_profile"
    assert embed.launch("chrome", "--user-data-dir=x", None, 1)["reason"] == "bad_profile"
    monkeypatch.setattr(browser_embed, "read_profiles", lambda _dir: ([], None))
    # Without a profile list only the default profile may be opened.
    assert embed.launch("chrome", "Profile 5", None, 1)["reason"] == "bad_profile"
    monkeypatch.setattr(browser_embed, "find_browser_exe", lambda spec: None)
    assert embed.launch("chrome", "Default", None, 1)["reason"] == "browser_missing"
    assert embed._thread is None


def test_embed_refuses_to_launch_after_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_embed, "_is_windows", lambda: True)
    monkeypatch.setattr(browser_embed, "read_profiles", lambda _dir: ([], None))
    monkeypatch.setattr(browser_embed, "find_browser_exe", lambda spec: "chrome.exe")
    embed = browser_embed.ChromeEmbed()
    embed.shutdown()
    assert embed.launch("chrome", "Default", None, 1)["reason"] == "shutting_down"
    assert embed._thread is None


def test_open_hands_the_link_to_the_embed(monkeypatch: pytest.MonkeyPatch) -> None:
    embed = FakeEmbed()
    client = _client(_desktop(), embed, monkeypatch)
    url = "https://github.com/o/r/tree/main"
    body = client.post("/api/ide-browser/open", json={"url": url}).json()
    assert body["ok"] is True
    assert embed.calls == [("open_tab", url)]


def test_open_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(_desktop(), FakeEmbed(supported=False), monkeypatch)
    body = client.post("/api/ide-browser/open", json={"url": "https://example.com"}).json()
    assert body["ok"] is False


def test_embed_open_tab_refuses_without_a_shown_window(monkeypatch: pytest.MonkeyPatch) -> None:
    embed = browser_embed.ChromeEmbed()
    monkeypatch.setattr(embed, "supported", lambda: True)
    started: list[Any] = []
    monkeypatch.setattr(embed, "_start_browser", lambda *a, **k: started.append(a) or True)
    assert embed.open_tab("javascript:alert(1)")["reason"] == "bad_url"
    assert embed.open_tab("https://example.com")["reason"] == "not_embedded"
    assert embed.status()["state"] == "idle"
    assert started == []


class _FakeUser32:
    """Records window calls; the window refuses to close unless told otherwise."""

    def __init__(self, closes: bool) -> None:
        self.closes = closes
        self.alive = True
        self.calls: list[tuple[str, int]] = []

    def IsWindow(self, _hwnd: int) -> bool:  # noqa: N802 - Win32 name
        return self.alive

    def IsHungAppWindow(self, _hwnd: int) -> bool:  # noqa: N802 - Win32 name
        return False

    def PostMessageW(self, _hwnd: int, msg: int, *_: int) -> bool:  # noqa: N802 - Win32 name
        self.calls.append(("post", msg))
        if self.closes:
            self.alive = False
        return True

    def ShowWindow(self, _hwnd: int, cmd: int) -> bool:  # noqa: N802 - Win32 name
        self.calls.append(("show", cmd))
        return True

    def SetWindowRgn(self, *_: object) -> int:  # noqa: N802 - Win32 name
        return 1


@pytest.mark.parametrize("closes", [True, False])
def test_closing_a_window_that_refuses_shows_it_again(
    monkeypatch: pytest.MonkeyPatch, closes: bool,
) -> None:
    """A page that asks "Leave site?" must not leave the user's window hidden for good."""
    from types import SimpleNamespace

    from dodaios.ui import browser_embed

    monkeypatch.setattr(browser_embed, "CLOSE_GRACE_S", 0.05)
    embed = browser_embed.ChromeEmbed()
    user32 = _FakeUser32(closes)
    embed._api = SimpleNamespace(user32=user32)  # type: ignore[assignment]
    embed._chrome = 4242
    monkeypatch.setattr(embed, "_forget", lambda: None)

    embed._give_back(close=True, focus=False)

    assert ("post", browser_embed.WM_CLOSE) in user32.calls
    assert (("show", browser_embed.SW_SHOWNA) in user32.calls) is not closes


# --- frame check: may the built-in page view show a page? ---------------------


@pytest.mark.parametrize(("xfo", "policies", "refused"), [
    (None, [], False),
    ("DENY", [], True),
    ("SAMEORIGIN", [], True),
    ("ALLOW-FROM https://example.com", [], True),
    ("bogus", [], False),
    (None, ["default-src 'none'; frame-ancestors 'self'"], True),
    (None, ["frame-ancestors 'none'"], True),
    (None, ["frame-ancestors https://a.example https://b.example"], True),
    (None, ["frame-ancestors *"], False),
    (None, ["script-src 'self'"], False),
    # frame-ancestors wins over X-Frame-Options, as in browsers.
    ("DENY", ["frame-ancestors *"], False),
    # Every policy applies: one refusing is enough.
    (None, ["frame-ancestors *", "frame-ancestors 'self'"], True),
])
def test_framing_refused(xfo: str | None, policies: list[str], refused: bool) -> None:
    from dodaios.ui.web.ide_browser_routes import framing_refused

    assert framing_refused(xfo, policies) is refused


def _frame_client(
    monkeypatch: pytest.MonkeyPatch, handler: Any, *, guard: bool = False
) -> TestClient:
    import httpx

    if not guard:
        # The sample hosts do not resolve; the guard has tests of its own below.
        async def public(request: Any, schemes: Any) -> None:
            return None

        monkeypatch.setattr("dodaios.core.http_guard._check_public_request", public)
    real = httpx.AsyncClient

    def fake(*args: Any, **kwargs: Any) -> Any:
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr("dodaios.ui.web.ide_browser_routes.httpx.AsyncClient", fake)
    return _client(None, FakeEmbed(supported=False), monkeypatch)


def test_frame_check_reports_a_refusing_site(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "github.example":
            return httpx.Response(301, headers={"location": "https://www.github.example/"})
        return httpx.Response(200, headers={"x-frame-options": "deny"}, text="<html></html>")

    client = _frame_client(monkeypatch, handler)
    body = client.post("/api/ide-browser/frame-check", json={"url": "https://github.example/"}).json()
    assert body == {"ok": True, "frameable": False, "reason": "refused"}


def test_frame_check_lets_a_plain_page_through(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    client = _frame_client(monkeypatch, lambda request: httpx.Response(200, text="ok"))
    body = client.post("/api/ide-browser/frame-check", json={"url": "https://example.com/"}).json()
    assert body == {"ok": True, "frameable": True, "reason": ""}


def test_frame_check_reports_an_address_without_an_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("name not found", request=request)

    client = _frame_client(monkeypatch, handler)
    body = client.post("/api/ide-browser/frame-check", json={"url": "https://github/"}).json()
    assert body == {"ok": True, "frameable": False, "reason": "unreachable"}


def test_frame_check_asks_only_web_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200)

    client = _frame_client(monkeypatch, handler)
    body = client.post("/api/ide-browser/frame-check", json={"url": "file:///etc/passwd"}).json()
    assert body["reason"] == "bad_url"
    assert asked == []


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:47821/api/health", "http://169.254.169.254/latest/meta-data/"]
)
def test_frame_check_never_asks_a_private_address(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    import httpx

    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200)

    client = _frame_client(monkeypatch, handler, guard=True)
    body = client.post("/api/ide-browser/frame-check", json={"url": url}).json()
    assert body == {"ok": False, "frameable": True, "reason": "not_public"}
    assert asked == []


def test_frame_check_never_follows_a_redirect_to_a_private_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://10.0.0.1/admin"})

    async def resolve(self: Any, host: str, port: int, **kwargs: Any) -> list[Any]:
        return [(None, None, None, "", ("93.184.215.14", port))]

    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", resolve)
    client = _frame_client(monkeypatch, handler, guard=True)
    body = client.post("/api/ide-browser/frame-check", json={"url": "https://site.example/"}).json()
    assert body["reason"] == "not_public"
    assert asked == ["https://site.example/"]


def test_frame_check_calls_a_name_that_does_not_resolve_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    async def resolve(self: Any, host: str, port: int, **kwargs: Any) -> list[Any]:
        raise OSError("nodename nor servname provided")

    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", resolve)
    client = _frame_client(monkeypatch, lambda request: httpx.Response(200), guard=True)
    body = client.post("/api/ide-browser/frame-check", json={"url": "https://github/"}).json()
    assert body == {"ok": True, "frameable": False, "reason": "unreachable"}


def test_frame_check_sends_honest_dodaios_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    from dodaios.core.branding import HTTP_USER_AGENT

    seen_ua: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_ua.append(request.headers.get("user-agent", ""))
        return httpx.Response(200, text="ok")

    client = _frame_client(monkeypatch, handler)
    body = client.post("/api/ide-browser/frame-check", json={"url": "https://example.com/"}).json()
    assert body == {"ok": True, "frameable": True, "reason": ""}
    assert seen_ua == [HTTP_USER_AGENT]
    assert "Safari" not in seen_ua[0]
