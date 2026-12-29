"""The control key never goes to a listener that belongs to another account."""

from __future__ import annotations

import asyncio
import multiprocessing
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import httpx
import pytest

from dodaios.agent_chat.turn_host_mcp_proxy import TurnHostMcpProxy
from dodaios.cli_ctl import config as cli_config
from dodaios.core import control_key, peer_owner
from dodaios.mcp.agents import bridge
from dodaios.ui import desktop_app, server_client

KEY = "canary-control-key"
linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux accounts")


def _listen(uid, out):
    class Handler(BaseHTTPRequestHandler):
        def _answer(self):
            out.put((self.path, self.headers.get("Authorization", "")))
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = b'{"independent": true, "ready": true, "shown": true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = _answer

        def log_message(self, *_args):
            """Keep the test output clean."""

    if uid is not None:
        os.setgid(uid)
        os.setuid(uid)
    server = HTTPServer(("127.0.0.1", 0), Handler)
    out.put(server.server_port)
    server.serve_forever()


@pytest.fixture
def foreign_listener(monkeypatch):
    """A program of another account that took the port before the app started."""
    monkeypatch.setattr(control_key, "get_control_key", lambda: KEY)
    root = os.getuid() == 0
    fork = multiprocessing.get_context("fork")
    out = fork.Queue()
    child = fork.Process(target=_listen, args=(65534 if root else None, out), daemon=True)
    child.start()
    port = out.get(timeout=15)
    if not root:  # without root this process pretends to be the other account
        own = os.getuid()
        monkeypatch.setattr(os, "geteuid", lambda: own + 1)
        monkeypatch.setattr(os, "getuid", lambda: own + 1)
    yield port, out
    child.terminate()
    child.join(5)


def _sent(out) -> list[str]:
    seen = []
    while True:
        try:
            seen.append(out.get(timeout=0.5)[1])
        except Exception:  # noqa: BLE001 - queue.Empty: every request was read
            return seen


@linux
def test_readiness_poll_keeps_the_key_from_a_foreign_listener(foreign_listener):
    port, out = foreign_listener
    assert peer_owner.listener_verdict("::ffff:127.0.0.1", port) == "other"
    with pytest.raises(RuntimeError, match="another account"):
        server_client.wait_for_server(f"http://127.0.0.1:{port}", timeout_s=5.0)
    assert not [h for h in _sent(out) if KEY in h]


@linux
def test_focus_request_keeps_the_key_from_a_foreign_listener(foreign_listener, monkeypatch):
    port, out = foreign_listener
    monkeypatch.setattr(desktop_app, "_read_meta", lambda: {"port": port})
    monkeypatch.setattr(desktop_app, "_bring_window_to_front_by_title", lambda _title: False)
    raised = desktop_app._focus_existing_instance()
    assert not [h for h in _sent(out) if KEY in h]
    assert raised is False


@linux
@pytest.mark.parametrize("host", ["localhost", "127.1", "0.0.0.0"])  # noqa: S104
def test_the_command_line_offers_its_found_key_to_no_foreign_listener(
    foreign_listener, monkeypatch, tmp_path, host
):
    port, _out = foreign_listener
    monkeypatch.setattr(cli_config.paths, "config_file", lambda: tmp_path / "none.json")
    monkeypatch.setenv("JARVISCTL_BASE_URL", f"http://{host}:{port}")
    monkeypatch.delenv("JARVISCTL_CONTROL_KEY", raising=False)
    assert cli_config.resolve_profile().control_key is None
    # A key the person names for that server is theirs to give.
    monkeypatch.setenv("JARVISCTL_CONTROL_KEY", "named")
    assert cli_config.resolve_profile().control_key == "named"


async def _through_the_bridge(port, monkeypatch, credential) -> str:
    """What an MCP client reads when the bridge asks the listener on ``port``."""
    for name in ("JARVIS_MCP_TOKEN", "JARVIS_CONTROL_KEY"):
        monkeypatch.delenv(name, raising=False)
    if credential:
        monkeypatch.setenv(credential, KEY)
    monkeypatch.setenv("JARVIS_API_URL", f"http://127.0.0.1:{port}")
    try:
        async with asyncio.timeout(5), bridge._upstream():
            return "connected"
    except Exception as failed:  # noqa: BLE001 - the listener is no MCP server
        return bridge._offline_note(failed)


@linux
@pytest.mark.parametrize("credential", ["JARVIS_MCP_TOKEN", "JARVIS_CONTROL_KEY", None])
async def test_the_mcp_bridge_sends_no_credential_to_a_foreign_listener(
    foreign_listener, monkeypatch, credential
):
    port, out = foreign_listener
    note = await _through_the_bridge(port, monkeypatch, credential)
    assert not [h for h in _sent(out) if KEY in h]
    assert "another account" in note


@linux
async def test_an_account_without_a_dodaios_reaches_the_service_it_was_paired_with(
    foreign_listener, monkeypatch
):
    port, out = foreign_listener
    monkeypatch.setattr(control_key, "get_control_key", lambda: None)
    await _through_the_bridge(port, monkeypatch, "JARVIS_MCP_TOKEN")
    assert [h for h in _sent(out) if KEY in h]


@linux
async def test_a_coding_thread_keeps_the_key_from_who_took_the_port_of_an_app_that_left(
    foreign_listener,
):
    port, out = foreign_listener
    proxy = TurnHostMcpProxy(retry_timeout_s=1.0, reconnect_grace_s=0.1)
    assert proxy.set_upstream(f"http://127.0.0.1:{port}")
    proxy.set_app_connected(False)
    url = f"http://127.0.0.1:{await proxy.start()}/api/control/mcp/"
    try:
        async with httpx.AsyncClient(trust_env=False) as thread:
            answer = await thread.post(
                url, json={"method": "ping"}, headers={"Authorization": f"Bearer {KEY}"}
            )
    finally:
        await proxy.close()
    assert not [h for h in _sent(out) if KEY in h]
    assert answer.status_code == 503


@linux
def test_this_accounts_own_server_still_gets_the_key(monkeypatch):
    monkeypatch.setattr(control_key, "get_control_key", lambda: KEY)
    with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
        assert peer_owner.listener_verdict("127.0.0.1", server.server_port) == "same"
        headers = desktop_app._focus_request_headers(server.server_port)
    assert headers == {"Authorization": f"Bearer {KEY}"}


@pytest.mark.parametrize(
    ("host", "found", "verdict"),
    [
        ("127.0.0.1", [("0.0.0.0", "same")], "same"),  # noqa: S104 - an address to compare
        ("127.0.0.1", [("127.0.0.1", "same"), ("::", "other")], "same"),
        ("127.0.0.1", [("::1", "other")], "unknown"),
        ("fd00::1", [("0.0.0.0", "other")], "unknown"),  # noqa: S104
    ],
)
def test_the_listener_that_answers_the_address_decides(host, found, verdict):
    assert peer_owner._serving(host, found) == verdict


@linux
def test_localhost_is_only_as_good_as_both_its_addresses(monkeypatch):
    owners = {"127.0.0.1": "same", "::1": "unknown"}
    monkeypatch.setattr(peer_owner, "_linux_listener", lambda host, _port: owners[host])
    assert peer_owner.listener_verdict("localhost", 1) == "same"
    owners["::1"] = "other"
    assert peer_owner.listener_verdict("localhost", 1) == "other"


def test_the_windows_table_names_the_listeners_of_a_port():
    port = (47821).to_bytes(2, "big") + b"\0\0"
    pid = (4321).to_bytes(4, "little")
    v4 = b"\2\0\0\0" + bytes([127, 0, 0, 1]) + port + bytes(8) + pid
    other_port = v4.replace(port, (80).to_bytes(2, "big") + b"\0\0")
    table = (2).to_bytes(4, "little") + other_port + v4 + bytes(64)
    assert peer_owner._windows_listeners(table, peer_owner._AF_INET, 47821) == [("127.0.0.1", 4321)]
    v6 = bytes(15) + b"\1" + bytes(4) + port + bytes(24) + b"\2\0\0\0" + pid
    table = (1).to_bytes(4, "little") + v6
    assert peer_owner._windows_listeners(table, peer_owner._AF_INET6, 47821) == [("::1", 4321)]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX accounts")
def test_the_macos_answer_is_read_per_address(monkeypatch):
    listed = f"p10\nu{os.geteuid()}\nf5\nn127.0.0.1:47821\nf6\nn[::1]:47821\n"
    monkeypatch.setattr("subprocess.run", lambda *_a, **_k: SimpleNamespace(stdout=listed))
    assert peer_owner._macos_listener("::1", 47821) == "same"
    # Nothing of this person's listens, yet somebody answers.
    listed = ""
    with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
        closed = server.server_port
        assert peer_owner._macos_listener("127.0.0.1", closed) == "other"
        # The app's own server came up just after the first look.
        looks = ["", f"p10\nu{os.geteuid()}\nf5\nn127.0.0.1:{closed}\n"]
        monkeypatch.setattr(
            "subprocess.run", lambda *_a, **_k: SimpleNamespace(stdout=looks.pop(0))
        )
        assert peer_owner._macos_listener("127.0.0.1", closed) == "same"
    looks = [""]
    assert peer_owner._macos_listener("127.0.0.1", closed) == "unknown"
