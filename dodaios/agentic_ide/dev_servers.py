"""The web servers that run out of a thread's folder, and how to stop one.

A dev server belongs to a folder when its process works in it. That holds
whoever started it (the agent, the terminal drawer, a terminal outside the
app), after the turn that started it has ended and after this app restarted,
which a process tree does not. Threads that share a checkout share its servers,
the way they share its shells.

Only what answers HTTP is listed, so a database or a language server is not.
Never listed, and so never stopped: this app's own processes, coding CLIs, MCP
servers, and whatever runs in another worktree that lies inside the folder.

Nothing runs between requests. What a process is and what it answers is asked
once per process and port.
"""

from __future__ import annotations

import os
import socket
import ssl
import sys
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.agentic_ide.resource_usage import (
    INTERPRETERS,
    LAUNCHERS,
    SHELLS,
    AgentSignature,
    describe,
    stem,
)
from dodaios.core.process_tree import end_trees

_APP_PACKAGE = __name__.split(".")[0]
#: Requests this close together share one reading of the machine's open ports.
LISTENERS_EVERY_S = 2.0
#: How long a server may take to answer before it is asked again next time.
PROBE_TIMEOUT_S = 1.0
#: A port that answered something else than HTTP is asked again after this long.
SILENT_FOR_S = 30.0
#: Servers named for one folder.
MAX_SERVERS = 20
#: A reloader can hold the port after its worker ended; then it is stopped as well.
STOP_ROUNDS = 3
#: How far up a server is asked for a better name than "node".
NAME_DEPTH = 4
#: Kinds of process (:func:`resource_usage.describe`) that are an agent or an agent's tool.
_TOOLS = frozenset({"mcp", "subagent", "browser"})
#: A ping for the server itself: no page is built for it.
_PING = "OPTIONS * HTTP/1.1\r\nHost: localhost:{port}\r\nConnection: close\r\n\r\n"


@dataclass(frozen=True, slots=True)
class Listener:
    """One process that takes connections on one port."""

    pid: int
    port: int
    host: str


@dataclass(frozen=True, slots=True)
class _Known:
    """A server the last listing named: what a stop may act on."""

    pid: int
    created: float
    port: int
    folder: str


@dataclass(frozen=True, slots=True)
class _Facts:
    name: str
    cmdline: tuple[str, ...]
    cwd: str
    created: float


class UnknownServer(LookupError):
    """The handle is not one of a server the app listed."""


def read_listeners() -> list[Listener]:
    """Every process of this person that listens on a TCP port."""
    import psutil

    found: list[Any] = []
    if sys.platform == "darwin":
        # macOS answers for the whole machine only to a privileged caller.
        for process in psutil.process_iter():
            try:
                found += [(process.pid, item) for item in process.net_connections(kind="tcp")]
            except (psutil.Error, OSError):  # another person's process, or one that just ended
                continue
    else:
        found = [(item.pid, item) for item in psutil.net_connections(kind="tcp")]
    listeners: dict[tuple[int, int], Listener] = {}
    for pid, item in found:
        if pid and item.laddr and item.status == psutil.CONN_LISTEN:
            # IPv4 and IPv6 of one server are one line.
            key = (int(pid), int(item.laddr.port))
            listeners.setdefault(key, Listener(*key, str(item.laddr.ip)))
    return list(listeners.values())


def _reach(host: str) -> str:
    """The address to connect to for one a server listens on."""
    if host in {"0.0.0.0", ""}:  # noqa: S104 - compared with, never bound to
        return "127.0.0.1"
    return "::1" if host == "::" else host


def probe(host: str, port: int) -> str | None:
    """``http`` or ``https`` for a web server, "" for anything else, ``None`` for no answer yet."""
    where = (_reach(host), port)
    try:
        with socket.create_connection(where, timeout=PROBE_TIMEOUT_S) as connection:
            connection.sendall(_PING.format(port=port).encode("ascii"))
            answer = connection.recv(1024)
            if answer.startswith(b"HTTP/"):
                # A debugger's and a hot-reload socket speak HTTP only to say no.
                sockets_only = b" 426 " in answer[:16] or b"WebSockets request" in answer
                return "" if sockets_only else "http"
    except TimeoutError:  # busy building its first page: asked again
        return None
    except OSError:  # it hung up on plain text: maybe TLS
        answer = b""
    if answer and answer[:1] != b"\x15":  # not a TLS alert
        return ""
    # Trusts no certificate: that the server shows one is all there is to learn.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        with (
            socket.create_connection(where, timeout=PROBE_TIMEOUT_S) as connection,
            context.wrap_socket(connection, server_hostname="localhost"),
        ):
            return "https"
    except ssl.SSLCertVerificationError:  # a self-signed certificate is still a TLS server
        return "https"
    except OSError:  # ssl.SSLError is one
        return ""


def _is_app(name: str, cmdline: Sequence[str]) -> bool:
    """One of this app's own processes, whichever instance it belongs to."""
    words = [*cmdline[:5]]
    modules = [after for word, after in zip(words, words[1:], strict=False) if word == "-m"]
    if any(module.split(".")[0] == _APP_PACKAGE for module in modules):
        return True
    return any(stem(word).startswith(_APP_PACKAGE) for word in (name, *words[:2]))


def _other_worktree(cwd: str, folder: str) -> bool:
    """Whether ``cwd`` lies in a Git worktree of its own somewhere below ``folder``."""
    place = Path(cwd)
    while str(place) != folder and place != place.parent:
        mark = place / ".git"
        try:
            if mark.is_file():
                target = mark.read_text(encoding="utf-8", errors="replace")
                return "/worktrees/" in target.replace("\\", "/")
        except OSError:  # unreadable: nothing says that it is another worktree
            logger.debug("Dev servers: {} is unreadable", mark)
        place = place.parent
    return False


def _real(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _inside(cwd: str, folder: str) -> bool:
    return cwd == folder or cwd.startswith(folder.rstrip(os.sep) + os.sep)


def _apart(word: str, folder: str) -> str:
    """A path without what it shares with ``folder``.

    What a project is called says nothing about its programs: Vite in a folder
    named ``mcp-dashboard`` is no MCP server.
    """
    if not os.path.isabs(word):
        return word
    try:
        shared = os.path.commonpath([os.path.normcase(word), folder])
    except ValueError:  # on another drive, so they share nothing
        return word
    return word[len(shared) :].lstrip("\\/")


def _describe(
    facts: _Facts, folder: str, signatures: Sequence[AgentSignature] = ()
) -> tuple[str, str]:
    """``(category, label)`` of a process, by what it runs and not by where the project lies."""
    cmdline = [_apart(word, folder) for word in facts.cmdline]
    return describe(facts.name, cmdline, signatures)[:2]


class DevServers:
    """The web servers of a folder, read on request."""

    def __init__(
        self,
        *,
        listeners: Callable[[], list[Listener]] = read_listeners,
        ask: Callable[[str, int], str | None] = probe,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._read = listeners
        self._ask = ask
        self._clock = clock
        self._lock = threading.Lock()
        self._listeners: list[Listener] = []
        self._read_at = float("-inf")
        self._facts: dict[int, _Facts] = {}
        #: (pid, created, port) -> (scheme, when it was asked)
        self._answers: dict[tuple[int, float, int], tuple[str, float]] = {}
        self._known: dict[str, _Known] = {}

    # ------------------------------------------------------------ reading
    def _current(self, *, fresh: bool = False) -> list[Listener]:
        now = self._clock()
        if fresh or now - self._read_at >= LISTENERS_EVERY_S:
            self._listeners = self._read()
            self._read_at = now
            alive = {item.pid for item in self._listeners}
            self._facts = {pid: facts for pid, facts in self._facts.items() if pid in alive}
            self._answers = {key: seen for key, seen in self._answers.items() if key[0] in alive}
        return self._listeners

    def _about(self, pid: int) -> _Facts | None:
        import psutil

        try:
            process = psutil.Process(pid)
            created = process.create_time()
            known = self._facts.get(pid)
            if known is None or known.created != created:
                known = _Facts(
                    process.name(), tuple(process.cmdline()), _real(process.cwd()), created
                )
                self._facts[pid] = known
            return known
        except (psutil.Error, OSError):  # it ended, or belongs to another person
            return None

    def _of_folder(
        self, folder: str, signatures: Sequence[AgentSignature], *, fresh: bool = False
    ) -> list[tuple[Listener, _Facts]]:
        """The folder's listeners that are nobody's tool: candidates, not yet asked."""
        rows: list[tuple[Listener, _Facts]] = []
        for item in self._current(fresh=fresh):
            facts = self._about(item.pid) if item.pid != os.getpid() else None
            if facts is None or not self._stoppable(facts, folder, signatures):
                continue
            if not _other_worktree(facts.cwd, folder):
                rows.append((item, facts))
        return rows

    @staticmethod
    def _stoppable(facts: _Facts, folder: str, signatures: Sequence[AgentSignature]) -> bool:
        """It works in the folder and is neither this app nor an agent or an agent's tool."""
        kind = _describe(facts, folder, signatures)[0]
        return (
            _inside(facts.cwd, folder)
            and kind not in _TOOLS
            and not _is_app(facts.name, facts.cmdline)
        )

    def _answered(self, rows: list[tuple[Listener, _Facts]]) -> dict[tuple[int, int], str]:
        """What each candidate speaks; only a port nobody asked yet is asked."""
        now = self._clock()
        open_questions = []
        for item, facts in rows:
            scheme, at = self._answers.get((item.pid, facts.created, item.port), ("", None))
            if at is None or (not scheme and now - at >= SILENT_FOR_S):
                open_questions.append((item, facts))
        if open_questions:
            with ThreadPoolExecutor(max_workers=8, thread_name_prefix="dev-server") as pool:
                answers = pool.map(lambda row: self._ask(row[0].host, row[0].port), open_questions)
                for (item, facts), answer in zip(open_questions, answers, strict=True):
                    if answer is not None:
                        self._answers[(item.pid, facts.created, item.port)] = (answer, now)
        return {
            (item.pid, item.port): self._answers.get((item.pid, facts.created, item.port), ("",))[0]
            for item, facts in rows
        }

    def list(self, folder: str, signatures: Sequence[AgentSignature] = ()) -> list[dict[str, Any]]:
        """The folder's running web servers, by port. Safe to call from several threads."""
        home = _real(folder)
        with self._lock:
            rows = self._of_folder(home, signatures)
            speaks = self._answered(rows)
            self._known = {key: one for key, one in self._known.items() if one.folder != home}
            found: dict[int, dict[str, Any]] = {}
            for item, facts in sorted(rows, key=lambda row: (row[0].port, row[1].created)):
                scheme = speaks[(item.pid, item.port)]
                if not scheme or item.port in found or len(found) >= MAX_SERVERS:
                    continue
                handle = f"{item.pid}:{int(facts.created)}:{item.port}"
                self._known[handle] = _Known(item.pid, facts.created, item.port, home)
                local = _reach(item.host) in {"127.0.0.1", "::1"}
                host = "localhost" if local else f"[{item.host}]" if ":" in item.host else item.host
                found[item.port] = {
                    "id": handle,
                    "port": item.port,
                    "url": f"{scheme}://{host}:{item.port}",
                    "name": self._name(item.pid, facts, home, signatures),
                    "since_ms": int(facts.created * 1000),
                }
            return list(found.values())

    def _name(
        self, pid: int, facts: _Facts, folder: str, signatures: Sequence[AgentSignature]
    ) -> str:
        """What runs, never its arguments: ``vite``, else what started it (``npm run dev``)."""
        import psutil

        own = _describe(facts, folder)[1]
        if own not in INTERPRETERS:
            return own
        try:
            for parent in psutil.Process(pid).parents()[:NAME_DEPTH]:
                about = self._about(parent.pid)
                # A terminal program or an agent started it, but is not what runs.
                if about is None or not self._stoppable(about, folder, signatures):
                    break
                label = _describe(about, folder)[1]
                if label not in INTERPRETERS | SHELLS | LAUNCHERS:
                    return label
        except psutil.Error:  # it ended meanwhile, or its starter is not ours to read
            logger.debug("Dev servers: no name for pid {} beyond {}", pid, own)
        return own

    # ----------------------------------------------------------- stopping
    def _starter(self, folder: str, signatures: Sequence[AgentSignature], pid: int) -> int:
        """The program that runs ``pid`` and would run it again: a reloader, or 0."""
        import psutil

        try:
            parent = psutil.Process(pid).ppid()
        except psutil.Error:  # it ended since the read, so nothing has to be stopped
            return 0
        facts = self._about(parent)
        if facts is None or stem(facts.name) in SHELLS:
            return 0  # a shell is a person's, or an agent's; it stays
        return parent if self._stoppable(facts, folder, signatures) else 0

    def stop(self, handle: str, signatures: Sequence[AgentSignature] = ()) -> bool:
        """Stop a server the last listing named; whether it is gone afterwards."""
        import psutil

        with self._lock:
            known = self._known.get(handle)
            if known is None:
                raise UnknownServer(handle)
            facts = self._about(known.pid)
            if facts is None or facts.created != known.created:
                return True  # it ended by itself, which is what was asked for
            starters: set[int] = set()
            for left in reversed(range(STOP_ROUNDS + 1)):
                holders = [
                    item.pid
                    for item, _facts in self._of_folder(known.folder, signatures, fresh=True)
                    if item.port == known.port
                ]
                if not holders:
                    self._known.pop(handle, None)
                    return True
                if not left:
                    break
                targets = []
                for pid in holders:
                    starter = self._starter(known.folder, signatures, pid)
                    again = starter in starters  # stopped before, and it came back
                    starters |= {starter} - {0}
                    try:
                        targets.append(psutil.Process(starter if again else pid))
                    except psutil.Error:  # gone since the read
                        continue
                # Only the server: ``npm run dev`` around it ends by itself, and the
                # shell an agent started it from may have more to do.
                end_trees(targets)
            return False
