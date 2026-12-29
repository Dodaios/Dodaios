"""Unit tests for zero-config remote access tunnels and their REST routes."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.computers.remote_tunnel import (
    RemoteTunnelError,
    RemoteTunnelManager,
    parse_tailscale_self_url,
    parse_trycloudflare_url,
)
from dodaios.ui.web import remote_tunnel_routes


class _FakeCloudflaredProc:
    """In-memory fake subprocess for cloudflared lifecycle tests."""

    def __init__(self, lines: list[str], *, exit_immediately: int | None = None) -> None:
        self.stdout = io.StringIO("\n".join(lines) + ("\n" if lines else ""))
        self._returncode: int | None = exit_immediately
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self.terminated = True
        self._returncode = 0

    def kill(self) -> None:
        self.killed = True
        self._returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        if self._returncode is None:
            self._returncode = 0
        return self._returncode


def test_parse_trycloudflare_url() -> None:
    banner = (
        "2026-12-11T08:00:00Z INF +------------------------------------------------------------+\n"
        "2026-12-11T08:00:00Z INF |  Your quick Tunnel has been created! Visit it at:         |\n"
        "2026-12-11T08:00:00Z INF |  https://silver-maple-42.trycloudflare.com               |\n"
        "2026-12-11T08:00:00Z INF +------------------------------------------------------------+\n"
    )
    assert parse_trycloudflare_url(banner) == "https://silver-maple-42.trycloudflare.com"
    assert parse_trycloudflare_url("no tunnel url yet") is None
    assert parse_trycloudflare_url("http://insecure.trycloudflare.com") is None


def test_parse_tailscale_self_url() -> None:
    raw = json.dumps({"Self": {"DNSName": "my-pc.tail9876.ts.net."}})
    assert parse_tailscale_self_url(raw) == "https://my-pc.tail9876.ts.net"
    assert parse_tailscale_self_url(json.dumps({"Self": {"DNSName": ""}})) is None
    assert parse_tailscale_self_url("not-json") is None


def test_available_providers_detection() -> None:
    mgr = RemoteTunnelManager(
        which=lambda name: "/usr/bin/cloudflared" if name == "cloudflared" else None,
    )
    st = mgr.status()
    assert st["running"] is False
    assert st["provider"] is None
    assert st["public_url"] is None
    assert st["available_providers"] == {"cloudflared": True, "tailscale_funnel": False}
    assert st["error"] is None


def test_cloudflared_start_and_stop_lifecycle() -> None:
    spawned_cmds: list[list[str]] = []
    procs: list[_FakeCloudflaredProc] = []

    def fake_popen(cmd: list[str]) -> _FakeCloudflaredProc:
        spawned_cmds.append(cmd)
        proc = _FakeCloudflaredProc(
            [
                "INF Starting tunnel",
                "INF | https://brisk-cedar-99.trycloudflare.com |",
            ]
        )
        procs.append(proc)
        return proc

    mgr = RemoteTunnelManager(
        which=lambda name: "/usr/local/bin/cloudflared" if name == "cloudflared" else None,
        popen=fake_popen,
        startup_wait_s=2.0,
    )

    started = mgr.start("cloudflared", port=8765)
    assert spawned_cmds == [
        ["/usr/local/bin/cloudflared", "tunnel", "--url", "http://127.0.0.1:8765"]
    ]
    assert started["running"] is True
    assert started["provider"] == "cloudflared"
    assert started["public_url"] == "https://brisk-cedar-99.trycloudflare.com"
    assert started["local_port"] == 8765
    assert started["error"] is None

    stopped = mgr.stop()
    assert procs[0].terminated is True
    assert stopped["running"] is False
    assert stopped["provider"] is None
    assert stopped["public_url"] is None


def test_cloudflared_missing_binary_sets_error() -> None:
    mgr = RemoteTunnelManager(which=lambda _name: None)
    with pytest.raises(RemoteTunnelError, match="cloudflared is not installed"):
        mgr.start("cloudflared", port=8765)
    st = mgr.status()
    assert st["running"] is False
    assert st["error"] and "cloudflared" in st["error"]


def test_tailscale_funnel_start_and_stop_lifecycle() -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], _timeout: float) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[1:] == ["funnel", "--bg", "9001"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="Funnel enabled\n", stderr="")
        if cmd[1:] == ["status", "--json"]:
            payload = json.dumps({"Self": {"DNSName": "studio-box.tail42.ts.net."}})
            return subprocess.CompletedProcess(cmd, 0, stdout=payload, stderr="")
        if cmd[1:] == ["funnel", "off"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected command: {cmd}")

    mgr = RemoteTunnelManager(
        which=lambda name: "/usr/bin/tailscale" if name == "tailscale" else None,
        run_cmd=fake_run,
    )

    started = mgr.start("tailscale_funnel", port=9001)
    assert started["running"] is True
    assert started["provider"] == "tailscale_funnel"
    assert started["public_url"] == "https://studio-box.tail42.ts.net"
    assert started["local_port"] == 9001
    assert started["error"] is None

    stopped = mgr.stop()
    assert stopped["running"] is False
    assert calls == [
        ["/usr/bin/tailscale", "funnel", "--bg", "9001"],
        ["/usr/bin/tailscale", "status", "--json"],
        ["/usr/bin/tailscale", "funnel", "off"],
    ]


def test_tailscale_missing_binary_and_invalid_provider() -> None:
    mgr = RemoteTunnelManager(which=lambda _name: None)
    with pytest.raises(RemoteTunnelError, match="tailscale is not installed"):
        mgr.start("tailscale_funnel", port=8765)
    with pytest.raises(RemoteTunnelError, match="Unsupported tunnel provider"):
        mgr.start("ngrok", port=8765)


def test_remote_tunnel_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_popen(_cmd: list[str]) -> _FakeCloudflaredProc:
        return _FakeCloudflaredProc(["https://route-test-1.trycloudflare.com"])

    mgr = RemoteTunnelManager(
        which=lambda name: "/usr/bin/cloudflared" if name == "cloudflared" else None,
        popen=fake_popen,
        startup_wait_s=2.0,
    )
    monkeypatch.setattr(remote_tunnel_routes, "get_remote_tunnel_manager", lambda: mgr)

    app = FastAPI()
    app.include_router(remote_tunnel_routes.router)
    client = TestClient(app, base_url="http://testserver:9876")

    res = client.get("/api/remote-tunnel/status")
    assert res.status_code == 200
    assert res.json()["running"] is False
    assert res.json()["available_providers"] == {"cloudflared": True, "tailscale_funnel": False}

    res = client.post(
        "/api/remote-tunnel/start",
        headers={"host": "testserver:9001"},
        json={"provider": "cloudflared", "port": 9001},
    )
    assert res.status_code == 400
    assert not mgr.status()["running"]

    res = client.post("/api/remote-tunnel/start", json={"provider": "cloudflared"})
    assert res.status_code == 200
    body: dict[str, Any] = res.json()
    assert body["running"] is True
    assert body["local_port"] == 9876
    assert body["public_url"] == "https://route-test-1.trycloudflare.com"

    res = client.post(
        "/api/remote-tunnel/start",
        json={"provider": "tailscale_funnel", "port": 9876},
    )
    assert res.status_code == 400
    assert "tailscale" in res.json()["detail"].lower()

    res = client.post("/api/remote-tunnel/stop")
    assert res.status_code == 200
    assert res.json()["running"] is False


async def test_an_app_action_opens_the_port_the_app_listens_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.app_actions.catalog import live_catalog
    from dodaios.core import runtime_refs
    from dodaios.plugins.tool.app_action import RunAppActionTool
    from dodaios.plugins.tool.app_command import _Runtime

    opened: list[int] = []
    manager = SimpleNamespace(start=lambda _provider, *, port: opened.append(port) or {})
    monkeypatch.setattr(remote_tunnel_routes, "get_remote_tunnel_manager", lambda: manager)
    app = FastAPI()
    app.include_router(remote_tunnel_routes.router)
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: app)
    monkeypatch.setattr("dodaios.app_actions.catalog._cache", {})
    [start] = [a.id for a in live_catalog().values() if a.path.endswith("/start")]
    call = {"action_id": start, "params": {"body": {"provider": "cloudflared"}}}
    tool = RunAppActionTool(_Runtime(lambda: app, lambda: None))
    for address, ports in ((None, []), ("http://127.0.0.1:47821", [47821])):
        monkeypatch.setattr(runtime_refs, "get_api_base_url", lambda address=address: address)
        result = await tool.execute(call, None)
        assert (result.success, opened) == (bool(ports), ports), result.error


@pytest.mark.parametrize("fails_to_spawn", [True, False])
def test_tunnel_status_never_echoes_local_process_details(fails_to_spawn: bool) -> None:
    marker = "private-local-diagnostic"

    def run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        if fails_to_spawn:
            raise OSError(marker)
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=marker)

    manager = RemoteTunnelManager(which=lambda _: "tailscale", run_cmd=run)
    with pytest.raises(RemoteTunnelError) as caught:
        manager.start("tailscale_funnel")
    assert caught.value.status_code == 500
    assert marker not in str(caught.value)
    assert marker not in str(manager.status())


def test_dead_tunnel_drops_its_old_public_url():
    process = _FakeCloudflaredProc(["https://example-test.trycloudflare.com"])
    manager = RemoteTunnelManager(which=lambda _: "test", popen=lambda _: process)
    assert manager.start("cloudflared")["public_url"]
    process.terminate()
    state = manager.status()
    assert not state["running"] and not state["public_url"] and state["error"]


def test_failed_funnel_stop_is_visible_and_blocks_replacement(monkeypatch):
    outcomes = iter([1, 1, 0])

    def command(cmd, _timeout):
        if cmd[1:] == ["funnel", "off"]:
            return subprocess.CompletedProcess(cmd, next(outcomes))
        return subprocess.CompletedProcess(cmd, 0, stdout="{}")

    manager = RemoteTunnelManager(which=lambda _: "test", run_cmd=command)
    monkeypatch.setattr(remote_tunnel_routes, "get_remote_tunnel_manager", lambda: manager)
    manager.start("tailscale_funnel")
    app = FastAPI()
    app.include_router(remote_tunnel_routes.router)
    with TestClient(app) as client:
        response = client.post("/api/remote-tunnel/stop")
        assert response.status_code == 502 and response.json()["running"]
        assert "Retry Stop" in response.json()["error"]
        with pytest.raises(RemoteTunnelError):
            manager.start("cloudflared")
        assert manager.status()["provider"] == "tailscale_funnel"
        assert not manager.stop()["running"]


class _FakeTailscale:
    """``tailscale`` with a funnel that outlives every process that asked for it."""

    def __init__(self) -> None:
        self.public = False
        self.calls: list[list[str]] = []
        self.hangs = False

    def __call__(self, cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        args = cmd[1:]
        self.calls.append(args)
        out = "{}"
        if args[:2] == ["funnel", "--bg"]:
            self.public = True
            if self.hangs:  # the daemon applied it, the command never came back
                raise subprocess.TimeoutExpired(cmd, timeout)
        elif args == ["funnel", "off"]:
            self.public = False
        elif args[:2] == ["funnel", "status"] and self.public:
            out = json.dumps({"AllowFunnel": {"box.example.ts.net:443": True}})
        elif args[:2] == ["status", "--json"]:
            out = json.dumps({"Self": {"DNSName": "box.example.ts.net."}})
        return subprocess.CompletedProcess(cmd, 0, out, "")


def test_the_next_start_shows_a_funnel_the_last_run_left_open(tmp_path) -> None:
    """The desktop ends in ``os._exit``; a crash or a kill runs no cleanup either."""
    cli, state = _FakeTailscale(), tmp_path / "computers" / "remote_tunnel.json"

    def app_start() -> RemoteTunnelManager:
        return RemoteTunnelManager(which=lambda _n: "tailscale", run_cmd=cli, state_path=state)

    app_start().start("tailscale_funnel", port=47821)

    second = app_start()
    status = second.status()
    assert (status["running"], status["provider"]) == (True, "tailscale_funnel")
    assert status["local_port"] == 47821 and "may still be public" in status["error"]
    assert second.stop()["running"] is False and cli.public is False
    assert app_start().status()["running"] is False

    app_start().start("tailscale_funnel", port=47821)
    cli.public = False  # closed by hand in the meantime
    assert app_start().status()["running"] is False


def test_the_next_start_closes_a_cloudflared_the_last_run_left_open(tmp_path) -> None:
    state = tmp_path / "remote_tunnel.json"
    script = "import time; print('https://left-1.trycloudflare.com', flush=True); time.sleep(60)"
    started: list[subprocess.Popen[str]] = []

    def popen(_cmd: list[str]) -> subprocess.Popen[str]:
        started.append(
            subprocess.Popen(  # noqa: S603 — this Python as a stand-in for cloudflared
                [sys.executable, "-c", script], stdout=subprocess.PIPE, text=True
            )
        )
        return started[-1]

    first = RemoteTunnelManager(which=lambda _n: "x", popen=popen, state_path=state)
    try:
        assert first.start("cloudflared")["running"]
        second = RemoteTunnelManager(which=lambda _n: "x", state_path=state)
        assert second.status()["running"] and second.status()["provider"] == "cloudflared"
        assert second.stop()["running"] is False
        assert started[0].wait(timeout=10) is not None
        assert not state.exists()
    finally:
        started[0].kill()


def test_a_note_that_cannot_be_written_does_not_lose_the_tunnel(tmp_path, monkeypatch) -> None:
    class Cloudflared:
        def __init__(self) -> None:
            self.pid = os.getpid()
            self.stdout = io.StringIO("https://full-disk-1.trycloudflare.com\n")
            self.ended = False

        def poll(self) -> int | None:
            return 0 if self.ended else None

        def terminate(self) -> None:
            self.ended = True

        def wait(self, timeout: float | None = None) -> int:
            return 0

    def full_disk(*_args: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("dodaios.computers.remote_tunnel.os.replace", full_disk)
    process = Cloudflared()
    manager = RemoteTunnelManager(
        which=lambda _n: "x", popen=lambda _cmd: process, state_path=tmp_path / "tunnel.json"
    )
    assert manager.start("cloudflared")["running"] is True
    assert manager.stop()["running"] is False and process.ended


@pytest.mark.parametrize(
    "note",
    [
        "[]",
        "null",
        "5",
        '{"provider": "tailscale_funnel", "port": "x"}',
        '{"provider": "cloudflared", "pid": 1e30, "created": 1}',
    ],
)
def test_a_damaged_note_does_not_break_the_tunnel_switch(tmp_path, note: str) -> None:
    cli, state = _FakeTailscale(), tmp_path / "remote_tunnel.json"
    state.write_text(note, encoding="utf-8")
    manager = RemoteTunnelManager(which=lambda _n: "tailscale", run_cmd=cli, state_path=state)
    assert manager.status()["running"] is False

    cli.public = True
    if "cloudflared" not in note:  # still public, whatever the note says
        state.write_text(note, encoding="utf-8")
        manager = RemoteTunnelManager(which=lambda _n: "tailscale", run_cmd=cli, state_path=state)
        assert manager.status()["running"] is True and manager.stop()["running"] is False


def test_a_funnel_whose_start_timed_out_is_closed_again(tmp_path) -> None:
    cli = _FakeTailscale()
    cli.hangs = True
    manager = RemoteTunnelManager(which=lambda _n: "tailscale", run_cmd=cli)
    with pytest.raises(RemoteTunnelError):
        manager.start("tailscale_funnel", port=47821)
    assert cli.public is False and manager.status()["running"] is False


async def test_a_tunnel_that_cannot_be_closed_does_not_stop_the_shutdown(monkeypatch) -> None:
    from dodaios.computers import remote_tunnel
    from dodaios.ui.web.server_parts import lifecycle

    def broken() -> None:
        raise subprocess.TimeoutExpired("tailscale", 5)

    monkeypatch.setattr(remote_tunnel, "shutdown_remote_tunnel", broken)
    await lifecycle._close_public_tunnel()
