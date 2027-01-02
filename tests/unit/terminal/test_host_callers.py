"""Who the processes that hold the app's terminals and turns take for the app.

Any program of the account can read their token, an agent's too. Every connection here comes
from a real program.
"""

from __future__ import annotations

import asyncio
import errno
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest

from dodaios.agent_chat import turn_host, turn_host_client
from dodaios.agent_chat.turn_host import TurnHost
from dodaios.core import calling_program
from dodaios.core.calling_program import ANYBODY, ASSISTANT_CALLER_ENV
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.terminal import pty_host, pty_host_client
from dodaios.terminal.pty_host import PtyHost
from dodaios.terminal.pty_host_client import _handshake

TOKEN = "test-token"  # noqa: S105 - a fixture value
AGENT = {ASSISTANT_CALLER_ENV: "assistant"}
#: What a process runs short of while the system still lists its connections.
_SHORT_OF_ANY_SYSTEM = (errno.EMFILE, errno.ENFILE, errno.ENOMEM, errno.ENOBUFS)

#: Says hello like the app and prints what comes back.
_HELLO = """
import json, os, socket
hello = {"op": "hello", "token": "test-token", "proto": 1, "rid": 0}
with socket.create_connection(("127.0.0.1", int(os.environ["PORT"])), 30) as line:
    line.sendall(json.dumps(hello).encode() + b"\\n")
    said = line.makefile().readline()
print("let in" if said and json.loads(said)["ok"] else "refused")
"""


@pytest.fixture(params=[PtyHost, TurnHost])
async def host(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Any]:
    rest = (tmp_path / "spool",) if request.param is TurnHost else ()
    running, state = request.param(TOKEN, *rest), tmp_path / "state.json"
    calling_program.can_look.cache_clear()  # each host decides when it starts, as in its process
    task = asyncio.create_task(running.serve(state))
    while not state.exists():
        assert not task.done()
        await asyncio.sleep(0.02)
    running.port = json.loads(state.read_text(encoding="utf-8"))["port"]
    yield running
    running._stop.set()
    await asyncio.wait_for(task, 10)
    calling_program.can_look.cache_clear()


async def _run(host: Any, code: str = _HELLO, **told: str) -> str:
    """What a program that a shell started prints, once it dropped what the shell was told."""
    script = (
        "import subprocess, sys, os\n"
        "env = {name: value for name, value in os.environ.items() if name[:7] != 'JARVIS_'}\n"
        "subprocess.run([sys.executable, '-c', sys.argv[1]], env=env, check=True)\n"
    )
    done = await asyncio.to_thread(
        subprocess.run, [sys.executable, "-c", script, code],
        env={**os.environ, "PORT": str(host.port), **told}, capture_output=True,
        encoding="utf-8", timeout=120, check=True, creationflags=NO_WINDOW_CREATIONFLAGS,
    )  # fmt: skip
    return str(done.stdout.strip())


@pytest.mark.usefixtures("environments_are_shown")
async def test_an_agents_program_does_not_get_the_terminals_and_the_turns(host: Any) -> None:
    app = await _handshake(host.port, TOKEN, 5.0)
    assert app is not None
    attached = host._client
    assert await _run(host, **AGENT) == "refused"
    assert host._client is attached and not attached.closed  # the app keeps its connection
    assert await _run(host) == "let in"  # the app after a restart: a program like any other
    app[1].close()


def _handled_by(host: Any) -> list[Any]:
    handled: list[Any] = []

    async def handle(_client: Any, frame: Any) -> None:
        handled.append(frame)

    host._handle = handle
    return handled


def _decided_by(
    host: Any, monkeypatch: pytest.MonkeyPatch, after: threading.Event | None = None
) -> list[bool]:
    """Whether the host took each caller for an agent's, as it looks once ``after`` is set."""
    module = sys.modules[type(host).__module__]
    an_agents, decided = module.an_agents, []

    def looks(line: Any) -> bool:
        if after is not None:
            after.wait(60)
        decided.append(an_agents(line))
        return bool(decided[-1])

    monkeypatch.setattr(module, "an_agents", looks)
    return decided


async def _until(done: Callable[[], object]) -> None:
    for _ in range(3000):
        if done():
            return
        await asyncio.sleep(0.01)


@pytest.mark.parametrize("looks", ["at once", "once it has gone"])
async def test_one_that_does_not_wait_gets_nothing_done(
    host: Any, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest, looks: str
) -> None:
    if looks == "at once":  # it may still be there, and is known by what it was started with
        request.getfixturevalue("environments_are_shown")
    hasty = _HELLO.replace("said = line.makefile().readline()", """
    line.sendall(b'{"op": "list"}\\n'); said = ""
""".strip())
    handled, gone = _handled_by(host), threading.Event()
    decided = _decided_by(host, monkeypatch, gone if looks == "once it has gone" else None)
    await _run(host, hasty, **AGENT)
    gone.set()
    await _until(lambda: decided)
    assert (decided, handled) == ([True], [])


async def _asks(host: Any, listed: Any) -> Any:
    """What the host answers a hello and a request that stay on the line, where the system
    lists that line as ``listed(here, there)`` says; ``None`` when it closes the line."""
    reader, writer = await asyncio.open_connection("127.0.0.1", host.port)
    listed(writer.get_extra_info("sockname")[:2], writer.get_extra_info("peername")[:2])
    hello = {"op": "hello", "token": TOKEN, "proto": 1, "rid": 0}
    writer.write(json.dumps(hello).encode() + b'\n{"op": "list"}\n')
    try:
        said = await asyncio.wait_for(reader.readline(), 30)
    finally:
        writer.close()
    return json.loads(said) if said else None


def _no_files(*_: Any) -> list[Any]:
    raise OSError(errno.EMFILE, "Too many open files")


def _no_memory(*_: Any) -> list[Any]:
    raise MemoryError


def _gone(*_: Any) -> list[Any]:
    raise FileNotFoundError(errno.ENOENT, "No such file or directory", "/proc/net/tcp")


def _no_fds(*_: Any) -> list[Any]:
    """What psutil on macOS raises for a program that has no files open."""
    raise RuntimeError("proc_pidinfo(PROC_PIDLISTFDS) 2/2 syscall failed")


def _denied(*_: Any) -> list[Any]:
    raise psutil.AccessDenied()


@pytest.mark.parametrize(
    "leaves",
    [
        "after it closed",
        "before it is named",
        "before it is asked, program by program",
        "while the host has no files left",
        "while the host has no memory left",
        "after the list went away",
    ],
)
async def test_one_the_host_cannot_find_gets_nothing_done(
    host: Any, monkeypatch: pytest.MonkeyPatch, leaves: str
) -> None:
    """The system lists the line as closed, or as open under a program that has ended, or
    shows this account its own programs one by one (macOS) and none holds it any more, or
    cannot be read because the host has run out of files or memory, or is gone: it decided when
    it started that this system lists connections."""
    handled, decided = _handled_by(host), _decided_by(host, monkeypatch)
    monkeypatch.setattr(calling_program, "_CALLED", [])
    with _waits() as ended:
        ended.kill()
        ended.wait()
        status = "FIN_WAIT2" if leaves == "after it closed" else "ESTABLISHED"

        def listed(here: tuple[str, int], there: tuple[str, int]) -> None:
            line = SimpleNamespace(laddr=here, raddr=there, status=status, pid=ended.pid)
            if leaves.startswith(("while the host has no", "after the list")):
                fails = {
                    "while the host has no files left": _no_files,
                    "while the host has no memory left": _no_memory,
                }.get(leaves, _gone)
                monkeypatch.setattr(psutil.Process, "net_connections", fails)
                monkeypatch.setattr(psutil, "net_connections", fails)
            elif leaves.endswith("program by program"):
                monkeypatch.setattr(psutil, "net_connections", _denied)
                monkeypatch.setattr(psutil, "pids", lambda: [ended.pid])
                calling_program.can_look.cache_clear()  # a host that starts there looks too
            else:
                monkeypatch.setattr(psutil, "net_connections", lambda kind: [line])

        assert (await _asks(host, listed), decided, handled) == (None, [True], [])


#: Says hello and asks for the list at once, then waits for the answer.
_ASKS = _HELLO.replace('b"\\n")', 'b"\\n" + b\'{"op": "list"}\\n\')')


@pytest.mark.parametrize(
    "goes",
    [
        "nowhere",
        "nowhere, beside a program with no files open",
        "away while its start is read",
        "unread while the host has no files left",
        "off the line once it is read",
        "closed once it is read",
        "away once it is read",
    ],
)
async def test_one_the_host_cannot_read_to_the_end_gets_nothing_done(
    host: Any, monkeypatch: pytest.MonkeyPatch, goes: str
) -> None:
    """A program the system names, and that waits for the answer."""
    handled, decided = _handled_by(host), _decided_by(host, monkeypatch)
    read, environ = calling_program.environments, psutil.Process.environ
    listed = psutil.Process.net_connections
    with _waits(_ASKS) as program:

        def environment(self: psutil.Process) -> dict[str, str]:
            if self.pid == program.pid and goes == "away while its start is read":
                raise psutil.NoSuchProcess(self.pid)
            if self.pid == program.pid and goes.startswith("unread"):
                _no_files()
            return environ(self)

        def lines(self: psutil.Process, kind: str = "inet") -> list[Any]:
            if self.pid == os.getpid() and goes.endswith("no files open"):
                _no_fds()
            found = listed(self, kind)
            if self.pid == program.pid and goes == "off the line once it is read":
                return [line._replace(status=psutil.CONN_FIN_WAIT2) for line in found]
            return [] if self.pid == program.pid and goes == "closed once it is read" else found

        def then_away(pid: int, **how: Any) -> list[Any]:
            found = read(pid, **how)
            program.kill()
            program.wait()
            return found

        monkeypatch.setattr(psutil.Process, "environ", environment)
        monkeypatch.setattr(psutil.Process, "net_connections", lines)
        if goes == "away once it is read":
            monkeypatch.setattr(calling_program, "environments", then_away)
        if goes.endswith("no files open"):  # macOS stops at it, and then asks program by program
            monkeypatch.setattr(calling_program, "_CALLED", [])
            monkeypatch.setattr(psutil, "net_connections", _no_fds)
            monkeypatch.setattr(psutil, "pids", lambda: [os.getpid(), program.pid])
        said = await _says(program, host.port)
    await _until(lambda: decided and (decided[0] or handled))
    if goes.startswith("nowhere"):
        assert (said, decided, handled) == (["let in"], [False], [{"op": "list"}])
    else:
        assert (decided, handled) == ([True], [])


async def test_where_the_system_lists_no_connections_nobody_is_looked_at(
    host: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_table(*_: Any) -> list[Any]:
        raise NotImplementedError("no such table")

    decided = _decided_by(host, monkeypatch)
    monkeypatch.setattr(psutil.Process, "net_connections", no_table)
    monkeypatch.setattr(psutil, "net_connections", no_table)
    calling_program.can_look.cache_clear()  # as on a host that starts there
    try:
        said = await _asks(host, lambda here, there: None)
    finally:
        calling_program.can_look.cache_clear()
    assert (said["ok"], decided) == (True, [False])


@pytest.mark.parametrize(
    ("fails", "own", "looks"),
    [
        (psutil.AccessDenied(), psutil.AccessDenied(), True),  # macOS: program by program
        *((OSError(short, os.strerror(short)), None, True) for short in _SHORT_OF_ANY_SYSTEM),
        (MemoryError(), MemoryError(), True),
        (RuntimeError("one program has no files open"), None, True),  # macOS stops at it
        (FileNotFoundError(errno.ENOENT, "No such file", "/proc/net/tcp"), None, False),
        (NotImplementedError("no such table"), NotImplementedError("no such table"), False),
    ],
)
def test_only_a_system_without_the_list_has_a_host_look_at_nobody(
    monkeypatch: pytest.MonkeyPatch, fails: BaseException, own: BaseException | None, looks: bool
) -> None:
    """A host that starts short of files or memory still looks, and refuses whom it cannot
    read; ``own`` is what listing the host's own connections raises."""

    def table(kind: str) -> list[Any]:
        raise fails

    def its_own(self: psutil.Process, kind: str = "inet") -> list[Any]:
        if own is not None:
            raise own
        return []

    monkeypatch.setattr(psutil, "net_connections", table)
    monkeypatch.setattr(psutil.Process, "net_connections", its_own)
    calling_program.can_look.cache_clear()
    try:
        assert calling_program.can_look() is looks
    finally:
        calling_program.can_look.cache_clear()


@contextmanager
def _waits(code: str = _HELLO, **told: str) -> Iterator[subprocess.Popen[str]]:
    """A program that runs ``code`` with the first line it is told as the ``PORT``."""
    code = "import os; os.environ['PORT'] = input()\n" + code
    with subprocess.Popen(
        [sys.executable, "-c", code], env={**os.environ, **told}, encoding="utf-8",
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=NO_WINDOW_CREATIONFLAGS,
    ) as program:  # fmt: skip
        try:
            yield program
        finally:
            program.kill()


async def _says(program: subprocess.Popen[str], port: int) -> list[str]:
    said, _ = await asyncio.to_thread(program.communicate, f"{port}\n", 60)
    return said.split("\n")[:-1]


@contextmanager
def _process(module: Any, folder: Path, app: str) -> Iterator[int]:
    """A host as the app runs it: a process of its own. Yields its port."""
    state = folder / "state.json"
    argv = [sys.executable, "-m", module.__name__, "--state", str(state), "--app", app]
    argv += ["--spool", str(folder / "spool")] if module is turn_host else []
    with subprocess.Popen(
        argv, env={**os.environ, module.TOKEN_ENV: TOKEN}, creationflags=NO_WINDOW_CREATIONFLAGS
    ) as program:
        try:
            while not state.exists():
                assert program.poll() is None, "the host did not start"
                time.sleep(0.02)
            yield int(json.loads(state.read_text(encoding="utf-8"))["port"])
        finally:
            program.kill()


@pytest.mark.parametrize("module", [pty_host, turn_host])
async def test_a_host_knows_what_its_app_remembers(
    module: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A program an agent's shell became shows no mark; the app knows it by its process id."""
    monkeypatch.setattr(calling_program, "_TOLD", {})
    attach = {pty_host: pty_host_client._manager_from, turn_host: turn_host_client._client_from}
    with _process(module, tmp_path, "") as port, _waits() as before, _waits() as later:
        calling_program.remember(before.pid, AGENT)
        found = await _handshake(port, TOKEN, 10.0)
        assert found is not None
        app: Any = attach[module](*found)
        calling_program.remember(later.pid, AGENT)
        await app._request({"op": "ping"})  # answered after what was said before it
        for agents in (before, later):
            assert await _says(agents, port) == ["refused"]
        assert app.connected
        app.detach()


@pytest.mark.usefixtures("environments_are_shown")
@pytest.mark.parametrize("module", [pty_host, turn_host])
async def test_an_app_that_an_agent_started_gets_its_own_host(module: Any, tmp_path: Path) -> None:
    """Its other programs do not, unless it is a copy to try something out."""
    and_below = f"{_HELLO}\nimport subprocess, sys\n" + (
        f"print(subprocess.check_output([sys.executable, '-c', {_HELLO!r}], text=True), end='')\n"
    )
    with _waits(and_below, **AGENT) as app, _waits(**AGENT) as another:
        with _process(module, tmp_path, str(app.pid)) as port:
            assert await _says(app, port) == ["let in", "refused"]
            assert await _says(another, port) == ["refused"]
    copy = tmp_path / "copy"
    copy.mkdir()
    with _process(module, copy, ANYBODY) as port, _waits(**AGENT) as another:
        assert await _says(another, port) == ["let in"]


@pytest.mark.parametrize(("copy", "said"), [(False, str(os.getpid())), (True, ANYBODY)])
def test_the_app_says_who_it_is_when_it_starts_a_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, copy: bool, said: str
) -> None:
    from dodaios.desktop_shell import relauncher

    started: list[list[str]] = []
    monkeypatch.setattr(pty_host_client, "an_agents_copy", lambda: copy)
    monkeypatch.setattr(
        pty_host_client, "_start_host_windows", lambda argv, *_: started.append(argv) or True
    )
    monkeypatch.setattr(relauncher, "spawn_detached", lambda argv, **_: started.append(argv))
    assert pty_host_client._start_host(tmp_path / "s.json", TOKEN, log_path=tmp_path / "h.log")
    [argv] = started
    assert argv[argv.index("--app") + 1] == said
