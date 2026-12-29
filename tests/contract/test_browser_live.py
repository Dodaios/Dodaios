"""Actual Browser-Use/Chromium checks; opt in with an isolated installed runtime."""

from __future__ import annotations

import asyncio
import html
import os
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.society.browser import install, request_guard
from dodaios.society.browser.live import LiveSessions
from tests.fakes.loopback_http import LoopbackHTTPServer

pytestmark = pytest.mark.skipif(
    not os.environ.get("JARVIS_BROWSER_TEST_PYTHON"), reason="requires isolated Browser-Use runtime"
)


@pytest.mark.skipif(os.name != "nt", reason="requires native Windows widgets")
def test_native_mouse_routes_text_to_the_webpage_widget(tmp_path):
    import subprocess

    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    result = subprocess.run(
        [
            os.environ["JARVIS_BROWSER_TEST_PYTHON"],
            str(Path(__file__).with_name("native_window_probe.py")),
            os.environ["JARVIS_BROWSER_TEST_EXECUTABLE"],
            str(tmp_path / "profile"),
        ],
        env=install.worker_env(tmp_path),
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert '"badge": true' in result.stdout


def test_actual_browser_click_emits_pointer_telemetry(tmp_path):
    import subprocess

    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    result = subprocess.run(
        [
            os.environ["JARVIS_BROWSER_TEST_PYTHON"],
            str(Path(__file__).with_name("browser_pointer_probe.py")),
            os.environ["JARVIS_BROWSER_TEST_EXECUTABLE"],
            str(tmp_path / "profile"),
        ],
        env=install.worker_env(tmp_path),
        capture_output=True,
        encoding="utf-8",
        timeout=40,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert '"clicked": true' in result.stdout


class PageHandler(BaseHTTPRequestHandler):
    profile_requests = []
    page_requests = []
    redirects: dict[str, str] = {}
    requests_ready = threading.Condition()

    def do_GET(self):
        try:
            self._respond()
        finally:
            with self.requests_ready:
                self.page_requests.append(self.path)
                self.requests_ready.notify_all()

    @classmethod
    def wait_for_path(cls, path, count=1):
        with cls.requests_ready:
            return cls.requests_ready.wait_for(
                lambda: cls.page_requests.count(path) >= count, timeout=15
            )

    def _respond(self):
        if self.path == "/ready" or self.path.startswith(
            ("/at/", "/clicked/", "/shelf-ready", "/hop-done", "/inner")
        ):
            self.send_response(204)
            self.end_headers()
            return
        if self.path.startswith("/hop/"):
            # A page whose script asks for an address that redirects elsewhere.
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b"""<!doctype html><title>Hop</title><script>
                fetch('/leave/' + location.pathname.split('/').pop(), {mode: 'no-cors'})
                  .catch(() => {}).finally(() => fetch('/hop-done'))</script>"""
            )
            return
        if self.path.startswith("/leave/"):
            # The targets are the test's own list; nothing of the request goes into the header.
            target = self.redirects.get(self.path.removeprefix("/leave/"))
            self.send_response(302 if target else 404)
            if target:
                self.send_header("Location", target)
            self.end_headers()
            return
        if self.path == "/kept.js":
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript")
            self.send_header("Cache-Control", "max-age=3600")
            self.end_headers()
            self.wfile.write(b"fetch('/shelf-ready')")
            return
        if self.path == "/shelf":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<!doctype html><title>Shelf</title><script src='/kept.js'></script>")
            return
        if self.path == "/tall":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b"""<!doctype html><title>Tall</title><body style="margin:0;height:9000px">
                <script>addEventListener('scroll',()=>fetch('/at/'+Math.round(scrollY)));
                addEventListener('click',()=>fetch('/clicked/'+Math.round(scrollY)));
                requestAnimationFrame(()=>requestAnimationFrame(()=>fetch('/ready')))</script>"""
            )
            return
        if self.path.startswith(("/login", "/account")):
            signed_in = "fixture_session=verified" in self.headers.get("Cookie", "")
            self.profile_requests.append((self.path, signed_in))
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            if self.path == "/login":
                self.send_header(
                    "Set-Cookie",
                    "fixture_session=verified; Path=/; Max-Age=3600; HttpOnly; SameSite=Lax",
                )
                signed_in = True
            self.end_headers()
            self.wfile.write(b"<!doctype html><title>Account fixture</title>")
            self.wfile.write(b"<h1>Signed in</h1>" if signed_in else b"<h1>Sign in required</h1>")
            return
        if self.path == "/download":
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="fixture.txt"')
            self.end_headers()
            self.wfile.write(b"isolated browser download")
            return
        body = b"""<!doctype html><title>Live browser fixture</title>
        <input aria-label="Name"><a href="/download">Download fixture</a>
        <form method="POST" action="/upload" enctype="multipart/form-data">
        <input type="file" name="attachment" aria-label="Upload"
        onchange="this.form.requestSubmit()"></form>
        <h1 id="counter">0</h1>
        <script>let n=0;function paint(){document.querySelector('#counter').textContent=++n;
        document.body.style.background=n%2?'#fdd':'#ddf';requestAnimationFrame(paint)}
        requestAnimationFrame(paint);
        requestAnimationFrame(()=>requestAnimationFrame(()=>fetch('/ready')))</script>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # Fixture traffic must not fill test output.

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<!doctype html><title>Upload fixture</title><pre>Upload received: "
                        + html.escape(body.decode("utf-8", errors="replace")).encode("utf-8")
                        + b"</pre>")


@pytest.fixture
def site():
    PageHandler.profile_requests = []
    PageHandler.page_requests = []
    PageHandler.redirects = {}
    server = LoopbackHTTPServer(("127.0.0.1", 0), PageHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def live(tmp_path, monkeypatch):
    worker_env = install.worker_env

    def diagnostic_env(*args, **kwargs):
        return {**worker_env(*args, **kwargs), "PYTHONFAULTHANDLER": "1"}

    async def diagnostic_stderr(session):
        while chunk := await session.proc.stderr.read(8192):
            session.stderr_tail = (session.stderr_tail + chunk.decode("utf-8", "replace"))[-32768:]

    monkeypatch.setattr(install, "worker_env", diagnostic_env)
    monkeypatch.setattr("dodaios.society.browser.live.LiveSession.drain_stderr", diagnostic_stderr)
    python = Path(os.environ["JARVIS_BROWSER_TEST_PYTHON"])
    binary = Path(os.environ["JARVIS_BROWSER_TEST_EXECUTABLE"])
    monkeypatch.setattr(install, "is_installed", lambda _: True)
    monkeypatch.setattr(install, "venv_python", lambda _: python)
    monkeypatch.setattr(install, "browser_executable", lambda _: binary)
    return LiveSessions(tmp_path)


async def _control(live, session, owner, op, args):
    """Send the observed browser generation just as the visible viewer does."""
    if op not in {"takeover", "cancel"}:
        args = {"generation": session.state.get("generation", session.generation), **args}
    elif op == "takeover" and args.get("enabled") is False:
        args = {"login": False, **args}  # The test performs explicit owner handback.
    try:
        return await live.control(session, owner, op, args)
    except RuntimeError as exc:
        # Only disposable fixture traffic reaches this diagnostic. Preserve the
        # worker's native exit status so a process crash cannot look like a UI timeout.
        try:
            await asyncio.wait_for(session.proc.wait(), timeout=2)
        except TimeoutError:
            pass  # Preserve diagnostics even when inherited handles delay process reaping.
        await asyncio.sleep(0.05)  # Let the independent stderr reader drain its last chunk.
        raise AssertionError(
            f"{op}: {exc}; worker_exit={session.proc.returncode}; "
            f"worker_stderr_start={session.stderr_tail[:6000]}; "
            f"worker_stderr_end={session.stderr_tail[-3000:]}"
        ) from exc


async def _open_animation_and_hand_back(live, session, queue, site):
    await _control(live, session, "viewer", "takeover", {"enabled": True})
    await _control(live, session, "viewer", "navigate", {"url": site})
    # Native navigation acknowledges input, not page load. Handing back at
    # that point can close Chrome before it has navigated away from New Tab.
    assert await asyncio.to_thread(PageHandler.wait_for_path, "/ready"), "Fixture did not render"
    await _control(live, session, "viewer", "takeover", {"enabled": False})
    async with asyncio.timeout(15):
        while True:
            event = await queue.get()
            if (event["kind"] == "state" and not event["manual"]
                    and event["url"].rstrip("/") == site):
                return


async def test_live_pixels_change_between_tasks_and_sessions_stay_open(live, site):
    agent = SimpleNamespace(
        agent_id="scout", model="", browser_allowed_domains=["http*://127.0.0.1"]
    )
    try:
        session, queue = await live.subscribe(agent)
        await _open_animation_and_hand_back(live, session, queue, site)
        frames = []
        deadline = asyncio.get_running_loop().time() + 10
        while len(frames) < 20 and asyncio.get_running_loop().time() < deadline:
            event = await asyncio.wait_for(queue.get(), 5)
            if event["kind"] == "frame":
                frames.append(event)
        assert len(frames) >= 20
        assert len({f["data"] for f in frames}) > 5
        assert not session.run_lock.locked()
        assert await live.ensure(agent) is session
        await live.unsubscribe(session, queue, "viewer")
        assert not session.closed
    finally:
        await live.close()


async def test_a_fast_scroll_arrives_whole_and_a_click_meets_the_page_after_it(live, site):
    """A trackpad sends wheel events faster than the page answers each one."""
    agent = SimpleNamespace(
        agent_id="scroll", model="", browser_allowed_domains=["http*://127.0.0.1"]
    )
    try:
        session, _queue = await live.subscribe(agent)
        if session.state.get("full_window"):
            pytest.skip("a real Chrome window takes the wheel through the operating system")
        await _control(live, session, "viewer", "takeover", {"enabled": True})
        await _control(live, session, "viewer", "navigate", {"url": site + "/tall"})
        assert await asyncio.to_thread(PageHandler.wait_for_path, "/ready"), "Fixture"
        loop = asyncio.get_running_loop()
        started = loop.time()
        for _ in range(200):
            await _control(
                live, session, "viewer", "scroll", {"x": 300, "y": 300, "dx": 0, "dy": 20}
            )
        took = loop.time() - started
        await _control(live, session, "viewer", "click", {"x": 300, "y": 300})
        # Every event counted, and the click came after all of them.
        assert await asyncio.to_thread(PageHandler.wait_for_path, "/clicked/4000"), (
            PageHandler.page_requests[-6:]
        )
        # Waiting for the page's answer to each event took about 40 ms apiece: 8 s.
        assert took < 4, f"200 wheel events took {took:.1f} s"
    finally:
        await live.close()


async def test_a_second_visit_takes_a_page_file_from_the_cache(live, site):
    """The request check must not switch the browser's cache off."""
    agent = SimpleNamespace(
        agent_id="shelf", model="", browser_allowed_domains=["http*://127.0.0.1"]
    )
    try:
        session, _queue = await live.subscribe(agent)
        await _control(live, session, "viewer", "takeover", {"enabled": True})
        for visit in (1, 2):
            await _control(live, session, "viewer", "navigate", {"url": site + "/shelf"})
            assert await asyncio.to_thread(PageHandler.wait_for_path, "/shelf-ready", visit)
            await _control(live, session, "viewer", "navigate", {"url": site + "/tall"})
            assert await asyncio.to_thread(PageHandler.wait_for_path, "/ready", visit)
        assert PageHandler.page_requests.count("/shelf") == 2
        assert PageHandler.page_requests.count("/kept.js") == 1
    finally:
        await live.close()


async def test_a_redirect_into_the_local_network_is_refused(live, site):
    """Each hop of a redirect is checked like a request of its own."""
    # The agent was given "localhost" by name; 127.0.0.1 is the same fixture
    # server under an address it was not given.
    named = site.replace("127.0.0.1", "localhost")
    agent = SimpleNamespace(
        agent_id="hops", model="", browser_allowed_domains=["http*://localhost"]
    )

    PageHandler.redirects = {
        "open": named + "/inner-open",
        "shut": site + "/inner-shut",
        "page": site + "/inner-page",
    }
    try:
        session, _queue = await live.subscribe(agent)
        if session.state.get("full_window"):
            # Opened by a person where Chrome is installed, the browser is their
            # own plain Chrome for signing in: not automated, and not checked.
            pytest.skip("the person's own Chrome window has no request check")
        await _control(live, session, "viewer", "takeover", {"enabled": True})
        # A redirect to an address the agent may reach arrives.
        await _control(live, session, "viewer", "navigate", {"url": named + "/hop/open"})
        assert await asyncio.to_thread(PageHandler.wait_for_path, "/hop-done")
        assert "/inner-open" in PageHandler.page_requests
        # The same redirect to an address inside the network does not.
        await _control(live, session, "viewer", "navigate", {"url": named + "/hop/shut"})
        assert await asyncio.to_thread(PageHandler.wait_for_path, "/hop-done", 2)
        assert "/inner-shut" not in PageHandler.page_requests
        # Nor does a page that is itself such a redirect.
        try:
            await live.control(
                session,
                "viewer",
                "navigate",
                {"generation": session.generation, "url": named + "/leave/page"},
            )
        except RuntimeError as exc:
            assert "ERR_FAILED" in str(exc)
        assert await asyncio.to_thread(PageHandler.wait_for_path, "/leave/page")
        await asyncio.sleep(1)  # Time for a second hop that must never come.
        assert "/inner-page" not in PageHandler.page_requests
    finally:
        await live.close()


async def test_second_viewer_receives_static_page_without_new_browser(live, record_property):
    import time

    agent = SimpleNamespace(agent_id="static", model="", browser_allowed_domains=[])
    try:
        started = time.monotonic()
        session, first = await live.subscribe(agent)
        while (await asyncio.wait_for(first.get(), 5))["kind"] != "frame":
            pass  # Drain initial state before attaching the second viewer.
        record_property("cold_first_frame_ms", round((time.monotonic() - started) * 1000, 2))
        await asyncio.sleep(1)
        started = time.monotonic()
        same, second = await live.subscribe(agent)
        assert same is session
        while (await asyncio.wait_for(second.get(), 5))["kind"] != "frame":
            pass  # State can precede the first image for a new viewer.
        warm_ms = (time.monotonic() - started) * 1000
        record_property("warm_first_frame_ms", round(warm_ms, 2))
        assert warm_ms <= 2000
        assert len(live.sessions) == 1
        assert len(session.subscribers) == 2
    finally:
        await live.close()


def _jpeg_size(data: str) -> tuple[int, int]:
    import base64
    import struct

    blob = base64.b64decode(data)
    at = 2
    while at < len(blob):
        marker = blob[at + 1]
        if marker in {0xC0, 0xC2}:
            height, width = struct.unpack(">HH", blob[at + 5 : at + 9])
            return width, height
        at += 2 + struct.unpack(">H", blob[at + 2 : at + 4])[0]
    raise AssertionError("no JPEG size")


async def _frame_of_size(queue, size):
    async with asyncio.timeout(15):
        while True:
            event = await queue.get()
            if event["kind"] == "frame" and _jpeg_size(event["data"]) == size:
                return event


@pytest.mark.skipif(os.name == "nt", reason="a real Chrome window keeps its own size")
async def test_a_panel_sizes_the_page_and_its_leaving_restores_it(live, site):
    agent = SimpleNamespace(
        agent_id="panel", model="", browser_allowed_domains=["http*://127.0.0.1"]
    )
    try:
        session, panel = await live.subscribe(agent)
        same, stage = await live.subscribe(agent)
        await _frame_of_size(panel, (1280, 800))
        await live.control(session, "panel", "viewport", {"width": 420, "height": 900})
        frame = await _frame_of_size(panel, (420, 900))
        assert (frame["width"], frame["height"]) == (420, 900)
        # The page keeps the panel's size across a navigation.
        await _control(live, session, "panel", "takeover", {"enabled": True})
        await _control(live, session, "panel", "navigate", {"url": site})
        assert await asyncio.to_thread(PageHandler.wait_for_path, "/ready"), "No fixture page"
        await _control(live, session, "panel", "takeover", {"enabled": False})
        await _frame_of_size(panel, (420, 900))
        await live.unsubscribe(same, panel, "panel")
        await _frame_of_size(stage, (1280, 800))
    finally:
        await live.close()


@pytest.mark.skipif(os.name != "nt", reason="native window upgrade is Windows-only")
async def test_viewer_replaces_idle_legacy_page_session(live):
    agent = SimpleNamespace(agent_id="upgrade", model="", browser_allowed_domains=[])
    try:
        old = await live.ensure(agent)
        old.state["full_window"] = False  # Model a pre-native/locked-desktop session.
        current, _ = await live.subscribe(agent)
        assert current is not old
        assert old.closed
        assert current.state["full_window"] is True
        assert len(live.sessions) == 1
    finally:
        await live.close()


@pytest.mark.skipif(os.name != "nt", reason="requires the native Windows window transport")
async def test_native_chrome_toolbar_keyboard_and_agent_handoff(live, site):
    agent = SimpleNamespace(
        agent_id="native", model="", browser_allowed_domains=["http*://127.0.0.1"]
    )
    try:
        session, queue = await live.subscribe(agent)
        while True:
            event = await asyncio.wait_for(queue.get(), 10)
            if event["kind"] == "state":
                break
        assert event["full_window"] is True
        await _control(live, session, "viewer", "takeover", {"enabled": True})
        await _control(live, session, "viewer", "key", {"key": "Control+t"})
        await _control(live, session, "viewer", "text", {"text": site})
        await _control(live, session, "viewer", "key", {"key": "Enter"})
        try:
            async with asyncio.timeout(15):
                # A plain Chrome sign-in deliberately exposes no DOM or URL.
                # HTTP arrival proves native toolbar input reached the fixture.
                assert await asyncio.to_thread(PageHandler.wait_for_path, "/ready")
        except TimeoutError:
            pytest.fail(f"Native browser did not select the navigated tab: {session.state}")
        await _control(live, session, "viewer", "takeover", {"enabled": False})
        try:
            async with asyncio.timeout(15):
                while True:
                    event = await queue.get()
                    if (event["kind"] == "state" and not event["manual"]
                            and event["url"].rstrip("/") == site):
                        break
        except TimeoutError:
            pytest.fail(f"Handback did not restore the selected tab: {session.state}")
        assert len(event["tabs"]) >= 2
        assert event["url"].rstrip("/") == site
    finally:
        await live.close()


async def test_takeover_pauses_and_resumes_the_same_browser_job(live, site):
    import contextvars
    import json

    agent = SimpleNamespace(
        agent_id="paused", model="", browser_allowed_domains=["http*://127.0.0.1"]
    )
    first_call = asyncio.Event()
    release = asyncio.Event()
    calls = []
    turn_context = contextvars.ContextVar("browser_test_turn", default="")
    await live.ensure(agent)  # A viewer may have started the reader before the turn.
    token = turn_context.set("active-turn")

    async def model(payload):
        assert turn_context.get() == "active-turn"
        calls.append(payload)
        if payload["schema"].get("title") == "JudgementResult":
            return {
                "ok": True,
                "text": json.dumps({"verdict": True, "reasoning": "The test finished"}),
            }
        if len(calls) == 1:
            first_call.set()
            await release.wait()
            action = {"wait": {"seconds": 1}}
        else:
            action = {"done": {"text": "Resumed successfully", "success": True}}
        return {
            "ok": True,
            "text": json.dumps(
                {
                    "thinking": "",
                    "evaluation_previous_goal": "Continue",
                    "memory": "Local test",
                    "next_goal": "Finish",
                    "action": [action],
                }
            ),
        }

    async def apply(payload):
        result = await payload["apply"]()
        return {"ok": not bool(result.get("error")), "error": result.get("error")}

    job = asyncio.create_task(
        live.run(
            agent, task="Wait once, then finish", max_steps=4, llm=model, action=apply, vision=False
        )
    )
    try:
        await asyncio.wait_for(first_call.wait(), 45)
        session = live.sessions[agent.agent_id]
        takeover = asyncio.create_task(live.control(session, "user", "takeover", {"enabled": True}))
        await asyncio.sleep(0.1)
        assert not takeover.done()
        release.set()
        await asyncio.wait_for(takeover, 30)
        assert not job.done()
        assert len(calls) == 1
        await _control(live, session, "user", "navigate", {"url": site})
        await _control(live, session, "user", "takeover", {"enabled": False})
        result = await asyncio.wait_for(job, 45)
        assert result["ok"], result
        planning = [p for p in calls if "action" in p["schema"].get("properties", {})]
        assert len(planning) == 2
        observed = "\n".join(
            str(m.get("content")) for m in planning[-1]["messages"] if m["role"] == "user"
        )
        assert site in observed and "Name" in observed
        assert not session.closed
    finally:
        turn_context.reset(token)
        release.set()
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        await live.close()


async def test_manual_control_has_one_owner(live):
    agent = SimpleNamespace(agent_id="second", model="", browser_allowed_domains=[])
    try:
        session = await live.ensure(agent)
        await _control(live, session, "one", "takeover", {"enabled": True})
        with pytest.raises(ValueError, match="another viewer"):
            await _control(live, session, "two", "takeover", {"enabled": True})
        with pytest.raises(ValueError, match="control first"):
            await _control(live, session, "two", "text", {"text": "forbidden"})
    finally:
        await live.close()


async def test_agent_download_is_a_current_task_workspace_artifact(live, site):
    import json
    import re

    agent = SimpleNamespace(
        agent_id="files", model="", browser_allowed_domains=["http*://127.0.0.1"]
    )
    calls = 0
    effects = []

    async def model(payload):
        nonlocal calls
        if payload["schema"].get("title") == "JudgementResult":
            return {"ok": True, "text": json.dumps({"verdict": True, "reasoning": "Downloaded"})}
        calls += 1
        if calls == 1:
            observation = "\n".join(
                str(m.get("content")) for m in payload["messages"] if m["role"] == "user"
            )
            link = re.search(r"\[(\d+)\]<a\b", observation)
            assert link, observation
            action = {"click": {"index": int(link[1])}}
        else:
            action = {"done": {"text": "Downloaded", "success": True}}
        return {
            "ok": True,
            "text": json.dumps(
                {
                    "thinking": "",
                    "evaluation_previous_goal": "Ready",
                    "memory": "",
                    "next_goal": "Finish",
                    "action": [action],
                }
            ),
        }

    async def apply(payload):
        result = await payload["apply"]()
        effects.append(result)
        return {"ok": not bool(result.get("error")), "error": result.get("error")}

    try:
        session, queue = await live.subscribe(agent)
        await _open_animation_and_hand_back(live, session, queue, site)
        result = await live.run(
            agent, task="Download the fixture", max_steps=3, llm=model, action=apply, vision=False
        )
        assert result["ok"], result
        assert len(result["artifacts"]) == 1, (
            result,
            effects,
            list((live.data_dir / "society" / "files" / "workspace").rglob("*")),
            session.stderr_tail[-1500:],
        )
        path = Path(result["artifacts"][0])
        assert path.is_relative_to(live.data_dir / "society" / "files" / "workspace")
        assert await asyncio.to_thread(path.read_bytes) == b"isolated browser download"
        again = await live.run(
            agent,
            task="Finish without downloading",
            max_steps=2,
            llm=model,
            action=apply,
            vision=False,
        )
        assert again["ok"] and again["artifacts"] == []
    finally:
        await live.close()


async def test_agent_uploads_only_the_supplied_workspace_file(live, site):
    import json
    import re

    agent = SimpleNamespace(
        agent_id="upload", model="", browser_allowed_domains=["http*://127.0.0.1"]
    )
    upload = live.data_dir / "society" / "upload" / "workspace" / "upload.txt"
    calls = 0

    async def model(payload):
        nonlocal calls
        if payload["schema"].get("title") == "JudgementResult":
            return {
                "ok": True,
                "text": json.dumps({"verdict": True, "reasoning": "Upload verified"}),
            }
        calls += 1
        observation = "\n".join(
            str(m.get("content")) for m in payload["messages"] if m["role"] == "user"
        )
        if calls == 1:
            field = re.search(r"\[(\d+)\]<input[^\n]*type=file", observation)
            assert field, observation
            action = {"upload_file": {"index": int(field[1]), "path": str(upload)}}
        else:
            assert "Upload received" in observation and "isolated upload proof" in observation
            action = {"done": {"text": "Upload verified", "success": True}}
        return {
            "ok": True,
            "text": json.dumps(
                {
                    "thinking": "",
                    "evaluation_previous_goal": "Ready",
                    "memory": "",
                    "next_goal": "Finish",
                    "action": [action],
                }
            ),
        }

    async def apply(payload):
        result = await payload["apply"]()
        return {"ok": not bool(result.get("error")), "error": result.get("error")}

    try:
        session, queue = await live.subscribe(agent)
        upload.write_text("isolated upload proof", encoding="utf-8")
        await _open_animation_and_hand_back(live, session, queue, site)
        result = await live.run(
            agent,
            task="Upload the supplied file",
            max_steps=3,
            llm=model,
            action=apply,
            vision=False,
            files=[str(upload)],
        )
        assert result["ok"], result
        assert calls >= 2
    finally:
        await live.close()


async def test_cancelled_takeover_does_not_pause_the_job_later(live):
    import json

    agent = SimpleNamespace(agent_id="disconnected", model="", browser_allowed_domains=[])
    thinking = asyncio.Event()
    release = asyncio.Event()

    async def model(payload):
        if payload["schema"].get("title") == "JudgementResult":
            return {"ok": True, "text": json.dumps({"verdict": True, "reasoning": "Finished"})}
        thinking.set()
        await release.wait()
        return {
            "ok": True,
            "text": json.dumps(
                {
                    "thinking": "",
                    "evaluation_previous_goal": "Ready",
                    "memory": "",
                    "next_goal": "Finish",
                    "action": [{"done": {"text": "Finished", "success": True}}],
                }
            ),
        }

    async def apply(payload):
        await payload["apply"]()
        return {"ok": True}

    job = asyncio.create_task(
        live.run(agent, task="Finish", max_steps=2, llm=model, action=apply, vision=False)
    )
    try:
        await asyncio.wait_for(thinking.wait(), 45)
        session = live.sessions[agent.agent_id]
        takeover = asyncio.create_task(live.control(session, "gone", "takeover", {"enabled": True}))
        await asyncio.sleep(0.2)
        assert not takeover.done()
        takeover.cancel()
        await asyncio.gather(takeover, return_exceptions=True)
        release.set()
        assert (await asyncio.wait_for(job, 30))["ok"]
        assert session.control_owner is None
        # Let the cancelled worker-side request finish; it must not acquire control late.
        await asyncio.sleep(0.2)
        assert (
            await live.run(
                agent, task="Finish again", max_steps=2, llm=model, action=apply, vision=False
            )
        )["ok"]
    finally:
        release.set()
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        await live.close()


async def test_idle_animation_stream_soak(live, site, record_property):
    import time

    agent = SimpleNamespace(
        agent_id="soak", model="", browser_allowed_domains=["http*://127.0.0.1"]
    )
    try:
        session, queue = await live.subscribe(agent)
        await _open_animation_and_hand_back(live, session, queue, site)
        duration = float(os.environ.get("JARVIS_BROWSER_SOAK_SECONDS", "5"))
        # Measure steady rendering separately from the first target attachment.
        first_frame_started = time.monotonic()
        while True:
            event = await asyncio.wait_for(queue.get(), 5)
            if event["kind"] == "frame":
                break
        record_property("first_frame_ms", round((time.monotonic() - first_frame_started) * 1000, 2))
        started = time.monotonic()
        ages = []
        changed = set()
        while time.monotonic() - started < duration:
            event = await asyncio.wait_for(queue.get(), 5)
            if event["kind"] == "frame":
                ages.append(max(0, time.time() - event["timestamp"]))
                changed.add(event["data"])
        fps = len(ages) / (time.monotonic() - started)
        p95 = sorted(ages)[int(len(ages) * 0.95)]
        record_property("stream_fps", round(fps, 2))
        record_property("capture_to_backend_p95_ms", round(p95 * 1000, 2))
        record_property("duration_seconds", duration)
        assert fps >= 10, f"Only {fps:.2f} frames/s"
        assert p95 <= 0.5, f"Frame age p95: {p95:.3f}s"
        assert len(changed) >= duration * 5
        assert not session.run_lock.locked()
    finally:
        await live.close()


async def test_finished_chat_releases_real_browser_for_the_next_task(live, monkeypatch):
    import json

    from dodaios.society.browser.tool import stop_chat_browser

    agent = SimpleNamespace(agent_id="orphan", model="", browser_allowed_domains=[])
    thinking = asyncio.Event()
    release = asyncio.Event()

    async def model(payload):
        if payload["schema"].get("title") == "JudgementResult":
            return {"ok": True, "text": json.dumps({"verdict": True, "reasoning": "Finished"})}
        thinking.set()
        await release.wait()
        return {
            "ok": True,
            "text": json.dumps(
                {
                    "thinking": "",
                    "evaluation_previous_goal": "Ready",
                    "memory": "",
                    "next_goal": "Finish",
                    "action": [{"done": {"text": "Finished", "success": True}}],
                }
            ),
        }

    async def apply(payload):
        await payload["apply"]()
        return {"ok": True}

    monkeypatch.setattr(
        "dodaios.society.runtime.current_runtime",
        lambda: SimpleNamespace(browser=SimpleNamespace(live=live)),
    )
    job = asyncio.create_task(
        live.run(
            agent,
            task="Wait",
            max_steps=2,
            llm=model,
            action=apply,
            vision=False,
            chat_session_id="ended",
        )
    )
    try:
        await asyncio.wait_for(thinking.wait(), 45)
        await stop_chat_browser("ended")
        await asyncio.wait_for(asyncio.gather(job, return_exceptions=True), 5)
        assert not live.sessions[agent.agent_id].run_lock.locked()
        assert not live.sessions[agent.agent_id].closed
        release.set()
        result = await live.run(
            agent,
            task="Finish",
            max_steps=2,
            llm=model,
            action=apply,
            vision=False,
            chat_session_id="next",
        )
        assert result["ok"]
    finally:
        release.set()
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        await live.close()


def _owned_windows(root_pid):
    """Visible top-level windows of a worker's Chrome: title, class, hang and styles."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    import psutil

    try:
        pids = {child.pid for child in psutil.Process(root_pid).children(recursive=True)}
    except psutil.Error as exc:
        return [f"process tree unavailable: {exc}"]
    user32 = ctypes.windll.user32
    user32.GetWindowLongW.restype = ctypes.c_long
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(256)
            name = ctypes.create_unicode_buffer(128)
            user32.GetWindowTextW(hwnd, title, 256)
            user32.GetClassNameW(hwnd, name, 128)
            alpha, flags = wintypes.BYTE(), wintypes.DWORD()
            user32.GetLayeredWindowAttributes(hwnd, None, ctypes.byref(alpha), ctypes.byref(flags))
            found.append({
                "class": name.value, "title": title.value,
                "hung": bool(user32.IsHungAppWindow(hwnd)),
                "exstyle": hex(user32.GetWindowLongW(hwnd, -20) & 0xFFFFFFFF),
                "alpha": alpha.value, "layered_flags": flags.value,
            })
        return True

    user32.EnumWindows(visit, 0)
    return found


async def test_login_profile_survives_restart_and_stays_with_its_agent(live, site):
    first = SimpleNamespace(
        agent_id="signed-in", model="", browser_allowed_domains=["http*://127.0.0.1"]
    )
    other = SimpleNamespace(
        agent_id="isolated", model="", browser_allowed_domains=["http*://127.0.0.1"]
    )
    live.profiles.assign(first.agent_id, "own", None)
    live.profiles.assign(other.agent_id, "own", None)

    async def visit(agent, path):
        session, _ = await live.subscribe(agent)
        await _control(live, session, "viewer", "takeover", {"enabled": True})
        await _control(live, session, "viewer", "navigate", {"url": site + path})
        if not await asyncio.to_thread(PageHandler.wait_for_path, path):
            windows = await asyncio.to_thread(_owned_windows, session.proc.pid)
            raise AssertionError(
                f"{path} was never requested; requests={PageHandler.page_requests}; "
                f"chrome_windows={windows}; worker_stderr_end={session.stderr_tail[-3000:]}"
            )
        await _control(live, session, "viewer", "takeover", {"enabled": False})
        return session

    try:
        await visit(first, "/login")
        await live.close()
        live = LiveSessions(live.data_dir)
        restored = await visit(first, "/account?restored")
        isolated = await visit(other, "/account?other")
        assert restored is not isolated
        assert ("/account?restored", True) in PageHandler.profile_requests
        assert ("/account?other", False) in PageHandler.profile_requests
    finally:
        await live.close()


async def test_crashed_worker_recovers_without_touching_the_other_agent(live):
    import psutil

    one = SimpleNamespace(agent_id="crash", model="", browser_allowed_domains=[])
    two = SimpleNamespace(agent_id="survivor", model="", browser_allowed_domains=[])
    live.profiles.assign(one.agent_id, "own", None)
    live.profiles.assign(two.agent_id, "own", None)
    try:
        old, _ = await live.subscribe(one)
        survivor, _ = await live.subscribe(two)
        children = await asyncio.to_thread(
            lambda: psutil.Process(old.proc.pid).children(recursive=True)
        )
        old.proc.kill()  # Only this disposable test worker; containment owns its children.
        await asyncio.wait_for(old.proc.wait(), 10)
        await asyncio.wait_for(old.readers[0], 10)
        assert old.closed
        recovered, frames = await live.subscribe(one)
        while (await asyncio.wait_for(frames.get(), 5))["kind"] != "frame":
            pass  # Drain initial state until real recovered pixels arrive.
        assert recovered.proc.pid != old.proc.pid
        assert await live.ensure(two) is survivor
        assert not survivor.closed and survivor.proc.returncode is None
        _, alive = await asyncio.to_thread(psutil.wait_procs, children, timeout=10)
        assert not alive
    finally:
        await live.close()


# --------------------------------------------------- consent walls, hung clicks
# The real worker refuses consent walls before each step, fails a hung click
# fast and reads a fenced or prose model reply (tests/contract/browser_consent_probe.py).


@pytest.fixture(scope="module")
def consent_observed(tmp_path_factory):
    import json
    import subprocess

    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    folder = tmp_path_factory.mktemp("consent")
    result = subprocess.run(
        [
            os.environ["JARVIS_BROWSER_TEST_PYTHON"],
            str(Path(__file__).with_name("browser_consent_probe.py")),
            os.environ["JARVIS_BROWSER_TEST_EXECUTABLE"],
            str(folder / "profile"),
        ],
        env=install.worker_env(folder),
        capture_output=True,
        encoding="utf-8",
        timeout=150,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert result.returncode == 0, result.stdout + result.stderr[-6000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_google_consent_wall_is_refused_before_the_agent_sees_the_page(consent_observed):
    assert consent_observed["google_choice"] == "reject"
    assert consent_observed["consent_dismissed"] == ["alle ablehnen"]
    assert consent_observed["consent_events"] == ["alle ablehnen"]
    assert consent_observed["first_view_has_flights"] is True
    assert consent_observed["first_view_has_consent"] is False


@pytest.mark.parametrize(
    ("site", "choice"),
    [
        ("https://news.example.org/", "reject"),  # OneTrust
        ("https://shop.example.org/", "reject"),  # Sourcepoint, cross-origin iframe
        ("https://app.example.org/", "necessary"),  # shadow DOM, "necessary only"
        ("https://free.example.org/", "Reject all cookies"),
        ("https://gov.example.org/", "Reject additional cookies"),
        ("https://choice.example.org/", "Auswahl ablehnen"),  # i18n-allow: a button label
        ("https://daten.example.org/", "Alle ablehnen"),  # i18n-allow: a button label
        ("https://track.example.org/", "Reject all"),
        ("https://standard.example.org/", "Reject all"),
    ],
)
def test_cmp_banners_get_the_most_private_choice(consent_observed, site, choice):
    result = consent_observed["sites"][site]
    assert result["choice"] == choice
    assert len(result["hits"]) == 1
    assert result["seconds"] < 5


@pytest.mark.parametrize(
    "site",
    [
        "https://blog.example.org/",  # only "accept": left for the agent
        "https://magazin.example.org/",  # "refuse and subscribe" is a sale
        "https://auth.example.org/",  # a sign-in consent screen is not a cookie banner
        "https://member.example.org/",
        "https://trial.example.org/",
        "https://paid.example.org/",
        "https://all.example.org/",  # an acceptance that names the refusal it is not
        "https://partner.example.org/",  # an invitation, not a banner
        "https://contract.example.org/",
        "https://applicant.example.org/",  # an application form speaks of data too
        "https://device.example.org/",  # sign-in requests and a delivery are the agent's
        "https://geraet.example.org/",
        "https://pickup.example.org/",
    ],
)
def test_banners_without_a_free_refusal_are_left_alone(consent_observed, site):
    assert consent_observed["sites"][site] == {
        **consent_observed["sites"][site],
        "hits": [],
        "choice": "",
    }


def test_ordinary_refusals_are_clicked_and_other_buttons_that_name_one_are_not(consent_observed):
    refusals, others = consent_observed["refusals"], consent_observed["others"]
    assert len(refusals) > 20 and len(others) > 15
    assert [label for label, clicked in refusals.items() if clicked != label] == []
    assert [label for label, clicked in others.items() if clicked] == []


def test_a_hung_click_fails_fast_and_the_run_goes_on(consent_observed):
    assert "timed out after 2s" in consent_observed["click_error"]
    assert consent_observed["second_view_reports_timeout"] is True
    assert consent_observed["ok"] is True
    assert consent_observed["seconds"] < 60


def test_a_fenced_or_prose_reply_does_not_cost_a_step(consent_observed):
    assert consent_observed["reask_seen"] is True
    assert consent_observed["final_result"] == "fixture done"
    assert not any("Invalid model output" in error for error in consent_observed["errors"])


# What the worker keeps apart (tests/contract/browser_boundary_probe.py).


def _boundary(tmp_path, scenario):
    import json
    import subprocess

    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    result = subprocess.run(
        [
            os.environ["JARVIS_BROWSER_TEST_PYTHON"],
            str(Path(__file__).with_name("browser_boundary_probe.py")),
            os.environ["JARVIS_BROWSER_TEST_EXECUTABLE"],
            str(tmp_path),
            scenario,
        ],
        env=install.worker_env(tmp_path),
        capture_output=True,
        encoding="utf-8",
        timeout=120,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert result.returncode == 0, result.stdout + result.stderr[-6000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_a_login_is_typed_on_its_site_and_not_into_another_sites_frame(tmp_path):
    seen = _boundary(tmp_path, "login")
    assert seen["own"] == {
        "typed": True, "empty": False, "reported": ["shop_password"],
        "quoted": ["<secret>shop_password</secret>"],
    }
    assert seen["framed"]["empty"] and seen["framed"]["reported"] == []
    # The browser library cuts long addresses, and the model names a page by what it sees.
    assert seen["address"] == {
        "opened": "https://shop.example.org/admin/settings", "shown": True, "cut": False,
    }


def test_the_worker_reads_what_a_key_presses(tmp_path):
    seen = _boundary(tmp_path, "pressed")
    assert seen["first button"]["label"] == "Save draft"
    # The form's address says "q": that does not make its field a search field.
    assert "q" not in seen["first button"]["field"].split()
    assert seen["focused button"]["label"] == "Buy now"
    assert seen["icon"] == {"tag": "button", "label": "", "field": "", "type": "", "typing": ""}
    assert (seen["message"]["type"], seen["message"]["typing"]) == ("composer", "1")
    assert "card_cvc" in seen["card field"]["field"]
    assert seen["nothing"]["tag"] == "body"
    # The button of a form may stand outside it, or get its words from around it.
    assert seen["outside button"]["label"] == "Buy now"
    assert "Security code (CVC)" in seen["outside button"]["field"]
    assert "Pay now" in seen["component"]["label"]


def test_a_click_waits_for_the_person_and_still_hits_the_same_control(tmp_path):
    """A running clock or a redrawn button is the same one; another word or sum is not."""
    assert _boundary(tmp_path, "waiting") == {
        "steady": 1, "clock": 1, "clock of minutes": 1, "redrawn": 1,
        "other word": 0, "other sum": 0,
    }


def test_both_browsers_read_the_same_around_a_button(tmp_path):
    """The page's own words, without the choices of a list and what somebody wrote."""
    from dodaios.society.browser.commit_gate import commit_step
    from dodaios.society.browser.extension_session import ChromeSession

    seen = _boundary(tmp_path, "around")
    url, connected = seen["connected"]["url"], {}
    for element in seen["connected"]["elements"]:
        session = ChromeSession.__new__(ChromeSession)
        session.agent_domains = []
        click = {"click": {"index": element["index"]}}
        connected[element["label"]] = session._target(click, seen["connected"])
    asks = {
        "Proceed": "confirm", "Bold": "", "Send": "ask", "Send it": "ask", "Go": "confirm",
        "Buy now": "confirm", "Order now": "confirm", "Pay now": "confirm",
        "Make payment\nSecure checkout": "confirm", "Send now": "ask",
    }
    for browser in (seen["managed"], connected):
        steps = {name: commit_step("click", {"index": 1}, browser[name], url) for name in asks}
        assert {name: step.severity if step else "" for name, step in steps.items()} == asks
    for name in asks:
        for part in ("context", "message", "writes", "fields", "in_dialog", "buttons"):
            assert seen["managed"][name].get(part, "") == connected[name][part], (name, part)


def test_the_chrome_extension_reports_a_button_drawn_as_a_link(tmp_path):
    from dodaios.society.browser.commit_gate import commit_step, unreadable_press

    seen = _boundary(tmp_path, "extension")
    links = seen["elements"][:4]
    steps = [commit_step("click", {"index": 1}, link, seen["url"]) for link in links]
    assert [step and step.kind for step in steps] == ["buy", "transfer", "close_account", None]
    editor = seen["elements"][5]
    assert not unreadable_press("click", {"index": 6}, editor, seen["url"])
    # What the person agreed to is what gets clicked.
    assert seen["clicks"] == {"Pay 5 EUR": True, "PAY  5 EUR": True, "Pay 9000 EUR": False}


def test_typing_that_outlives_its_time_limit_stops_at_a_takeover(tmp_path):
    seen = _boundary(tmp_path, "takeover")
    assert seen["manual"] is True
    assert seen["after"] == seen["before"], "the agent kept typing under the person's control"


def test_a_click_that_outlives_its_time_limit_stops_at_a_takeover(tmp_path):
    assert _boundary(tmp_path, "late click") == {"clicks_after": 0}


def test_a_page_loaded_ahead_stays_inside_the_agents_sites(tmp_path):
    seen = _boundary(tmp_path, "preload")
    assert not [address for address in seen["requested"] if address.startswith("localhost")]
    assert "OTHER-SITE" not in "".join(seen["shown"])


async def _open(live, url, domains):
    """Open ``url`` in the managed browser through the viewer's own controls.

    ``subscribe`` would open the person's own Chrome where it is installed on
    Windows. That is their window for signing in, and nothing checks it.
    """
    agent = SimpleNamespace(
        agent_id="nala", name="Nala", browser_mode="own", browser_allowed_domains=domains,
        model="m",
    )
    try:
        session = await live.ensure(agent)
        await _control(live, session, "viewer", "takeover", {"enabled": True})
        try:
            await _control(live, session, "viewer", "navigate", {"url": url})
        except (RuntimeError, AssertionError):
            pass  # A refused page is a failed navigation; the listener decides.
        await asyncio.sleep(2)
    finally:
        await live.close()


async def _listener(answer=""):
    """A web server on this computer that keeps the first line of every request."""
    seen = []

    async def serve(reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
            seen.append(head.split("\r\n")[0])
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n"
                b"Content-Length: %d\r\n\r\n%s" % (len(answer), answer.encode())
            )
            await writer.drain()
        except asyncio.IncompleteReadError:
            pass  # Chrome opens spare connections and closes them unused.
        finally:
            writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1], seen


async def test_a_page_opens_no_websocket_into_the_local_network(live):
    other, port, seen = await _listener()
    page = f"<script>new WebSocket('ws://127.0.0.1:{port}/socket')</script>"
    granted, granted_port, visits = await _listener(page)
    async with granted, other:
        address = f"http://localhost:{granted_port}"
        await _open(live, address + "/", [address])
    assert visits, "the granted page did not load"
    # The check steps aside where a computer has a proxy of its own: say so when it did.
    own_proxy = await asyncio.to_thread(request_guard.computer_uses_a_proxy)
    assert seen == [], f"own proxy: {own_proxy}, {urllib.request.getproxies()}"


@pytest.mark.skipif(os.name == "nt", reason="wraps the browser in a shell script")
async def test_a_name_that_changes_its_address_never_reaches_this_computer(
    live, tmp_path, monkeypatch
):
    """The check's lookup sees a public address, the browser's own lookup this computer."""
    server, port, seen = await _listener("private")
    patch = tmp_path / "site"
    patch.mkdir()
    (patch / "sitecustomize.py").write_text(
        "import socket\n"
        "real = socket.getaddrinfo\n"
        "def lookup(host, port, *args, **kwargs):\n"
        "    if host == 'rebind.example':\n"
        "        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('192.88.99.1', port or 0))]\n"
        "    return real(host, port, *args, **kwargs)\n"
        "socket.getaddrinfo = lookup\n",
        encoding="utf-8",
    )
    chrome = tmp_path / "chrome"
    chrome.write_text(
        f"#!/bin/sh\nexec \"{os.environ['JARVIS_BROWSER_TEST_EXECUTABLE']}\" \"$@\" "
        '--host-resolver-rules="MAP rebind.example 127.0.0.1"\n',
        encoding="utf-8",
    )
    chrome.chmod(0o755)
    worker_env = install.worker_env
    monkeypatch.setattr(
        install, "worker_env", lambda *a, **k: {**worker_env(*a, **k), "PYTHONPATH": str(patch)}
    )
    monkeypatch.setattr(install, "browser_executable", lambda _: chrome)
    async with server:
        await _open(live, f"http://rebind.example:{port}/admin", [])
    assert seen == []


async def _browse(live, monkeypatch, actions, *, prepare=None, read_only=False):
    """One agent task through the real bridge, worker and browser."""
    import json

    from dodaios.society.browser.bridge import execute_live
    from dodaios.society.runtime import SocietyRuntime

    monkeypatch.setattr("dodaios.core.config.get_jarvis_agent_secret", lambda _: None)
    runtime = SocietyRuntime(live.data_dir, seed_starter_team=False)
    await runtime.ensure_started()
    agent, _ = await runtime.roster.create(
        name="Nala", provider="openai", browser_allowed_domains=["http*://127.0.0.1"]
    )
    workspace = live.data_dir / "society" / agent.agent_id / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    if prepare is not None:
        prepare(workspace)
    queue = [*actions, {"done": {"text": "ok", "success": True}}]

    class Brain:
        supports_vision, context_window = False, 32768

        async def complete(self, request):
            if '"verdict"' in request.system:
                yield SimpleNamespace(content='{"verdict": true, "reasoning": "ok"}', usage=None)
                return
            step = {
                "thinking": "", "evaluation_previous_goal": "", "memory": "", "next_goal": "",
                "action": [queue.pop(0) if len(queue) > 1 else queue[0]],
            }
            yield SimpleNamespace(content=json.dumps(step), usage=None)

    async def execute(tool, args, **_):
        return await tool.execute(args, None)

    runtime.browser.live.executor = SimpleNamespace(execute=execute)
    runtime.browser.live.model_resolver = lambda _: Brain()
    try:
        result = await execute_live(
            runtime, agent, runtime.browser, {"task": "Do it", "max_steps": 5},
            SimpleNamespace(trace_id="t", config={}), read_only=read_only,
        )
    finally:
        await runtime.close()
    return result, workspace


@pytest.mark.parametrize("link", ["downloads", "browser-files", "downloads/fixture.txt"])
async def test_a_linked_output_folder_never_leads_out_of_the_workspace(
    live, site, tmp_path, monkeypatch, link
):
    folder, _, file = link.partition("/")
    outside = tmp_path / "outside"
    outside.mkdir()
    actions = {
        "downloads": [{"navigate": {"url": site + "/download"}}, {"wait": {"seconds": 2}}],
        "browser-files": [{"write_file": {"file_name": "canary.html", "content": "x"}}],
    }[folder]

    def prepare(workspace):
        (workspace / link).parent.mkdir(exist_ok=True)
        (workspace / link).symlink_to(outside / file, target_is_directory=not file)

    _, workspace = await _browse(live, monkeypatch, actions, prepare=prepare)
    assert [path for path in outside.rglob("*") if path.is_file()] == []
    # What was saved is inside instead.
    assert [path for path in (workspace / folder).rglob("*") if path.is_file()]


async def test_a_read_only_run_keeps_no_file_a_website_sent(live, site, monkeypatch):
    result, workspace = await _browse(
        live, monkeypatch,
        [{"navigate": {"url": site + "/download"}}, {"wait": {"seconds": 2}}], read_only=True,
    )
    assert result.success and result.artifacts == ()
    assert [path for path in (workspace / "downloads").rglob("*") if path.is_file()] == []
