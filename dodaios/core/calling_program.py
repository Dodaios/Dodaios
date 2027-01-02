"""Which program is at the other end of a connection, and what the programs above it were told.

The app tells every program it starts for the assistant or another agent who it works for, in
its environment (``cli_ctl.client.as_assistant``). The app's command line passes that on with
each request. Any other program does not, and a script can drop the variable; but both run
below a program that has it. So the app looks for itself: who holds the socket, with which
environment did that program and those above it start, and which of them did the app start
for an agent. The last it remembers itself (:func:`remember`): a program can take the place of
the shell the app started, without its environment, and not every system shows that.

The processes that hold the app's terminals and turns look the same way who connects, so this
module loads next to nothing; they take nobody they cannot find and read (:func:`an_agents`).

What stays unseen: a program that was started without the variable and whose own parents have
ended, so that nothing leads from it to one that has it, and one that hides from its own
account while one of the person's hides there too. Whoever is not seen counts as the person,
as if nobody had looked; a host refuses the second.
"""

from __future__ import annotations

import errno
import ipaddress
import logging
import os
import subprocess
import sys
import threading
import weakref
from collections.abc import Awaitable, Callable, Iterable, Mapping
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final

from dodaios.core.peer_owner import control_group, from_socket, made_by, same_linux_account

if TYPE_CHECKING:
    import psutil

#: The app that started a program, by its process id, and the files it keeps. Every program the
#: app starts has both.
APP_ENV: Final[str] = "JARVIS_APP_PID"
FILES_ENV: Final[str] = "JARVIS_APP_FILES"
#: The chat of the agent a program works for. Set by an agent's own shell
#: (``dodaios.society.agent_tools.ShellTool``).
CHAT_SESSION_ENV: Final[str] = "JARVIS_CHAT_SESSION"
#: Set in the environment of every program the assistant or another agent starts.
#: In the spelling the code reads: importing ``dodaios`` moves a ``DODAIOS_`` name
#: to this one (``dodaios.core.env_prefix``), so the mark under that name was gone
#: before anything could read it.
ASSISTANT_CALLER_ENV: Final[str] = "JARVIS_CLI_CALLER"
#: Set beside it when work from outside (``safety.bypass.started_outside``) runs the program.
FROM_OUTSIDE_ENV: Final[str] = "JARVIS_WORK_FROM_OUTSIDE"
#: What :func:`remember` keeps, by process id. The program stands beside it, because an id is
#: used again. The lock is for the writers: programs start on several threads.
_TOLD: dict[int, tuple[psutil.Process, dict[str, str]]] = {}
_REMEMBERING = threading.Lock()
#: The app's connections to its hosts, which keep the same (:func:`tell_too`).
_HOSTS: weakref.WeakSet[Any] = weakref.WeakSet()
#: What a host is told instead of its app's process id (``--app``) where an agent started that
#: app to try something out (:func:`an_agents_copy`): then it takes everybody who has its token.
ANYBODY: Final[str] = "anybody"
#: Where a connection really comes from. ``scope["client"]`` is what an ``X-Forwarded-For``
#: header of a program on this computer says; no header becomes a scope key.
PEER_SCOPE_KEY: Final[str] = "dodaios.calling_program.peer"
#: :func:`program_of` for a program that closed its end before anybody looked.
GONE: Final[int] = 0
#: Programs that called before, the newest first. The window is nearly always one of them, and
#: asking one program is much cheaper than asking all.
_CALLED: list[int] = []
_MAX_CALLED: Final[int] = 8
#: What a process runs short of, while the system still has its list of connections.
_SHORT_OF: Final = frozenset({errno.EMFILE, errno.ENFILE, errno.ENOMEM, errno.ENOBUFS})

_End = tuple[str, int]


def on_a_socket(app: Callable[[Any, Any, Any], Awaitable[None]]) -> dict[str, Any]:
    """What ``uvicorn.Config`` takes for ``app`` behind a real listener: the server's own
    handling of proxy headers and :func:`peer_owner.from_socket`, with the peer kept."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    trusted = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")
    inner: Any = ProxyHeadersMiddleware(from_socket(app), trusted_hosts=trusted)

    async def served(scope: Any, receive: Any, send: Any) -> None:
        scope[PEER_SCOPE_KEY] = scope.get("client")
        await inner(scope, receive, send)

    return {"app": served, "proxy_headers": False}


def name_the_app() -> None:
    """Tell every program this app starts from now on which app that was, and remember what
    it tells those it starts for an agent.

    All of them pass ``subprocess.Popen``, also those of ``asyncio`` and of a library that
    starts an MCP server. Only a terminal does not (``terminal.backend``), nor what one of the
    app's hosts starts for it (``pty_host_client``, ``turn_host_client``).
    """
    os.environ[APP_ENV] = str(os.getpid())
    os.environ[FILES_ENV] = os.pathsep.join(_own_files())
    start = subprocess.Popen.__init__
    if start.__module__ == __name__:  # another app in this process has done it
        return

    def started(self: subprocess.Popen[Any], *args: Any, **kwargs: Any) -> None:
        start(self, *args, **kwargs)
        remember(self.pid, kwargs.get("env"))

    subprocess.Popen.__init__ = started  # type: ignore[method-assign]


def told_by(env: Any) -> dict[str, str]:
    """What ``env``, or a record that kept it, tells a program about the agent it works for;
    ``{}`` for one of the person's."""
    if not isinstance(env, Mapping) or not env.get(ASSISTANT_CALLER_ENV):
        return {}
    names = (ASSISTANT_CALLER_ENV, CHAT_SESSION_ENV, FROM_OUTSIDE_ENV)
    return {name: str(env[name]) for name in names if name in env}


def remember(pid: int, env: Mapping[str, str] | None) -> None:
    """Keep what the app told program ``pid`` when it started it for an agent, as long as that
    runs (:func:`environments` reads it)."""
    if pid <= 0 or not (told := told_by(env)):  # no id: the program could not be asked for it
        return
    import psutil

    with _REMEMBERING:
        if len(_TOLD) % 64 == 63:
            for known, (program, _) in list(_TOLD.items()):
                if not program.is_running():
                    del _TOLD[known]
        try:
            _TOLD[pid] = psutil.Process(pid), told
        except (psutil.Error, ValueError):  # it has ended, and nothing runs below it
            _TOLD.pop(pid, None)
            return
        for host in _HOSTS:
            host.tell(pid, told)


def tell_too(host: Any) -> None:
    """Have ``host.tell`` pass on what the app remembers, now and from now on."""
    with _REMEMBERING:
        _HOSTS.add(host)
        for pid, (program, told) in _TOLD.items():
            if program.is_running():
                host.tell(pid, told)


def remember_the_app(pid: str) -> None:
    """For a host: ``pid`` is the app that started it, whoever started that."""
    import psutil

    if pid.isdecimal():
        try:
            _TOLD[int(pid)] = psutil.Process(int(pid)), {}
        except psutil.Error:  # it has ended; the next one is looked at like any other program
            return


def _own_files() -> tuple[str, str]:
    from dodaios.core.config import DATA_DIR, resolve_config_path

    return os.path.realpath(resolve_config_path()), os.path.realpath(DATA_DIR)


def shares_files_with(told: Iterable[Mapping[str, str]]) -> bool:
    """Whether this app works on the settings or the data of the one that started it, as the
    environments of the programs above say."""
    named = [files for each in told if (files := each.get(FILES_ENV))]
    return bool(named) and not set(named[-1].split(os.pathsep)).isdisjoint(_own_files())


@lru_cache(maxsize=1)
def an_agents_copy() -> bool:
    """Whether an agent started this app itself, on settings and data of its own, to try
    something out: then the programs around it are all that agent's, its browser as well."""
    told = environments(os.getpid())
    return any(map(told_by, told)) and not shares_files_with(told)


def environments(
    pid: int | None = None, *, stop: int = -1, strict: bool = False
) -> list[Mapping[str, str]]:
    """What program ``pid`` (this one) and those above it were started with, nearest first,
    up to the program ``stop``, which is left out. What the app remembers of one stands before
    what that shows; a host knows the app by it, and looks no further. ``strict`` raises what
    ends the walk early, but a program that belongs to another account or to the system."""
    import psutil

    found: list[Mapping[str, str]] = []
    try:
        program: psutil.Process | None = psutil.Process(pid)
        while program is not None and program.pid != stop:
            started, told = _TOLD.get(program.pid, (None, {}))
            if started == program:
                if not told:
                    break
                found.append(told)
            try:
                found.append(program.environ())
            except psutil.AccessDenied:  # another account's, or the system's: it says nothing
                pass
            except (psutil.Error, OSError):  # gone, or nothing can be read now
                if strict:
                    raise
            program = program.parent()
    except psutil.AccessDenied:  # the system's own programs above
        pass
    except (psutil.Error, OSError):  # ended meanwhile, or no process list on this system
        if strict:
            raise
    return found


def program_of(scope: Mapping[str, Any]) -> int | None:
    """The program on this computer that made a request: its process id, or :data:`GONE`.

    ``None`` for a request from another computer or inside the app, and where the system does
    not say (a proxy that runs under another account). Blocking.
    """
    client, server = _end(scope.get(PEER_SCOPE_KEY)), _end(scope.get("server"))
    if client is None or server is None:
        return None
    if client[0] != server[0] and not _is_ours(client[0]):
        return None
    pid = _holder(client, server)
    # The table is read while it changes: a connection may be missing from the first look.
    pid = _holder(client, server) if pid == GONE else pid
    if pid:
        _CALLED[:] = [pid, *(known for known in _CALLED if known != pid)][:_MAX_CALLED]
    return pid


def told_to(scope: Mapping[str, Any]) -> list[Mapping[str, str]] | None:
    """What the program that made a request and those above it, up to this one, were started
    with (:func:`environments`). ``None`` applies agent restrictions without naming a
    chat when the program is :data:`GONE` or only the account is known. Blocking."""
    program = program_of(scope)
    if program == GONE:
        return None
    client, server = _end(scope.get(PEER_SCOPE_KEY)), _end(scope.get("server"))
    programs = [program] if program else _hidden(client, server) if client and server else []
    if programs is None:
        return None
    return [env for pid in programs for env in environments(pid, stop=os.getpid())]


def an_agents(line: Any) -> bool:
    """For a host: whether the program at the other end of ``line`` may be an agent's.

    Only a program that is found, whose start and the start of those above it are read, and
    that still holds its end of the line open after that, is taken for the person's. One that
    did not stay to be looked at, that the system lists without naming, or that cannot be read
    while the host looks, is not; what belongs to another account or to the system is left
    unread. On a system that lists no connections (:func:`can_look`),
    nobody is looked at. Blocking.
    """
    import psutil

    if not can_look():
        return False
    ends = (_end(line.get_extra_info("peername")), _end(line.get_extra_info("sockname")))
    try:
        pid = program_of({PEER_SCOPE_KEY: ends[0], "server": ends[1]})
        if pid is None or pid == GONE:
            return True
        program = psutil.Process(pid)
        told = environments(pid, stop=os.getpid(), strict=True)
        if any(map(told_by, told)):
            return True
        held = _between(program.net_connections("tcp"), *ends)  # still that program's, open
        return held is None or held.status != psutil.CONN_ESTABLISHED
    except psutil.NoSuchProcess:  # it ended while it was looked at
        return True
    except Exception:  # broad-except: who cannot be looked at gets nothing done
        logging.getLogger(__name__).warning("the program behind a line is unknown", exc_info=True)
        return True


@lru_cache(maxsize=1)
def can_look() -> bool:
    """Whether this system lists the connections of this account's programs. A host asks when
    it starts: one whose files run out later must not take itself for a system without a list."""
    import psutil

    try:
        psutil.net_connections("tcp")
    except (psutil.AccessDenied, MemoryError):  # macOS: program by program; or short of memory
        return True
    except OSError as failed:
        if failed.errno in _SHORT_OF:  # this process is, not the system: the look refuses
            return True
        logging.getLogger(__name__).warning("no connections are listed here", exc_info=True)
        return False
    except Exception:  # broad-except: one program lists nothing (macOS), or an untried system
        try:
            psutil.Process().net_connections("tcp")
        except Exception:  # broad-except: a system nobody tried must not lock the app out
            logging.getLogger(__name__).warning("no connections are listed here", exc_info=True)
            return False
    return True


def _hidden(client: _End, server: _End) -> list[int] | None:
    """The programs of agents that may have made a connection of which Linux does not say whose
    it is, because the program keeps what it has open from its own account. An empty list
    where it may be the person's as well, ``None`` for an agent without a known identity."""
    import psutil

    made = made_by(client, server)
    if made is None:
        if not same_linux_account(client, server):
            return []
        account, group = os.geteuid(), None  # type: ignore[attr-defined]  # Linux only
    else:
        account, group = made
    hidden = []
    for program in psutil.process_iter():
        try:
            # One that has ended and that nobody collected shows nothing either, but holds nothing.
            if program.status() == psutil.STATUS_ZOMBIE:
                continue
            if account in program.uids() and (
                group is None or control_group(program.pid) in (group, None)
            ):
                program.num_fds()
        except psutil.AccessDenied:  # the answer looked for, no failure
            hidden.append(program.pid)
        except psutil.Error:  # it has ended
            continue
    agents = [pid for pid in hidden if any(map(told_by, environments(pid, stop=os.getpid())))]
    if made is not None:
        return agents if agents == hidden else []
    # The TCP table alone never identifies a chat or its permissions.
    return None if _only_agents_here(agents, hidden) else []


def _only_agents_here(agents: list[int], hidden: list[int]) -> bool:
    """Without a socket group, keep a separate login from clearing a local restriction."""
    if not agents or agents == hidden:
        return bool(agents)
    ours = control_group(os.getpid())
    return (
        ours is not None
        and any(control_group(pid) == ours for pid in agents)
        and all(control_group(pid) not in (ours, None) for pid in set(hidden) - set(agents))
    )


def _is_ours(host: str) -> bool:
    """Whether ``host`` is an address of this computer."""
    import psutil

    if ipaddress.ip_address(host).is_loopback:
        return True
    cards = psutil.net_if_addrs().values()
    return any(_end((one.address.partition("%")[0], 0)) == (host, 0) for c in cards for one in c)


def _end(address: Any) -> _End | None:
    try:
        host = str(address[0]).removeprefix("::ffff:")  # an IPv4 address in IPv6 spelling
        return str(ipaddress.ip_address(host)), int(address[1])
    except (TypeError, IndexError, ValueError):  # a socket without an address
        return None


def _between(connections: Iterable[Any], here: _End | None, there: _End | None) -> Any | None:
    return next((c for c in connections if _end(c.laddr) == here and _end(c.raddr) == there), None)


def _holder(client: _End, server: _End) -> int | None:
    import psutil

    def asked(pid: int) -> int | None:
        try:
            its_own = psutil.Process(pid).net_connections("tcp")
        except (psutil.Error, OSError, RuntimeError):  # it ended, is another's, or has no files
            return None
        return pid if _between(its_own, client, server) else None

    if known := next(filter(None, map(asked, tuple(_CALLED))), None):
        return known
    try:
        every = psutil.net_connections("tcp")
    except (psutil.AccessDenied, RuntimeError):
        # macOS shows an ordinary account its own programs, one by one, and stops at one that
        # has no files open
        return next(filter(None, map(asked, psutil.pids())), None)
    except OSError:  # no such table on this system
        return None
    if found := _between(every, client, server):
        # Windows goes on naming a program that has ended.
        pid = found.pid if found.pid and psutil.pid_exists(found.pid) else None
        return pid or (None if found.status == psutil.CONN_ESTABLISHED else GONE)
    here = _between(every, server, client)
    if sys.platform == "win32" and here and here.status == psutil.CONN_ESTABLISHED:
        return None  # a program in the Linux subsystem, whose end Windows does not list
    # Without the app's own port either, the table says nothing.
    at_the_port = ((end := _end(c.laddr)) is not None and end[1] == server[1] for c in every)
    return GONE if any(at_the_port) else None
