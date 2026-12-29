"""The web servers of a folder, against real processes on real ports."""

from __future__ import annotations

import datetime
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide import dev_servers
from dodaios.agentic_ide.dev_servers import DevServers, UnknownServer
from dodaios.agentic_ide.resource_usage import AgentSignature
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.ui.web import agentic_ide_resources_routes as routes

posix = pytest.mark.skipif(sys.platform == "win32", reason="uses a POSIX shell")
Start = Callable[..., subprocess.Popen[bytes]]
Web = Callable[[int], list[str]]


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def answers(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def until(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < deadline, what
        time.sleep(0.05)


@pytest.fixture
def start() -> Iterator[Start]:
    running: list[subprocess.Popen[bytes]] = []

    def launch(argv: list[str], cwd: Path, *ports: int) -> subprocess.Popen[bytes]:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        running.append(process)
        for port in ports:
            until(lambda port=port: answers(port), f"port {port} never opened")
        return process

    yield launch
    import psutil

    from dodaios.core.process_tree import end_trees

    alive = [psutil.Process(one.pid) for one in running if one.poll() is None]
    end_trees(alive)
    for one in running:
        one.wait(timeout=10)


@pytest.fixture(scope="module")
def web(tmp_path_factory: pytest.TempPathFactory) -> Web:
    """The command of a web server that listens at once, which ``http.server`` does not."""
    script = tmp_path_factory.mktemp("bin") / "page_server.py"
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(Path(__file__).parents[3])!r})\n"
        "from http.server import SimpleHTTPRequestHandler\n"
        "from tests.fakes.loopback_http import LoopbackHTTPServer\n"
        "address = ('127.0.0.1', int(sys.argv[1]))\n"
        "LoopbackHTTPServer(address, SimpleHTTPRequestHandler).serve_forever()\n",
        encoding="utf-8",
    )
    return lambda port: [sys.executable, str(script), str(port)]


def test_a_folders_server_is_listed_there_and_stopped_from_there(
    start: Start, web: Web, tmp_path: Path
) -> None:
    inner, elsewhere = tmp_path / "shop" / "web", tmp_path / "shop-two"
    inner.mkdir(parents=True)
    elsewhere.mkdir()
    port, other = free_port(), free_port()
    process = start(web(port), inner, port)
    start(web(other), elsewhere, other)
    servers = DevServers()

    (row,) = servers.list(str(tmp_path / "shop"))
    assert (row["port"], row["url"], row["name"]) == (
        port,
        f"http://localhost:{port}",
        "page_server",
    )
    assert abs(row["since_ms"] / 1000 - time.time()) < 60

    assert servers.stop(row["id"]) is True
    until(lambda: process.poll() is not None, "the server was not ended")
    assert servers.list(str(tmp_path / "shop")) == []
    assert answers(other)
    with pytest.raises(UnknownServer):
        servers.stop(row["id"])


def test_another_folders_server_on_the_same_port_does_not_fail_a_stop(
    start: Start, web: Web, tmp_path: Path
) -> None:
    ours, theirs = tmp_path / "ours", tmp_path / "theirs"
    ours.mkdir()
    theirs.mkdir()
    port = free_port()
    process = start(web(port), ours, port)
    other = start([sys.executable, "-c", "input()"], theirs)
    servers = DevServers(
        listeners=lambda: [
            dev_servers.Listener(other.pid, port, "::1"),
            *([dev_servers.Listener(process.pid, port, "127.0.0.1")] if answers(port) else []),
        ]
    )
    (row,) = servers.list(str(ours))
    assert servers.stop(row["id"]) is True


def test_a_worktree_inside_the_folder_keeps_its_servers_to_itself(
    start: Start, web: Web, tmp_path: Path
) -> None:
    worktree, clone = tmp_path / "trees" / "fix", tmp_path / "api"
    (worktree / "web").mkdir(parents=True)
    (worktree / ".git").write_text(f"gitdir: {tmp_path}/.git/worktrees/fix\n", encoding="utf-8")
    (clone / ".git").mkdir(parents=True)
    theirs, ours = free_port(), free_port()
    start(web(theirs), worktree / "web", theirs)
    start(web(ours), clone, ours)
    servers = DevServers()
    assert [row["port"] for row in servers.list(str(tmp_path))] == [ours]
    assert [row["port"] for row in servers.list(str(worktree))] == [theirs]


def test_only_web_servers_count_and_each_port_is_asked_once(
    start: Start, web: Web, tmp_path: Path
) -> None:
    quiet, page = free_port(), free_port()
    greets = (
        f"import socket;s=socket.create_server(('127.0.0.1',{quiet}))\n"
        "while True:\n c,_=s.accept();c.sendall(b'220 mail ready\\r\\n');c.close()"
    )
    start([sys.executable, "-c", greets], tmp_path, quiet)
    start(web(page), tmp_path, page)
    asked: list[int] = []

    def ask(host: str, port: int) -> str | None:
        asked.append(port)
        return dev_servers.probe(host, port)

    servers = DevServers(ask=ask)
    for _ in range(3):
        assert [row["port"] for row in servers.list(str(tmp_path))] == [page]
    assert sorted(asked) == sorted([quiet, page])


@posix
def test_the_command_around_a_server_goes_on_with_what_it_has_left(
    start: Start, web: Web, tmp_path: Path
) -> None:
    one, two = free_port(), free_port()
    script = f"{' '.join(web(one))} & {' '.join(web(two))} & wait $!; echo done > after; exit 0"
    shell = start(["sh", "-c", script], tmp_path, one, two)
    servers = DevServers()
    first, second = sorted(servers.list(str(tmp_path)), key=lambda row: row["port"] == two)

    assert servers.stop(first["id"])
    assert not answers(one) and answers(two) and shell.poll() is None
    assert servers.stop(second["id"])
    until(lambda: shell.poll() is not None, "the command never went on")
    assert (tmp_path / "after").exists()


def test_a_server_without_a_name_is_called_after_what_started_it(
    start: Start, web: Web, tmp_path: Path
) -> None:
    port = free_port()
    (tmp_path / "devtool.py").write_text(
        "import subprocess,sys\n"
        "code = 'import runpy,sys;sys.argv=sys.argv[1:];runpy.run_path(sys.argv[0])'\n"
        f"subprocess.run([sys.executable, '-c', code, *{web(port)[1:]!r}])\n",
        encoding="utf-8",
    )
    start([sys.executable, "devtool.py"], tmp_path, port)
    (row,) = DevServers().list(str(tmp_path))
    assert row["name"] == "devtool"


@posix
def test_a_reloader_that_holds_the_port_is_stopped_as_well(start: Start, tmp_path: Path) -> None:
    port = free_port()
    (tmp_path / "reload.py").write_text(
        "import socket,subprocess,sys\n"
        f"s=socket.create_server(('127.0.0.1',{port}));s.set_inheritable(True)\n"
        "code='''import socket,sys\\ns=socket.socket(fileno=int(sys.argv[1]))\\n"
        "while True:\\n c,_=s.accept();c.recv(999);"
        "c.sendall(b\"HTTP/1.1 200 OK\\\\r\\\\n\\\\r\\\\n\");c.close()'''\n"
        "n=s.fileno()\n"
        "while True: subprocess.run([sys.executable,'-c',code,str(n)],pass_fds=[n])\n",
        encoding="utf-8",
    )
    process = start([sys.executable, "reload.py"], tmp_path, port)
    servers = DevServers()
    until(lambda: len(servers.list(str(tmp_path))) == 1, "the server is not listed")
    assert servers.stop(servers.list(str(tmp_path))[0]["id"])
    until(lambda: process.poll() is not None, "the reloader lives on")
    assert not answers(port)


@pytest.mark.parametrize(
    ("name", "cmdline"),
    [
        ("python", ("python", "-m", "dodaios.ui.web.launcher", "--headless")),
        ("Dodaios.exe", (r"C:\Apps\Dodaios\Dodaios.exe", "--turn-host")),
        ("claude", ("claude", "--print")),
        ("node", ("node", "/usr/lib/node_modules/@acme/claude-code/cli.js")),
        ("node", ("node", "/x/node_modules/@playwright/mcp/cli.js", "--port", "9000")),
        ("chrome", ("chrome", "--remote-debugging-port=9222")),
    ],
)
def test_the_app_and_the_agents_are_never_listed(
    name: str, cmdline: tuple[str, ...], tmp_path: Path
) -> None:
    folder = os.path.normcase(os.path.realpath(tmp_path))
    servers = DevServers(
        listeners=lambda: [dev_servers.Listener(1, 4000, "127.0.0.1")], ask=lambda *_: "http"
    )
    servers._about = lambda pid: dev_servers._Facts(name, cmdline, folder, 1.0)  # type: ignore[method-assign]
    assert servers.list(folder, [AgentSignature("claude", "Claude Code", ("claude",))]) == []


@pytest.mark.parametrize(
    ("script", "listed"),
    [
        ("mcp-dashboard/node_modules/.bin/vite", ["vite"]),
        ("mcp-dashboard/node_modules/@playwright/mcp/cli.js", []),
    ],
)
def test_what_the_project_is_called_does_not_hide_its_server(
    script: str, listed: list[str], tmp_path: Path
) -> None:
    root = os.path.normcase(os.path.realpath(tmp_path))
    folder = os.path.join(root, "mcp-dashboard", "apps", "web")
    command = ("node", os.path.join(root, *script.split("/")))
    servers = DevServers(
        listeners=lambda: [dev_servers.Listener(1, 4000, "127.0.0.1")], ask=lambda *_: "http"
    )
    servers._about = lambda pid: dev_servers._Facts("node", command, folder, 1.0)  # type: ignore[method-assign]
    assert [row["name"] for row in servers.list(folder)] == listed


def test_a_self_signed_https_server_is_known_by_its_scheme(tmp_path: Path) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "server.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + cert.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    listener = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:  # the test closed it
                return
            try:
                context.wrap_socket(connection, server_side=True).close()
            except OSError:  # plain text, or a client that does not trust it
                connection.close()

    threading.Thread(target=serve, daemon=True).start()
    try:
        assert dev_servers.probe("127.0.0.1", listener.getsockname()[1]) == "https"
    finally:
        listener.close()


def test_the_route_reads_the_threads_folder_and_only_this_computer_stops(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sessions = {
        "here": SimpleNamespace(cwd=str(tmp_path), computer_id=""),
        "away": SimpleNamespace(cwd="/srv/shop", computer_id="build-box"),
    }
    calls: list[tuple[str, ...]] = []

    class Fake:
        def list(self, folder: str, signatures: object) -> list[dict[str, object]]:
            calls.append(("list", folder))
            return [{"id": "1:2:3"}]

        def stop(self, handle: str, signatures: object) -> bool:
            calls.append(("stop", handle))
            if handle != "1:2:3":
                raise UnknownServer(handle)
            return True

    monkeypatch.setattr(routes, "_servers", Fake())
    app = FastAPI()
    app.state.agent_chat = SimpleNamespace(store=SimpleNamespace(get_session=sessions.get))
    app.include_router(routes.router)
    base = "/api/agentic-ide/resources/servers"
    with TestClient(app) as client:
        here = client.get(base, params={"session_id": "here"}).json()
        assert here == {"available": True, "local": False, "servers": [{"id": "1:2:3"}]}
        away = client.get(base, params={"session_id": "away"}).json()
        assert away == {"available": False, "local": False, "servers": []}
        assert client.get(base, params={"session_id": "gone"}).status_code == 404
        assert client.post(f"{base}/stop", json={"id": "1:2:3"}).status_code == 403
        monkeypatch.setattr(routes, "is_loopback_request", lambda _scope: True)
        assert client.post(f"{base}/stop", json={"id": "1:2:3"}).json() == {"stopped": True}
        assert client.post(f"{base}/stop", json={"id": "9:9:9"}).status_code == 404
    assert calls == [("list", str(tmp_path)), ("stop", "1:2:3"), ("stop", "9:9:9")]
