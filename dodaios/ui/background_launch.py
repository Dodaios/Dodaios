"""Starting the background service from the desktop app.

The state, marker, work and command of the service live in
``dodaios.core.background_service``. Starting it needs the app's relauncher
helpers (detached spawn, the user environment), so these functions sit here.
"""

from __future__ import annotations

import os
import sys
from typing import Any

from loguru import logger

from dodaios.core.background_service import (
    source_root,
    clear_handover_request,
    keep_running_enabled,
    service_command,
    work_from_state,
)


def _spawn_windows_outside_job(argv: list[str], cwd: str, env: dict[str, str]) -> bool:
    """Start ``argv`` so no job object of the app can take it down.

    Same reasoning as the PTY host (``pty_host_client._start_host_windows``):
    a child leaves a kill-on-close job only with ``CREATE_BREAKAWAY_FROM_JOB``,
    and when the job refuses that, WMI starts the process outside every job.
    """
    import subprocess

    from dodaios.desktop_shell.relauncher import detached_popen_kwargs

    try:
        subprocess.Popen(argv, **detached_popen_kwargs(cwd=cwd, env=env))  # type: ignore[call-overload]  # noqa: S603
        return True
    except PermissionError:
        logger.info("background: the app's job refuses breakaway — starting the service via WMI")
    except OSError as exc:
        logger.warning("background: service could not be started: {}", exc)
        return False

    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    line = subprocess.list2cmdline(argv).replace("'", "''")
    folder = cwd.replace("'", "''")
    script = (
        "$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly "
        "-Property @{ShowWindow=[uint16]0}; "
        "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
        f"@{{CommandLine='{line}'; CurrentDirectory='{folder}'; ProcessStartupInformation=$si}}; "
        "exit [int]$r.ReturnValue"
    )
    try:
        done = subprocess.run(  # noqa: S603 — fixed PowerShell script, our own argv
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            creationflags=NO_WINDOW_CREATIONFLAGS,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("background: WMI start failed: {}", exc)
        return False
    if done.returncode != 0:
        logger.warning("background: WMI start returned {}", done.returncode)
        return False
    return True


def spawn_service(
    *, after_pid: int | None, persistent: bool = False, port: int | None = None,
) -> bool:
    """Start the service detached from this process. Never raises."""
    try:
        from dodaios.core.instance import current_instance
        from dodaios.desktop_shell.relauncher import fresh_user_env, restart_workdir, spawn_detached

        cwd = restart_workdir(source_root())
        env = current_instance().environ(fresh_user_env())
        env["PYTHONIOENCODING"] = "utf-8"
        argv = service_command(after_pid=after_pid, persistent=persistent, port=port)
        if sys.platform == "win32":
            return _spawn_windows_outside_job(argv, cwd, env)
        spawn_detached(argv, cwd=cwd, env=env)
        return True
    except Exception as exc:  # noqa: BLE001 — a failed hand-off must never block quitting
        logger.opt(exception=exc).warning("background: service could not be started")
        return False


def hand_off_on_quit(state: Any, cfg: Any, *, pid: int | None = None) -> bool:
    """Called by the quitting desktop app: start the service if there is work.

    Returns ``True`` when a service was started. Never raises.
    """
    try:
        from dodaios.core.instance import current_instance

        section = getattr(cfg, "background", None)
        persistent = bool(getattr(section, "persistent_server", False)) and not bool(
            getattr(section, "server_url", "")
        )
        if not current_instance().owns_ambient_duties and not persistent:
            # A dev instance carries no channels and must not linger unseen.
            return False
        if not persistent and not keep_running_enabled(cfg):
            logger.info("background: keep_agents_running is off — everything stops with the app")
            return False
        work = work_from_state(state)
        if not persistent and not work:
            logger.info(
                "background: no routines, channels or learning to keep — no background service"
            )
            return False
        # A leftover request would make the new service exit at once.
        clear_handover_request()
        options = {"persistent": True} if persistent else {}
        started = spawn_service(after_pid=os.getpid() if pid is None else pid, **options)
        logger.info(
            "background: {} the background service to keep {}",
            "started" if started else "could NOT start",
            work.describe(),
        )
        return started
    except Exception as exc:  # noqa: BLE001 — quitting always wins
        logger.opt(exception=exc).warning("background: hand-off skipped")
        return False


__all__ = ["hand_off_on_quit", "spawn_service"]
