"""Background agent service — routines, chat channels and learning outlive the window.

The desktop app owns everything while it is open. When the user quits it and
there is work to keep (an armed routine, a running Telegram/Discord channel,
the self-improvement learning the person has not stopped), it starts this
service: the same backend as ``launcher --headless``, without a
window, microphone, wake word or overlay. The service takes the single-instance
lock and the admin port, so routines fire, channels answer, and the Agentic IDE
re-attaches to its PTY host exactly as in a headless install.

Opening the app again reverses the hand-off. The launcher finds the service as
the lock holder, drops a handover request file, and the service shuts down
cleanly and releases the lock; the desktop then boots normally. A file (not
an HTTP call) carries the request because it also works while the service is
still booting, needs no credentials, and costs one ``stat`` per half second.

Exactly one of the two ever runs: both go through the same lock. Lifecycle
states live under ``user_data_dir()/background`` with the instance suffix, so a
dev instance never touches the default instance's service.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger

#: argv flag that turns ``launcher --headless`` into the background service.
SERVICE_FLAG = "--background-service"
#: argv flag: wait for this pid (the quitting desktop app) before booting.
AFTER_PID_FLAG = "--after-pid"

#: How long a booting service waits for the quitting desktop to exit.
PARENT_EXIT_WAIT_S = 90.0
#: A handover request older than this is a leftover from a crashed launch.
HANDOVER_MAX_AGE_S = 120.0
#: How often the service checks for a handover request.
HANDOVER_POLL_S = 0.5
#: How often the service re-checks that it still has work to keep.
IDLE_CHECK_S = 300.0
#: Consecutive empty checks before the service exits on its own.
IDLE_STRIKES = 2
#: How long the desktop waits for the service to hand back before stopping it.
TAKEOVER_WAIT_S = 45.0
#: How long a handing-back service lets routine runs and a learning round in
#: flight finish.
HANDOVER_DRAIN_S = 30.0


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def _state_dir() -> Path:
    from dodaios.core.paths import user_data_dir

    return user_data_dir() / "background"


def _suffix() -> str:
    from dodaios.core.instance import current_instance

    return current_instance().state_file_suffix


def marker_path() -> Path:
    """``{pid, port, started_at}`` of the running service (absent = none)."""
    return _state_dir() / f"service{_suffix()}.json"


def handover_path() -> Path:
    """Exists while a desktop launch is waiting for the service to let go."""
    return _state_dir() / f"handover{_suffix()}.request"


def log_path() -> Path:
    """The service's own log, next to ``jarvis_desktop.log``."""
    from dodaios.core.instance import desktop_log_path

    return desktop_log_path().with_name("jarvis_background.log")


# ---------------------------------------------------------------------------
# What is worth keeping
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BackgroundWork:
    """The work a closed window would otherwise stop."""

    routines: int = 0
    running: int = 0
    channels: tuple[str, ...] = ()
    #: The self-improvement loop runs and the person has not stopped it
    #: (``dodaios.rsi.night``). Its rounds are periodic, so while this holds
    #: the service stays for as long as the computer runs.
    learning: bool = False
    #: Active agent session turns currently in flight in ``agent_studio``.
    active_agents: int = 0

    def __bool__(self) -> bool:
        return bool(
            self.routines
            or self.running
            or self.channels
            or self.learning
            or self.active_agents
        )

    def payload(self) -> dict[str, Any]:
        """The work as the Settings page reads it (``/api/settings/background``)."""
        data: dict[str, Any] = {
            "routines": self.routines,
            "running": self.running,
            "channels": list(self.channels),
            "learning": self.learning,
        }
        if self.active_agents:
            data["active_agents"] = self.active_agents
        return data

    def describe(self) -> str:
        parts: list[str] = []
        if self.routines:
            parts.append(f"{self.routines} armed routine(s)")
        if self.running:
            parts.append(f"{self.running} run(s) in flight")
        if self.active_agents:
            parts.append(f"{self.active_agents} active agent turn(s)")
        if self.channels:
            parts.append("channels: " + ", ".join(self.channels))
        if self.learning:
            parts.append("self-improvement learning")
        return "; ".join(parts) or "nothing"


def work_from_state(state: Any) -> BackgroundWork:
    """Read the live work off ``app.state``. Never raises, never awaits."""
    routines = running = 0
    scheduler = getattr(state, "task_scheduler", None)
    pending = getattr(scheduler, "pending_work", None)
    if callable(pending):
        try:
            routines, running = pending()
        except Exception:  # noqa: BLE001 — a broken scheduler means no routines to keep
            logger.opt(exception=True).debug("background: scheduler state unreadable")
    channels: tuple[str, ...] = ()
    manager = getattr(state, "channel_manager", None)
    started = getattr(manager, "started", None)
    if callable(started):
        try:
            # A channel the manager still tries to start (no network yet at
            # login) is kept too: closing the window must not end its retry.
            retrying = getattr(manager, "retrying", None)
            names = [*started(), *(retrying() if callable(retrying) else [])]
            channels = tuple(
                name
                for name in (str(raw) for raw in names)
                if _is_outside_channel(name, state)
            )
        except Exception:  # noqa: BLE001 — same: unreadable means none to keep
            logger.opt(exception=True).debug("background: channel state unreadable")
    return BackgroundWork(
        routines=int(routines),
        running=int(running),
        channels=channels,
        learning=_learning(state),
        active_agents=_active_agents(state),
    )


def _active_agents(state: Any) -> int:
    """Count active in-flight agent turns on ``app.state`` without blocking."""
    service = getattr(state, "agents_service", None)
    counter = getattr(service, "active_turn_count", None)
    if not callable(counter):
        return 0
    try:
        return max(0, int(counter()))
    except Exception:  # noqa: BLE001  # broad-except: unreadable agent service means none to keep
        logger.opt(exception=True).debug("background: agents service state unreadable")
        return 0


def _learning(state: Any) -> bool:
    """The backend has a self-improvement loop and the person has not stopped it."""
    service = getattr(state, "self_improvement", None)
    learning = getattr(service, "learning", None)
    if not callable(learning):
        return False
    try:
        return bool(learning())
    except Exception:  # noqa: BLE001  # broad-except: an unreadable loop state is no learning to keep
        logger.opt(exception=True).debug("background: self-improvement state unreadable")
        return False


#: Channels that only serve the app's own windows — nothing outside reaches them.
_IN_APP_CHANNELS = frozenset({"web"})


def _is_outside_channel(name: str, state: Any) -> bool:
    """A channel someone outside the app can write to, and that is switched on.

    ``ChannelManager.started()`` also lists the in-app ``web`` channel and a
    channel whose ``[integrations.<name>] enabled`` is off (its ``start()``
    returns early yet counts as started) — neither is work worth a background
    process.
    """
    if name in _IN_APP_CHANNELS:
        return False
    cfg = getattr(state, "config", None) or getattr(state, "cfg", None)
    section = getattr(getattr(cfg, "integrations", None), name, None)
    return section is None or bool(getattr(section, "enabled", True))


def keep_running_enabled(cfg: Any) -> bool:
    """``[background] keep_agents_running`` (default on)."""
    section = getattr(cfg, "background", None)
    return bool(getattr(section, "keep_agents_running", True))


# ---------------------------------------------------------------------------
# Marker + handover request
# ---------------------------------------------------------------------------


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, path)


def write_marker(port: int, *, persistent: bool = False) -> None:
    _write_json(
        marker_path(),
        {"pid": os.getpid(), "port": int(port), "started_at": time.time(),
         "persistent": persistent},
    )


def clear_marker() -> None:
    """Remove the marker if it is still ours."""
    path = marker_path()
    data = read_marker()
    if data is not None and int(data.get("pid") or 0) not in (0, os.getpid()):
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.debug("background: marker not removed: {}", exc)


def read_marker() -> dict[str, Any] | None:
    try:
        data = json.loads(marker_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):  # no readable marker means no service
        return None
    return data if isinstance(data, dict) else None


def _is_service_process(pid: int) -> bool:
    """The pid exists AND is a background service (pids are reused)."""
    try:
        import psutil

        cmdline = psutil.Process(int(pid)).cmdline()
    except Exception:  # noqa: BLE001 — gone or unreadable: not our service
        return False
    return SERVICE_FLAG in cmdline or "--persistent-server" in cmdline


def service_pid(*, is_service: Callable[[int], bool] = _is_service_process) -> int | None:
    """Pid of the running background service of this instance, or ``None``."""
    data = read_marker()
    if not data:
        return None
    try:
        pid = int(data.get("pid") or 0)
    except (TypeError, ValueError):  # a garbled marker names no service
        return None
    if pid <= 0 or pid == os.getpid() or not is_service(pid):
        return None
    return pid


def request_handover() -> None:
    _write_json(handover_path(), {"pid": os.getpid(), "requested_at": time.time()})


def clear_handover_request() -> None:
    try:
        handover_path().unlink(missing_ok=True)
    except OSError as exc:
        logger.debug("background: handover request not removed: {}", exc)


def handover_requested(*, now: Callable[[], float] = time.time) -> bool:
    """A desktop launch is waiting. A request older than two minutes is a
    leftover from a launch that crashed and is ignored."""
    try:
        age = now() - handover_path().stat().st_mtime
    except OSError:  # no request file
        return False
    return age <= HANDOVER_MAX_AGE_S


# ---------------------------------------------------------------------------
# Starting the service
# ---------------------------------------------------------------------------


def source_root() -> str:
    import dodaios

    return str(Path(dodaios.__file__).resolve().parent.parent)


def _windowless_python(executable: str) -> str:
    """``pythonw.exe`` beside a ``python.exe`` on Windows; unchanged elsewhere."""
    if sys.platform != "win32":
        return executable
    candidate = Path(executable).with_name("pythonw.exe")
    return str(candidate) if candidate.exists() else executable


def service_command(
    *,
    after_pid: int | None,
    persistent: bool = False,
    port: int | None = None,
    executable: str | None = None,
    frozen: bool | None = None,
) -> list[str]:
    """Argv that starts the background service for the current instance.

    A source install runs the web launcher through the interpreter; a frozen
    build re-enters its own executable with :data:`SERVICE_FLAG` first (it has
    no ``-m``), which ``dodaios/__main__.py`` routes to the same launcher.
    """
    from dodaios.core.instance import current_instance

    active = sys.executable if executable is None else executable
    if frozen is None:
        from dodaios.core.frozen import is_frozen

        frozen = is_frozen()
    tail = [*current_instance().launcher_args]
    if persistent:
        tail.append("--persistent-server")
    if port is not None:
        tail += ["--port", str(int(port))]
    if after_pid is not None:
        tail += [AFTER_PID_FLAG, str(int(after_pid))]
    if frozen:
        return [active, SERVICE_FLAG, *tail]
    return [
        _windowless_python(active),
        "-m",
        "dodaios.ui.web.launcher",
        "--headless",
        SERVICE_FLAG,
        *tail,
    ]


# ---------------------------------------------------------------------------
# Handing back (the service, when the desktop asks for the app)
# ---------------------------------------------------------------------------


async def drain_running_routines(state: Any, *, drain_s: float, poll_s: float) -> None:
    """Let routine runs already in flight finish (bounded) before stopping.

    Stopping cancels their token; a long agent run would otherwise be lost
    just because the user opened the window. The desktop waits longer than
    this budget before it stops the service itself.
    """
    import asyncio

    loop = asyncio.get_running_loop()
    deadline = loop.time() + drain_s
    running = work_from_state(state).running
    if running:
        logger.info(
            "background: {} routine run(s) still in flight — up to {:.0f}s to finish",
            running,
            drain_s,
        )
    while running and loop.time() < deadline:
        await asyncio.sleep(poll_s)
        running = work_from_state(state).running
    if running:
        logger.warning("background: {} run(s) still going — they stop with the service", running)


async def _drain_active_agents(state: Any, *, drain_s: float, poll_s: float) -> None:
    """Let active agent turns finish within the handover drain budget."""
    import asyncio

    active = work_from_state(state).active_agents
    if not active:
        return
    service = getattr(state, "agents_service", None)
    drain = getattr(service, "drain", None)
    if callable(drain):
        logger.info(
            "background: {} agent turn(s) still in flight — up to {:.0f}s to drain",
            active,
            drain_s,
        )
        try:
            await drain(drain_s)
            return
        except Exception:  # noqa: BLE001  # broad-except: fallback to polling on unexpected drain error
            logger.opt(exception=True).warning("background: agents service drain raised")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + drain_s
    while active and loop.time() < deadline:
        await asyncio.sleep(poll_s)
        active = work_from_state(state).active_agents
    if active:
        logger.warning(
            "background: {} agent turn(s) still going — they stop with the service", active
        )


async def hand_back(state: Any, *, drain_s: float, poll_s: float) -> None:
    """Let the work in flight end before the service lets go, all within ``drain_s``.

    A learning round (``dodaios.rsi.night``) is halted at once: no model call
    starts, the one in flight is cut, and the round ends by writing its report,
    like a round the person came back to. Routine runs get the same window to
    finish. What is still running when it closes stops with the service; a
    round stopped that way wrote nothing half (its files are written in whole
    transactions, and without its report it counts as not run).
    """
    import asyncio

    loop = asyncio.get_running_loop()
    deadline = loop.time() + drain_s
    learning = getattr(state, "self_improvement", None)
    halt = getattr(learning, "halt", None)
    if callable(halt):
        halt()
    await drain_running_routines(state, drain_s=drain_s, poll_s=poll_s)
    await _drain_active_agents(state, drain_s=max(0.0, deadline - loop.time()), poll_s=poll_s)
    wind_down = getattr(learning, "wind_down", None)
    if not callable(wind_down) or not getattr(learning, "busy", False):
        return
    logger.info("background: a learning round is running — it ends without more model calls")
    if await wind_down(max(0.0, deadline - loop.time()), poll_s=poll_s):
        logger.info("background: the learning round ended and wrote its report")
    else:
        logger.warning("background: the learning round did not end in time — it stops unfinished")


# ---------------------------------------------------------------------------
# Taking over from the service (desktop launch)
# ---------------------------------------------------------------------------


def take_over_from_service(
    acquire: Callable[[], Any],
    *,
    busy_error: type[BaseException],
    wait_s: float = TAKEOVER_WAIT_S,
    find_pid: Callable[[], int | None] = service_pid,
    alive: Callable[[int], bool] = _is_service_process,
    terminate: Callable[[int], bool],
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> Any | None:
    """Ask the running service to hand back, then take the lock.

    Returns the acquired lock, or ``None`` when no service holds it (the
    caller then runs its normal "already running" handling). A service that
    does not let go within ``wait_s`` is stopped with ``terminate``: it is our
    own windowless process and the user has just opened the app.
    """
    pid = find_pid()
    if pid is None:
        return None
    logger.info("launcher: background service pid={} holds the app — asking it to hand back", pid)
    request_handover()
    try:
        deadline = now() + wait_s
        while now() < deadline:
            try:
                return acquire()
            except busy_error:  # still shutting down: poll again
                sleep(0.25)
        if alive(pid):
            logger.warning(
                "launcher: background service pid={} did not hand back in {:.0f}s — stopping it",
                pid,
                wait_s,
            )
            terminate(pid)
        settle = now() + 5.0
        while now() < settle:
            try:
                return acquire()
            except busy_error:  # the OS is still releasing the lock: poll again
                sleep(0.25)
        logger.warning("launcher: the lock stayed held after the background service stopped")
        return None
    finally:
        clear_handover_request()


__all__ = [
    "AFTER_PID_FLAG",
    "SERVICE_FLAG",
    "BackgroundWork",
    "clear_handover_request",
    "clear_marker",
    "drain_running_routines",
    "hand_back",
    "handover_requested",
    "keep_running_enabled",
    "log_path",
    "read_marker",
    "request_handover",
    "service_command",
    "service_pid",
    "take_over_from_service",
    "work_from_state",
    "write_marker",
]
