"""A coding thread shows up in its vendor's own desktop app, or can be opened there."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import desktop_app, runner_cli
from dodaios.agent_chat.runner_cli import kimi_desktop, vendor_listing
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore

# ------------------------------------------------- which threads are listed


def _handle(**fields: Any) -> Any:
    session = SimpleNamespace(surface=fields.pop("surface", "agent"))
    return SimpleNamespace(session=session, **fields)


def test_only_a_persons_coding_thread_is_listed() -> None:
    assert vendor_listing.wants_listing(_handle(), "Fix the login page")
    assert not vendor_listing.wants_listing(_handle(surface="jarvis"), "Fix it")
    assert not vendor_listing.wants_listing(_handle(surface="society"), "Fix it")
    assert not vendor_listing.wants_listing(_handle(tools_disabled=True), "Name this chat")
    assert not vendor_listing.wants_listing(_handle(gateway_only=True), "Fix it")
    assert not vendor_listing.wants_listing(_handle(plain_system="You are ..."), "Hi")
    assert not vendor_listing.wants_listing(_handle(), "/review")


async def test_only_the_turn_that_starts_a_conversation_lists_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened, imported = [], []

    async def open_thread(cwd: Path, title: str, *, model: str) -> Any:
        opened.append((title, model))
        return SimpleNamespace(id="new")

    async def import_it(env: dict[str, str], conversation: str) -> bool:
        imported.append((env, conversation))
        return True

    monkeypatch.setitem(vendor_listing._OPENED, "codex-cli", (open_thread, lambda *_: None))
    monkeypatch.setitem(vendor_listing._IMPORTED, "kimi-cli", import_it)
    store = SimpleNamespace(get_session=lambda _sid: SimpleNamespace(title="Fix the login"))
    handle = _handle(control_service=SimpleNamespace(store=store))
    handle.session.session_id, handle.session.model = "s1", "m"
    plan: Any = SimpleNamespace(env={"A": "1"})

    def turn(runner: str, *, fresh: bool) -> vendor_listing.VendorListing:
        return vendor_listing.VendorListing(handle, runner, "Fix the login", fresh=fresh)

    assert await turn("codex-cli", fresh=True).conversation(tmp_path, None) == "new"
    assert await turn("codex-cli", fresh=False).conversation(tmp_path, "old") == "old"
    assert await turn("claude-cli", fresh=True).conversation(tmp_path, None) is None
    assert opened == [("Fix the login", "m")]
    for fresh in (True, False):
        turn("kimi-cli", fresh=fresh).turn_ended(plan, "session_1")
    turn("claude-cli", fresh=True).turn_ended(plan, "session_2")
    turn("kimi-cli", fresh=True).turn_ended(plan, None)
    await asyncio.gather(*vendor_listing._tasks)
    assert imported == [({"A": "1"}, "session_1")]


# --------------------------------------------------------------------- Kimi

#: ``kimi web --port 0 --json``: one import call, answered from a file.
KIMI = """
import http.server, json, os, pathlib, socket, sys
from tests.fakes.loopback_http import LoopbackHTTPServer
home = pathlib.Path(os.environ["KIMI_CODE_HOME"])
assert sys.argv[1:] == ["web", "--port", "0", "--json"], sys.argv
def no_lookup(name=""):
    # The hosted macOS runners stall on this lookup past Kimi's start window.
    raise OSError(f"host name lookup of {name!r}")
socket.getfqdn = no_lookup  # So a stand-in that needs one fails on every system.
class Server(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        seen = {"path": self.path, "auth": self.headers["authorization"], "body": body}
        (home / "seen.json").write_text(json.dumps(seen))
        old = (home / "old").exists()
        reply = json.dumps({"data": {"succeeded": len(body["ids"]), "failed": 0}}).encode()
        self.send_response(404 if old else 200)
        self.send_header("content-length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)
server = LoopbackHTTPServer(("127.0.0.1", 0), Server)
ready = {"origin": f"http://127.0.0.1:{server.server_port}", "token": "one-time"}
print(json.dumps(ready), flush=True)
server.serve_forever()
"""


@pytest.fixture
def kimi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    script = tmp_path / "kimi.py"
    root = Path(__file__).parents[3]
    script.write_text(f"import sys\nsys.path.insert(0, {str(root)!r})\n{KIMI}", encoding="utf-8")
    monkeypatch.setattr(runner_cli, "kimi_argv_prefix", lambda: [sys.executable, str(script)])
    # On top of this process's own: without SYSTEMROOT, Windows opens no socket.
    return {**os.environ, "KIMI_CODE_HOME": str(tmp_path)}


async def test_kimi_imports_the_session_through_its_own_server(
    kimi: dict[str, str], tmp_path: Path
) -> None:
    assert await kimi_desktop.list_in_desktop(kimi, "session_1")
    assert json.loads((tmp_path / "seen.json").read_text(encoding="utf-8")) == {
        "path": "/api/v1/sessions:import",
        "auth": "Bearer one-time",
        "body": {"ids": ["session_1"], "target": "desktop"},
    }


async def test_an_older_kimi_leaves_the_thread_as_it_is(
    kimi: dict[str, str], tmp_path: Path
) -> None:
    (tmp_path / "old").touch()
    assert not await kimi_desktop.list_in_desktop(kimi, "session_1")
    assert (tmp_path / "seen.json").exists()  # It was asked, and has no such call.


def test_the_open_app_is_asked_first_and_the_token_stays_here(tmp_path: Path) -> None:
    records = tmp_path / "server" / "instances"
    records.mkdir(parents=True)
    (tmp_path / "server.token").write_text("secret\n", encoding="utf-8")
    rows = [
        {"host": "127.0.0.1", "port": 1, "started_at": 9, "product": "kimi-code"},
        {"host": "::", "port": 2, "started_at": 1, "product": "kimi-code-desktop"},
        {"host": "10.0.0.7", "port": 3, "started_at": 5, "product": "kimi-code-desktop"},
    ]
    for index, row in enumerate(rows):
        (records / f"{index}.json").write_text(json.dumps(row), encoding="utf-8")
    (records / "half.json").write_text("{", encoding="utf-8")
    assert list(kimi_desktop._running_servers({"KIMI_CODE_HOME": str(tmp_path)})) == [
        ("http://[::1]:2", "secret"),
        ("http://127.0.0.1:1", "secret"),
    ]


# ------------------------------------------------------------- the hand-over


@pytest.fixture
def svc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AgentChatService:
    monkeypatch.setattr(runner_cli, "_account_env", lambda _agent: {"SEAT": "own"})
    monkeypatch.setattr(
        "dodaios.agentic_ide.session.agent_argv", lambda agent: (f"/usr/bin/{agent}",)
    )
    return AgentChatService(AgentChatStore(tmp_path / "chat.db"))


def _thread(svc: AgentChatService, folder: Path, provider: str, vendor: str) -> str:
    made = svc.create_session(provider=provider, cwd=str(folder), surface="agent")
    svc.store.update_session(made.session_id, vendor_session=vendor)
    return made.session_id


async def test_the_clis_own_command_opens_the_app(
    svc: AgentChatService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[Any] = []

    async def run(argv: Any, env: Any, cwd: str) -> tuple[int, str]:
        ran.append((argv, env, cwd))
        return 0, "Opening session"

    monkeypatch.setattr(desktop_app, "_run", run)
    sid = _thread(svc, tmp_path, "claude-api", "11111111-1111-4111-8111-111111111111")
    await desktop_app.open_in_app(svc, sid)
    (argv, env, cwd) = ran[0]
    assert argv == (
        "/usr/bin/claude", "--desktop", "--resume", "11111111-1111-4111-8111-111111111111",
    )
    assert env == {"SEAT": "own"}
    assert cwd == str(tmp_path)


async def test_the_clis_own_words_say_why_it_did_not_open(
    svc: AgentChatService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run(*_args: Any) -> tuple[int, str]:
        return 1, "Claude Desktop is not installed."

    monkeypatch.setattr(desktop_app, "_run", run)
    sid = _thread(svc, tmp_path, "claude-api", "11111111-1111-4111-8111-111111111111")
    with pytest.raises(desktop_app.HandoffRefused, match="is not installed"):
        await desktop_app.open_in_app(svc, sid)


@pytest.mark.parametrize(
    ("provider", "vendor", "reason"),
    [("claude-api", "", "Send a message first"), ("openai-codex", "x", "cannot hand a chat")],
)
async def test_a_thread_without_a_way_over_says_so(
    svc: AgentChatService, tmp_path: Path, provider: str, vendor: str, reason: str
) -> None:
    sid = _thread(svc, tmp_path, provider, vendor)
    with pytest.raises(desktop_app.HandoffRefused, match=reason):
        await desktop_app.open_in_app(svc, sid)


def test_glm_never_hands_a_chat_to_the_other_vendors_app() -> None:
    """GLM drives the same binary on another vendor's endpoint and account."""
    assert desktop_app.app_of("claude") == "Claude"
    assert desktop_app.app_of("glm") == ""
