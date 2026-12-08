"""The restart helper moved to :mod:`dodaios.desktop_shell.relauncher`.

This module only re-exports the same objects, so every existing import keeps
working. Packages below ``dodaios.ui`` import from the new place.

It stays runnable: a source install still starts the helper as
``python -m dodaios.ui.relauncher <parent_pid> <repo_cwd>`` (see
``relauncher_command``), and an app from before the move does the same.
"""

from __future__ import annotations

from dodaios.desktop_shell.relauncher import (
    DESKTOP_SPAWN_ENV_VAR,
    LAUNCHER_MODULE,
    MANAGED_MARKER,
    MANAGED_MARKERS,
    PENDING_UPDATE_FILENAME,
    RELAUNCHER_FLAG,
    UPDATE_LOG_FILE_NAME,
    UPDATE_RESULT_FILENAME,
    build_launch_command,
    desktop_launch_args,
    detached_creationflags,
    detached_popen_kwargs,
    finalize_pending_update,
    fresh_user_env,
    frozen_self_command,
    launch_desktop_detached,
    main,
    mark_desktop_spawn,
    pid_alive,
    relauncher_command,
    remember_desktop_launch_args,
    restart_workdir,
    run_restart_quit_sequence,
    snapshot_user_state,
    spawn_detached,
    update_log_path,
    wait_for_pid_exit,
)

__all__ = [
    "DESKTOP_SPAWN_ENV_VAR",
    "LAUNCHER_MODULE",
    "MANAGED_MARKER",
    "MANAGED_MARKERS",
    "PENDING_UPDATE_FILENAME",
    "RELAUNCHER_FLAG",
    "UPDATE_LOG_FILE_NAME",
    "UPDATE_RESULT_FILENAME",
    "build_launch_command",
    "desktop_launch_args",
    "detached_creationflags",
    "detached_popen_kwargs",
    "finalize_pending_update",
    "fresh_user_env",
    "frozen_self_command",
    "launch_desktop_detached",
    "main",
    "mark_desktop_spawn",
    "pid_alive",
    "relauncher_command",
    "remember_desktop_launch_args",
    "restart_workdir",
    "run_restart_quit_sequence",
    "snapshot_user_state",
    "spawn_detached",
    "update_log_path",
    "wait_for_pid_exit",
]

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
