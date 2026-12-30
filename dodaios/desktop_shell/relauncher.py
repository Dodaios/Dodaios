"""Detached helper that restarts the Jarvis desktop app cleanly.

The desktop app cannot restart itself in-process: its single-instance Named
Mutex (``Global\\Dodaios_v1``) is held until the process exits, and a
fresh launcher started while the old process still lives would just activate the
old window and exit. So a restart is two-phase:

1. The dying app spawns THIS detached helper (``DesktopApp.request_restart``).
2. The helper waits for the old PID to disappear (the kernel releases the mutex
   on exit), then starts a fresh launcher that claims the now-free mutex.

Invoked as::

    python -m dodaios.ui.relauncher <parent_pid> <repo_cwd>

It runs windowless + detached so it outlives its parent. Stdlib only — it must
start fast and never pull the heavy ``jarvis`` runtime into a throwaway process.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, cast

from dodaios.core.branding import (
    LAUNCHER_ENTRY_NAME,
    LEGACY_WINDOWS_BRANDED_LAUNCHER_DIR_NAMES,
    MACOS_APP_DIR_NAME,
    MANAGED_INSTALL_MARKER,
    MANAGED_INSTALL_MARKERS,
    PRODUCT_NAME,
    WINDOWS_BRANDED_LAUNCH_ENV_VAR,
    WINDOWS_BRANDED_LAUNCHER_DIR_NAME,
)
from dodaios.core.env_prefix import CONFIG_ENV_PREFIX, LEGACY_CONFIG_ENV_PREFIX
from dodaios.core.git_safe import passive_git, person_git_prefix, safe_git_prefix
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.redact import redact_file, redact_secrets
from dodaios.core.update_contract import (
    DEFAULT_CONTRACT,
    UpdateContract,
    read_update_contract,
)

LAUNCHER_MODULE = DEFAULT_CONTRACT.launcher_module
MANAGED_MARKER = MANAGED_INSTALL_MARKER
# Every name the installer's marker has had; any one of them marks the checkout.
MANAGED_MARKERS = MANAGED_INSTALL_MARKERS
PENDING_UPDATE_FILENAME = ".jarvis-update-pending.json"
UPDATE_RESULT_FILENAME = ".jarvis-update-result.json"
_REVISION_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
#: Both spellings of a persisted config override (``<PREFIX>_SECTION__KEY``).
#: This process holds only the second one: the first was moved to it at start.
_CONFIG_ENV_PREFIXES = (CONFIG_ENV_PREFIX, LEGACY_CONFIG_ENV_PREFIX)
#: Must match ``dodaios.ui.web.launcher._DEFAULT_ADMIN_PORT`` / the packaged
#: ``[ui].admin_api_port`` default. Used only when the checkout's config
#: cannot be read, so a restart still has a port to probe.
_DEFAULT_ADMIN_PORT = 47821
#: ``CREATE_BREAKAWAY_FROM_JOB``. Without it a restart helper that was spawned
#: from a process inside a Windows Job Object dies with its parent — the
#: window closes and nothing comes back (BUG-181).
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_desktop_launch_args: tuple[str, ...] = ()


def remember_desktop_launch_args(
    *,
    port: int | None,
    dev: bool,
    no_lock: bool,
) -> None:
    """Retain parsed session overrides without persisting them into user config."""
    global _desktop_launch_args
    _desktop_launch_args = _desktop_overrides(port=port, dev=dev, no_lock=no_lock)


def desktop_launch_args() -> tuple[str, ...]:
    """Return the current desktop's overrides from the canonical helper module."""
    return _desktop_launch_args


def _desktop_overrides(*, port: int | None, dev: bool, no_lock: bool) -> tuple[str, ...]:
    args: list[str] = []
    if port is not None:
        if not 1 <= port <= 65535:
            raise ValueError("Desktop port must be between 1 and 65535")
        args.extend(("--port", str(port)))
    if dev:
        args.append("--dev")
    if no_lock:
        args.append("--no-lock")
    return tuple(args)


# The private flag a FROZEN executable answers with this module's ``main``.
# A PyInstaller build has no ``python -m``: its executable IS the app, and its
# argument parser rejects ``-m`` outright — so before this flag existed, every
# Restart (and every update restart) of a native install quit the app and
# never brought it back. ``dodaios/__main__.py`` dispatches it before any other
# import.
RELAUNCHER_FLAG = "--relauncher"

#: Set to ``1`` in the environment of every desktop app this app starts
#: detached (a restart, the background service's "Open", a launch typed into a
#: terminal). Such a process was never typed into a terminal itself, whatever
#: its standard streams look like, so it boots instead of detaching again.
#: Windows answers ``isatty()`` with True for the NUL device a detached child's
#: streams point at; a frozen build relaunches its bare executable, and each
#: copy started the next one and exited (#1880).
DESKTOP_SPAWN_ENV_VAR = "JARVIS_DESKTOP_SPAWNED"


def mark_desktop_spawn(env: dict[str, str]) -> dict[str, str]:
    """``env`` with :data:`DESKTOP_SPAWN_ENV_VAR` set, for a desktop app started detached."""
    return {**env, DESKTOP_SPAWN_ENV_VAR: "1"}


def _frozen() -> bool:
    from dodaios.core.frozen import is_frozen

    return is_frozen()


def _enclosing_macos_app(executable: str) -> Path | None:
    """The ``.app`` bundle an executable sits in, whatever it is called."""
    for parent in Path(executable).resolve().parents:
        if parent.suffix == ".app":
            return parent
    return None


def frozen_self_command(
    executable: str,
    *,
    platform_name: str | None = None,
    environ: dict[str, str] | None = None,
) -> list[str]:
    """Argv that starts THIS frozen build again, from where the user installed it.

    * Linux AppImage: ``sys.executable`` lives inside the AppImage's private
      mount, which disappears with the process that mounted it — so the
      relaunch goes through ``$APPIMAGE``, the file the user actually runs.
    * macOS: the bundle is opened through LaunchServices (``open -n``), the
      same identity the Dock and Finder use, so privacy permissions keep
      attaching to the app rather than to a bare binary.
    * Windows (and anything else): the executable itself.
    """
    active_platform = sys.platform if platform_name is None else platform_name
    env = os.environ if environ is None else environ
    if active_platform.startswith("linux"):
        appimage = (env.get("APPIMAGE") or "").strip()
        if appimage:
            return [appimage]
    if active_platform == "darwin":
        app = _enclosing_macos_app(executable)
        if app is not None:
            return ["/usr/bin/open", "-n", "-W", str(app)]
    return [executable]


def restart_workdir(
    source_root: str,
    *,
    frozen: bool | None = None,
    environ: dict[str, str] | None = None,
) -> str:
    """Directory the restart helper runs in and reads ``jarvis.toml`` from.

    A source install uses its checkout. A frozen build must not: inside an
    AppImage the bundle is a private mount that disappears with the old
    process, so a helper parked there cannot even spawn the new version. Its
    ``jarvis.toml`` lives in the per-user data directory the runtime hook
    points ``JARVIS_CONFIG`` at, so that directory is the stable choice.
    """
    is_frozen_build = _frozen() if frozen is None else frozen
    if not is_frozen_build:
        return source_root
    env = os.environ if environ is None else environ
    config = (env.get("JARVIS_CONFIG") or "").strip()
    if config and Path(config).parent.is_dir():
        return str(Path(config).parent)
    return str(Path.home())


def relauncher_command(
    pid: int,
    cwd: str,
    launcher_args: tuple[str, ...] = (),
    *,
    executable: str | None = None,
    frozen: bool | None = None,
    platform_name: str | None = None,
    environ: dict[str, str] | None = None,
) -> list[str]:
    """Argv that starts this module as the detached restart helper.

    A source install runs ``python -m dodaios.ui.relauncher``. A frozen build
    has no interpreter to hand ``-m`` to, so it re-enters its own executable
    with :data:`RELAUNCHER_FLAG`. A frozen relaunch boots the bare executable,
    which takes no desktop overrides, so those are dropped there.
    """
    active_executable = sys.executable if executable is None else executable
    is_frozen_build = _frozen() if frozen is None else frozen
    if is_frozen_build:
        helper = frozen_self_command(
            active_executable, platform_name=platform_name, environ=environ
        )
        if helper and helper[0] == "/usr/bin/open":
            # LaunchServices would start a second app, not the helper.
            helper = [active_executable]
        return [*helper, RELAUNCHER_FLAG, str(pid), cwd]
    return [active_executable, "-m", "dodaios.ui.relauncher", str(pid), cwd, *launcher_args]


def build_launch_command(
    executable: str,
    *,
    launcher_args: tuple[str, ...] = (),
    contract: UpdateContract = DEFAULT_CONTRACT,
) -> list[str]:
    """Argv that boots a fresh desktop app through its stable OS identity.

    ``contract`` names the launcher module and the macOS bundle of the tree
    that is installed right now. After an update that is the NEW release's
    answer, which this (older) process could not know by itself.

    A macOS desktop restart always re-enters through LaunchServices so it can
    never attach TCC access to a raw Python interpreter.  A missing or invalid
    bundle therefore fails closed; the managed installer/repair path owns
    recreating it.

    A frozen build has neither ``-m`` nor the managed bundle; it starts itself
    again through :func:`frozen_self_command`.
    """
    if _frozen():
        return frozen_self_command(executable)

    from dodaios.core.instance import current_instance

    identity = current_instance()
    args = (*identity.launcher_args, *launcher_args)
    launcher_module = contract.launcher_module
    fallback = [executable, "-m", launcher_module, *args]
    if sys.platform == "darwin" and not identity.is_default:
        # The bundle is the DEFAULT app's stable identity and LaunchServices
        # does not carry ``JARVIS_INSTANCE`` into it — re-entering through it
        # would bring the dev instance back as a second default app. A dev
        # instance restarts through the interpreter directly (it never owns the
        # microphone-bound duties the TCC attachment is for).
        return fallback
    if sys.platform == "darwin":
        bundle = Path.home() / "Applications" / contract.macos_app_dir_name
        try:
            from dodaios.setup.macos_app_bundle import (
                macos_app_bundle_is_launchable,
                macos_app_bundle_path,
                macos_launch_services_command,
            )

            bundle = macos_app_bundle_path()
            if contract.macos_app_dir_name != MACOS_APP_DIR_NAME:
                bundle = _renamed_macos_bundle(bundle, contract)
            elif not macos_app_bundle_is_launchable(bundle):
                logging.getLogger(__name__).error(
                    "macOS restart target is missing or invalid: %s", bundle
                )
            return macos_launch_services_command(bundle, wait_for_exit=True, arguments=args)
        except Exception:  # noqa: BLE001 - preserve stable identity fail-closed
            logging.getLogger(__name__).exception(
                "Could not validate the macOS restart bundle; using its canonical path"
            )
            return ["/usr/bin/open", "-W", "-a", str(bundle), *(["--args", *args] if args else [])]
    if sys.platform == "win32":
        branded = _existing_branded_launcher()
        if branded is not None:
            # Launch the branded exe itself so the PID we watch IS the window
            # process. Spawning ``python -m launcher`` used to re-exec through
            # this copy and exit; the helper treated that exit as a bounce and
            # started two more copies that raced the first (BUG-181).
            return [str(branded), "-m", launcher_module, *args]
    return fallback


def _macos_bundle_identifier(bundle: Path) -> str | None:
    """``CFBundleIdentifier`` of ``bundle``; ``None`` when it cannot be read."""
    import plistlib

    try:
        with (bundle / "Contents" / "Info.plist").open("rb") as stream:
            bundle_id = plistlib.load(stream).get("CFBundleIdentifier")
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None  # missing or unreadable metadata identifies nothing
    return bundle_id if isinstance(bundle_id, str) and bundle_id else None


def _renamed_macos_bundle(known: Path, contract: UpdateContract) -> Path:
    """Where the installed release keeps its app bundle under another name.

    This version only knows the bundle it was built with. A release that
    renamed it says so in its update contract; the bundle then sits in one of
    the two Applications folders, and the one this version used is tried first.

    The name alone does not decide. The downloadable disk-image app can sit in
    the other Applications folder under the very same name, and starting that
    one after an installer-managed update would bring back a different install.
    Only a bundle carrying the identifier the contract names is taken. When
    none does, the answer is a path where no other app sits, so the restart
    fails visibly instead of opening someone else.
    """
    app_dir_name = contract.macos_app_dir_name
    vacant: Path | None = None
    for folder in (known.parent, Path("/Applications"), Path.home() / "Applications"):
        candidate = folder / app_dir_name
        if not candidate.is_dir():
            vacant = vacant or candidate
        elif _macos_bundle_identifier(candidate) == contract.macos_bundle_id:
            return candidate
    logging.getLogger(__name__).error(
        "macOS restart target %s (%s) was not found next to %s",
        app_dir_name,
        contract.macos_bundle_id,
        known,
    )
    return vacant or known.with_name(app_dir_name)


def _read_windows_user_jarvis_env() -> dict[str, str] | None:
    """The ``JARVIS__*`` config overrides persisted in the user's CURRENT
    Windows environment (HKCU\\Environment), or ``None`` when unavailable.

    ``None`` (non-Windows host, unreadable registry) means "no fresher source
    than the inherited environment exists" — the caller keeps it unchanged.
    POSIX hosts have no persisted user-env registry to re-read; their inherited
    environment is already the freshest source, so this is an honest no-op.
    """
    if sys.platform != "win32":
        return None
    try:
        import winreg

        persisted: dict[str, str] = {}
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            index = 0
            while True:
                try:
                    name, value, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                if isinstance(name, str) and name.upper().startswith(_CONFIG_ENV_PREFIXES):
                    persisted[name] = str(value)
        return persisted
    except OSError:
        return None


def fresh_user_env(
    base: dict[str, str] | None = None, *, _read_persisted=_read_windows_user_jarvis_env
) -> dict[str, str]:
    """Environment for the NEW launcher, with ``JARVIS__*`` overrides re-read
    from the user's currently persisted environment.

    Without this, the restart chain FOSSILIZES the env config layer: each
    restarted process inherits the ``JARVIS__*`` values captured when the
    first tray process started, so a config fix that updates all three pinned
    layers, including config-soll.json, keeps being overridden  # i18n-allow: filename
    by the stale inherited copy on every ``restart-app`` — live case
    2026-07-17: the TTS voice pin kept resurrecting a replaced voice. Only
    ``JARVIS__*`` keys (the pydantic config-override namespace) are refreshed;
    everything else stays inherited except per-process launch guards, which must
    reset for a genuinely new launch chain.
    """
    env = dict(os.environ if base is None else base)
    # The app took an operator's Control key seed out of its own environment; the
    # next start needs it. Not imported here: only a process that booted has one.
    control_key = sys.modules.get("dodaios.core.control_key")
    if base is None and control_key is not None:
        env = control_key.with_env_seed(env)
    # This is a one-process loop guard set only on the branded launcher child.
    # An in-app restart starts a genuinely new launch chain, so inheriting the
    # marker would make that chain skip branding and fall back to pythonw.exe's
    # Python icon. Match case-insensitively because Windows environment names are
    # case-insensitive even though a supplied test/POSIX mapping may not be.
    for transient in [key for key in env if key.upper() == WINDOWS_BRANDED_LAUNCH_ENV_VAR.upper()]:
        del env[transient]
    # The folders this process prepended to its PATH must not pile up from one
    # restart to the next (see ``without_repeats``).
    from dodaios.core.path_augment import without_repeats

    for name in [key for key in env if key.upper() == "PATH"]:
        env[name] = without_repeats(env[name])
    persisted = _read_persisted()
    if persisted is None:
        return env
    # Drop every inherited JARVIS__* key first (Windows env names are
    # case-insensitive, so spelling variants must not survive alongside the
    # refreshed names), then lay down the persisted set verbatim.
    for stale in [k for k in env if k.upper().startswith("JARVIS__") and k not in persisted]:
        del env[stale]
    # A persisted DODAIOS__* override travels under its own name: the new
    # process moves it to the JARVIS__ spelling when it starts, where it wins
    # over a persisted JARVIS__ value (dodaios/core/env_prefix.py).
    env.update(persisted)
    return env


def detached_creationflags() -> int:
    """Windows creationflags that make a child outlive its parent, windowless.

    ``DETACHED_PROCESS`` cuts the child loose from the parent's console/process
    group; ``CREATE_NO_WINDOW`` keeps ``pythonw`` from flashing a console;
    ``CREATE_BREAKAWAY_FROM_JOB`` lets the child survive if the parent is
    inside a Job Object that kills its members on close (the "Restart
    shut the window and nothing came back" failure). ``0`` on non-Windows
    (the caller uses ``start_new_session`` there instead).
    """
    if sys.platform == "win32":
        detached = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", _CREATE_BREAKAWAY_FROM_JOB)
        return detached | no_window | breakaway
    return 0


def detached_popen_kwargs(
    *, cwd: str | None = None, env: dict[str, str] | None = None
) -> dict[str, object]:
    """Popen kwargs for a child that must outlive this process, with valid stdio.

    ``DETACHED_PROCESS`` leaves stdin/stdout/stderr as invalid handles unless
    they are redirected; a boot-time write then kills the child before a
    window appears (the same defect ``maybe_reexec_through_branded_launcher``
    already fixed for the Start-Menu path).
    """
    kwargs: dict[str, object] = {
        "close_fds": True,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if cwd is not None:
        kwargs["cwd"] = cwd
    if env is not None:
        kwargs["env"] = env
    if sys.platform == "win32":
        kwargs["creationflags"] = detached_creationflags()
    else:
        kwargs["start_new_session"] = True
    return kwargs


def spawn_detached(
    argv: list[str],
    *,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    _popen: object | None = None,
) -> object:
    """Spawn ``argv`` so it outlives this process.

    Retries once without ``CREATE_BREAKAWAY_FROM_JOB`` when Windows refuses
    the flag (the parent is in a job that forbids breakaway — WinError 5).
    The child still starts; it just stays in the parent's job.
    """
    popen = _popen or subprocess.Popen
    kwargs = detached_popen_kwargs(cwd=cwd, env=env)
    flags = int(cast("int | None", kwargs.get("creationflags", 0)) or 0)
    try:
        return popen(argv, **kwargs)  # type: ignore[operator]  # noqa: S603
    except PermissionError:
        if sys.platform != "win32" or not (flags & _CREATE_BREAKAWAY_FROM_JOB):
            raise
        kwargs = dict(kwargs)
        kwargs["creationflags"] = flags & ~_CREATE_BREAKAWAY_FROM_JOB
        logging.getLogger(__name__).warning(
            "relauncher spawn denied CREATE_BREAKAWAY_FROM_JOB; retrying without it"
        )
        return popen(argv, **kwargs)  # type: ignore[operator]  # noqa: S603


def _existing_branded_launcher() -> Path | None:
    """Return an already-built branded launcher exe, or ``None``.

    Cheap existence check only — never copies, never smoke-starts. The Start
    Menu path owns creating the file; a restart just needs to find it. The
    current name wins; a copy under an earlier name (built by an earlier
    release, in its earlier per-user folder) is still the branded app.
    """
    if sys.platform != "win32":
        return None
    base = getattr(sys, "_base_executable", "") or ""
    local = os.environ.get("LOCALAPPDATA")
    folders = (WINDOWS_BRANDED_LAUNCHER_DIR_NAME, *LEGACY_WINDOWS_BRANDED_LAUNCHER_DIR_NAMES)
    candidates: list[Path] = []
    for name in _branded_launcher_names():
        candidates.append(Path(sys.executable).with_name(name))
        if base:
            candidates.append(Path(base).with_name(name))
        if local:
            candidates.extend(Path(local) / folder / "bin" / name for folder in folders)
    seen: set[str] = set()
    for cand in candidates:
        key = str(cand).casefold()
        if key in seen:
            continue
        seen.add(key)
        try:
            if cand.is_file() and cand.stat().st_size > 0:
                return cand
        except OSError:
            continue  # unreadable candidate; try the next home
    return None


def _branded_launcher_names() -> tuple[str, ...]:
    """The branded exe's file names for this instance, the current one first."""
    from dodaios.core.instance import current_instance

    instance = current_instance()
    return (
        instance.windows_branded_launcher_file_name,
        *instance.legacy_windows_branded_launcher_file_names,
    )


def _apply_branded_launch_env(env: dict[str, str], argv: list[str]) -> dict[str, str]:
    """Mark a branded-exe spawn so the child does not re-exec itself.

    ``fresh_user_env`` strips the one-process branding loop guard (a restart
    is a new launch chain). When THIS spawn *is* the branded exe, put the
    guard back so the child boots in-process and the PID we watch stays up.
    """
    if sys.platform != "win32" or not argv:
        return env
    branded_names = {name.casefold() for name in _branded_launcher_names()}
    if Path(argv[0]).name.casefold() not in branded_names:
        return env
    env = dict(env)
    env[WINDOWS_BRANDED_LAUNCH_ENV_VAR] = "1"
    branded = Path(argv[0])
    if (branded.parent.parent / "pyvenv.cfg").is_file():
        env.pop("__PYVENV_LAUNCHER__", None)
    else:
        venv_pythonw = Path(sys.executable).with_name("pythonw.exe")
        if venv_pythonw.is_file():
            env["__PYVENV_LAUNCHER__"] = str(venv_pythonw)
    return env


def launch_desktop_detached(*, _popen: object | None = None) -> object:
    """Start the desktop app so it outlives the terminal that asked for it.

    What ``jarvis`` typed into a terminal does: the same OS identity a restart
    uses (macOS LaunchServices bundle, Windows branded exe, Linux launcher
    module), detached, so the prompt returns at once and closing the terminal
    does not take the app with it. Unlike a restart, the terminal's own
    environment is kept verbatim — a ``JARVIS__*`` override set in that shell
    is exactly what the user meant — minus the one-process branding guard.
    """
    import dodaios

    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() != WINDOWS_BRANDED_LAUNCH_ENV_VAR.upper()
    }
    cmd = build_launch_command(sys.executable)
    cwd = str(Path(dodaios.__file__).resolve().parent.parent)
    return spawn_detached(
        cmd,
        cwd=cwd,
        env=mark_desktop_spawn(_apply_branded_launch_env(env, cmd)),
        _popen=_popen,
    )


def _restart_admin_port(cwd: str | Path | None = None) -> int:
    """Admin port the fresh instance will bind, including the instance offset."""
    from dodaios.core.instance import current_instance

    base = _DEFAULT_ADMIN_PORT
    root = Path(cwd) if cwd else None
    if root is not None:
        # Asked of the tree on disk at probe time: after an update the config
        # file carries whatever name the installed release gave it, and the
        # first of its names that exists is the configuration.
        names = read_update_contract(root).config_files
        cfg = next((root / name for name in names if (root / name).is_file()), None)
        try:
            import tomllib

            if cfg is not None:
                data = tomllib.loads(cfg.read_text(encoding="utf-8"))
                port = data.get("ui", {}).get("admin_api_port")
                if isinstance(port, int) and 1 <= port <= 65535:
                    base = port
        except (OSError, UnicodeDecodeError, ValueError, TypeError, AttributeError):
            pass  # unreadable config file → packaged default port
    return current_instance().port(base)


def _desktop_is_serving(
    *,
    cwd: str | Path | None = None,
    host: str = "127.0.0.1",
    timeout: float = 0.25,
    port: int | None = None,
    _connect=None,
) -> bool:
    """True when something is already accepting on this instance's admin port.

    Used to recognise a successful Windows branded hand-off: the python
    launcher PID dies on purpose after spawning ``DodaiosApp.exe``, and
    the new window process is a different PID. A listening port is the
    honest "the app came back" signal.
    """
    import socket

    connect = _connect or socket.create_connection
    port = port if port is not None else _restart_admin_port(cwd)
    try:
        with connect((host, port), timeout=timeout):
            return True
    except OSError:
        return False  # nothing accepted; that is the probe result


def pid_alive(pid: int) -> bool:
    """True if a process with ``pid`` currently exists. Never kills it.

    ``os.kill(pid, 0)`` is POSIX-safe (signal 0 only probes) but on Windows it
    routes to ``TerminateProcess`` for non-CTRL signals — so on Windows we probe
    with ``OpenProcess``/``WaitForSingleObject`` instead.
    """
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        SYNCHRONIZE = 0x00100000
        WAIT_TIMEOUT = 0x00000102  # still running; WAIT_OBJECT_0 (0) = exited
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if not handle:
            return False  # already gone (or no rights — treat as gone)
        try:
            return kernel32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, just not ours to signal
    return True


def wait_for_pid_exit(
    pid: int,
    *,
    timeout: float = 45.0,
    poll: float = 0.15,
    _alive=pid_alive,
    _now=time.monotonic,
    _sleep=time.sleep,
) -> bool:
    """Block until ``pid`` is gone (True) or ``timeout`` elapses (False)."""
    deadline = _now() + timeout
    while _now() < deadline:
        if not _alive(pid):
            return True
        _sleep(poll)
    return not _alive(pid)


def _arm_hard_exit_watchdog(delay: float, exit_fn) -> None:
    """Force-exit independently even when the GUI destroy call never returns."""

    def _force_exit() -> None:
        time.sleep(delay)
        exit_fn(0)

    threading.Thread(
        target=_force_exit,
        name="jarvis-restart-hard-exit",
        daemon=True,
    ).start()


def run_restart_quit_sequence(
    *,
    set_quit,
    destroy_window,
    pre_delay: float = 0.15,
    hard_exit_after: float = 0.7,
    _sleep=time.sleep,
    _exit=os._exit,
    _arm_watchdog=_arm_hard_exit_watchdog,
) -> None:
    """Quit the DYING app for a restart, hard-exiting if shutdown stalls.

    Runs in a daemon thread of the app being replaced. It (1) waits a beat so
    the HTTP 200 reaches the frontend, (2) marks the quit + destroys the window
    (the normal clean-shutdown path), then (3) **force-exits the process** if it
    is still alive after ``hard_exit_after`` seconds.

    The hard exit is the load-bearing part: the relauncher's fresh instance can
    only claim the single-instance mutex + TCP port once THIS process is gone.
    It is armed in an independent daemon thread *before* ``window.destroy``.
    A cross-thread destroy can itself block forever (the BUG-031 hazard), so a
    watchdog placed after that call is not a watchdog at all. If normal shutdown
    finishes first, the process ends and takes the daemon thread with it.

    Speed note (2026-06-21): for a RESTART the dying app does not need a full,
    leisurely clean shutdown — the fresh instance re-initialises every subsystem
    anyway. So the hard-exit cap is tight (0.7 s, was 10 s): a slow or hanging
    teardown (MCP session close, the BUG-031 window-destroy hang) is force-exited
    fast, freeing the lock + port for the fresh, fast-booting instance. The only
    cost is some teardown skipped on restart (e.g. an MCP subprocess re-spawned
    by the new instance) — acceptable for a controlled restart.
    """
    _sleep(pre_delay)
    try:
        set_quit()
    except Exception:  # noqa: BLE001, S110 — never block quit on callback error
        pass
    _arm_watchdog(hard_exit_after, _exit)
    try:
        destroy_window()
    except Exception:  # noqa: BLE001, S110 — destroy may be impossible; watchdog exits
        pass


def _new_instance_settled(
    pid,
    *,
    _alive=pid_alive,
    _sleep=time.sleep,
    _serving=None,
    checks: int = 8,
    interval: float = 1.0,
) -> bool:
    """True if a freshly spawned launcher actually came up.

    Two success signals, because they diverge on Windows:

    * The spawn PID stays alive for the whole grace — an in-process boot
      (macOS bundle, Linux, a python that did not re-exec).
    * The desktop admin port starts accepting — the Windows branded hand-off.
      ``python -m launcher`` (and even a branded spawn that still re-execs)
      exits within a second after starting ``DodaiosApp.exe``. Treating
      that exit as a bounce used to spawn two more copies that raced the
      first, and sometimes none of them kept the window (BUG-181).

    A true bounce (already-running secondary) dies AND never binds the
    port, so both signals stay false. An unverifiable pid is treated as
    success to avoid spinning needlessly.
    """
    serving = _serving if _serving is not None else _desktop_is_serving
    if not isinstance(pid, int) or pid <= 0:
        return True
    still_alive = True
    for _ in range(checks):
        _sleep(interval)
        if serving():
            return True
        if not _alive(pid):
            still_alive = False
    return still_alive or serving()


def _read_pending_update(root: Path) -> dict[str, object] | None:
    """Read and strictly validate a relaunch-time update transaction."""

    try:
        payload = json.loads((root / PENDING_UPDATE_FILENAME).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict) or payload.get("schema") != 1:
        return None
    previous = payload.get("previous_revision")
    target = payload.get("target_revision")
    profile = payload.get("profile")
    if not isinstance(previous, str) or not _REVISION_RE.fullmatch(previous):
        return None
    if not isinstance(target, str) or not _REVISION_RE.fullmatch(target):
        return None
    if profile not in {"full", "headless"}:
        return None
    return payload


def _managed_python(root: Path) -> str:
    """Use only the checkout venv for installer work when it is available."""

    if sys.platform == "win32":
        candidate = root / ".venv" / "Scripts" / "python.exe"
    else:
        candidate = root / ".venv" / "bin" / "python"
    return str(candidate if candidate.is_file() else Path(sys.executable))


#: The transcript of the last update's finalize step: every command it ran and
#: everything that command printed. The app is closed while this runs, so the
#: file is the only record of WHY an update rolled back. The one before it is
#: kept beside it with a ``.1`` suffix.
UPDATE_LOG_FILE_NAME = "update-install.log"

#: Where ``_run_update_command`` appends, or ``None`` to discard the output.
#: Set by ``finalize_pending_update`` for the duration of one finalize.
_update_log_path: Path | None = None


def update_log_path() -> Path | None:
    """``<data dir>/update-install.log``, or ``None`` when it cannot be resolved."""

    try:
        from dodaios.desktop_shell.desktop_log import desktop_log_path

        return desktop_log_path().parent / UPDATE_LOG_FILE_NAME
    except Exception:  # noqa: BLE001 - diagnostics only: an unresolvable log path must never block the update
        return None


def _start_update_log(path: Path | None) -> Path | None:
    """Rotate the previous transcript away and open a fresh one at ``path``."""

    if path is None:
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            os.replace(path, path.with_name(path.name + ".1"))
        path.write_text(
            f"# update finalize started {time.strftime('%Y-%m-%d %H:%M:%S')}\n",
            encoding="utf-8",
        )
    except OSError:  # diagnostics only: an unwritable log must never block the update
        return None
    return path


def _note_update_log(line: str) -> None:
    """Append one line of our own to the transcript, never failing."""

    logging.getLogger(__name__).info("update finalize: %s", line)
    if _update_log_path is None:
        return
    try:
        with _update_log_path.open("a", encoding="utf-8") as handle:
            handle.write(f"[{time.strftime('%H:%M:%S')}] {line}\n")
    except OSError:  # the same line already went to the desktop log above
        pass


#: What the install that started this app said about itself. An update is another run.
_INSTALL_RUN_ENV = frozenset(
    {"JARVIS_INSTALL_NO_PIP", "JARVIS_PAYLOAD_COMMIT", "JARVIS_AUTHENTICATED_REQUIREMENTS"}
)


def _run_update_command(cmd: list[str], *, root: Path, timeout: float) -> int:
    """Run a windowless update child and collapse every launch failure to -1.

    Its output goes to the update transcript (``update-install.log``) when one
    is open, and is discarded otherwise.
    """

    log_path = _update_log_path
    handle = None
    start = 0
    if log_path is not None:
        try:
            handle = log_path.open("ab")
            shown = redact_secrets(" ".join(cmd))
            handle.write(f"\n[{time.strftime('%H:%M:%S')}] $ {shown}\n".encode())
            handle.flush()
            start = handle.tell()
        except OSError:  # diagnostics only: the command still runs, its output is discarded
            handle = None
    sink: object = handle if handle is not None else subprocess.DEVNULL
    kwargs: dict[str, Any] = {
        "cwd": str(root),
        "env": {key: value for key, value in os.environ.items() if key not in _INSTALL_RUN_ENV},
        "stdin": subprocess.DEVNULL,
        "stdout": sink,
        "stderr": subprocess.STDOUT if handle is not None else subprocess.DEVNULL,
        "timeout": timeout,
        "check": False,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    code = -1
    try:
        code = subprocess.run(cmd, **kwargs).returncode
    except subprocess.TimeoutExpired:  # reported as -1 and written to the transcript
        if handle is not None:
            handle.write(f"[timed out after {timeout:.0f}s]\n".encode())
    except (OSError, subprocess.SubprocessError) as exc:  # reported as -1 and in the transcript
        if handle is not None:
            handle.write(f"[could not run: {exc}]\n".encode())
    finally:
        if handle is not None:
            try:
                handle.write(f"[exit {code}]\n".encode())
                handle.close()
            except OSError:  # diagnostics only: the exit code is already returned
                pass
            redact_file(cast(Path, log_path), start=start)
    return code


def _installer_command(root: Path, profile: str) -> list[str]:
    """Build the full, no-relaunch installer command for an update profile."""

    cmd = [
        _managed_python(root),
        str(root / "install" / "installer.py"),
        "--no-launch",
    ]
    cmd.append("--with-desktop" if profile == "full" else "--headless")
    return cmd


def _ui_bundle_ready(root: Path) -> bool:
    """Verify that the checked-out release owns a loadable JS/CSS entry set.

    The bundle directory is the one the tree on disk names in its update
    contract, read here so the answer always belongs to the revision that the
    preceding ``git reset`` checked out — the target, or the previous one after
    a rollback.
    """

    bundle_dir = read_update_contract(root).ui_bundle_dir
    dist = root.joinpath(*bundle_dir.split("/"))
    index = dist / "index.html"
    try:
        html = index.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    refs = {
        match.group(1).split("?", 1)[0]
        for match in re.finditer(r'(?:src|href)=["\']/?(assets/[^"\']+)', html)
    }
    if not any(ref.endswith(".js") for ref in refs):
        return False

    required = {f"{bundle_dir}/index.html"}
    for ref in refs:
        asset = dist / Path(ref)
        try:
            if not asset.is_file() or asset.stat().st_size <= 0:
                return False
        except OSError:
            return False
        required.add(f"{bundle_dir}/{ref}")

    for rel in required:
        if (
            _run_update_command(
                [*safe_git_prefix(), "ls-files", "--error-unmatch", "--", rel],
                root=root,
                timeout=30.0,
            )
            != 0
        ):
            return False
    return True


def _write_update_result(
    root: Path,
    *,
    ok: bool,
    rolled_back: bool,
    previous_revision: str,
    target_revision: str,
    failure_stage: str | None = None,
) -> None:
    """Persist a non-sensitive result for diagnostics after the new launch."""

    path = root / UPDATE_RESULT_FILENAME
    temp = path.with_suffix(path.suffix + ".tmp")
    payload = {
        "schema": 1,
        "ok": ok,
        "rolled_back": rolled_back,
        "previous_revision": previous_revision,
        "target_revision": target_revision,
        "completed_at": int(time.time()),
    }
    if failure_stage is not None:
        payload["failure_stage"] = failure_stage
    try:
        temp.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass


#: Upper bound for a release's rollback hook. It undoes what that release's
#: installer changed outside the checkout, which is file moves, not downloads.
_ROLLBACK_HOOK_TIMEOUT_S = 300.0


def _run_rollback_hook(root: Path, hook: str, *, previous: str, target: str) -> None:
    """Let the failed release undo what its installer changed, before it goes.

    Only the release that moved a config file or re-registered the desktop
    entry knows how to put it back, so the script comes from its tree and runs
    while that tree is still checked out. It must be a file the release tracks:
    a stray script in the checkout is never executed. Its failure is logged and
    never stops the rollback, which is the part that brings the app back.
    """
    log = logging.getLogger(__name__)
    script = root.joinpath(*hook.split("/"))
    tracked = _run_update_command(
        [*safe_git_prefix(), "ls-files", "--error-unmatch", "--", hook], root=root, timeout=30.0
    )
    if tracked != 0 or not script.is_file():
        log.warning("update rollback hook %s is not a tracked file; skipping it", hook)
        return
    rc = _run_update_command(
        [_managed_python(root), str(script), previous, target],
        root=root,
        timeout=_ROLLBACK_HOOK_TIMEOUT_S,
    )
    if rc != 0:
        log.warning("update rollback hook %s exited with %s; rolling back anyway", hook, rc)


#: Precious, small user state that must survive ANY update outcome. Copied to
#: a sibling directory OUTSIDE the checkout before the first ``git reset`` so
#: even a catastrophic tree replacement (the 2026-07-20 wipe lost API keys,
#: config, and wiki pages) can be recovered by hand. Large data/ databases are
#: deliberately excluded: git never touches untracked files, and a full copy
#: of a multi-hundred-MB data dir per update is not "best-effort" territory.
_STATE_SNAPSHOT_ITEMS: tuple[str | Path, ...] = (
    # Every name the config file may have; whichever exists is saved.
    *DEFAULT_CONTRACT.config_files,
    ".env",
    Path("data") / "credentials.json",
    Path("wiki") / "obsidian-vault",
)
_STATE_SNAPSHOT_KEEP = 3


def snapshot_user_state(root: Path) -> Path | None:
    """Copy precious user state to ``<root>.pre-update-state/<timestamp>/``.

    Best-effort belt-and-suspenders: an update must proceed even when the
    snapshot fails, and a snapshot failure must never raise. Returns the
    snapshot directory when at least one item was saved, else ``None``.
    Old snapshots beyond the newest ``_STATE_SNAPSHOT_KEEP`` are pruned.
    """
    import shutil

    base = root.parent / (root.name + ".pre-update-state")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = base / stamp
    saved = False
    for item in _STATE_SNAPSHOT_ITEMS:
        src = root / item
        try:
            if not src.exists():
                continue
            dst = target / item
            # Closed to other accounts before anything is in it: a copy takes its
            # source's mode only once it is complete, and never when it fails.
            base.mkdir(mode=0o700, exist_ok=True)
            os.chmod(base, 0o700)  # an earlier version left it open
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)
                try:
                    # credentials.json/.env carry secrets; match the 0600
                    # discipline of their creation sites (no-op on Windows).
                    os.chmod(dst, 0o600)
                except OSError:
                    pass
            saved = True
        except OSError:
            logging.getLogger(__name__).warning(
                "pre-update snapshot could not save %s", src, exc_info=True
            )
    if not saved:
        return None
    try:
        stamps = sorted((p for p in base.iterdir() if p.is_dir()), reverse=True)
        for old in stamps[_STATE_SNAPSHOT_KEEP:]:
            shutil.rmtree(old, ignore_errors=True)
    except OSError:
        pass
    return target


def finalize_pending_update(cwd: str | Path) -> bool:
    """Apply a fetched update while the old app is fully stopped.

    Success requires the complete installer and a tracked JavaScript bundle.
    Any failure resets the checkout to the exact previous revision and runs its
    installer once more before launch, so an incomplete update is never treated
    as installed.

    Every step and everything the installer prints lands in
    ``update-install.log`` beside the desktop log: the app is closed while this
    runs, so without that file a rollback would leave no reason anywhere.
    """

    global _update_log_path
    root = Path(cwd).resolve()
    payload = _read_pending_update(root)
    if payload is None:
        return True
    # Resolved before the reset below, so the path belongs to the running tree.
    _update_log_path = _start_update_log(update_log_path())
    try:
        return _finalize_pending_update(root, payload)
    finally:
        _update_log_path = None


def _head_revision(root: Path) -> str | None:
    """The commit that is checked out, ``None`` when git cannot say."""
    try:
        argv, env = passive_git(root, ["rev-parse", "HEAD"])
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=30.0,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):  # the reset reports what is wrong with git
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _finalize_pending_update(root: Path, payload: dict[str, object]) -> bool:
    """``finalize_pending_update`` once a transaction is known to be staged."""

    pending_path = root / PENDING_UPDATE_FILENAME
    managed = any((root / name).is_file() for name in MANAGED_MARKERS)
    if not managed or not (root / ".git").exists():
        _note_update_log("not a managed checkout — dropping the staged update")
        pending_path.unlink(missing_ok=True)
        return False

    previous = str(payload["previous_revision"])
    target = str(payload["target_revision"])
    profile = str(payload["profile"])
    if _head_revision(root) not in (None, previous, target):
        # The installer or git moved the checkout after this was staged. Installing
        # it now would put an older version back over a newer one.
        _note_update_log(f"the checkout has moved on — dropping the staged update to {target}")
        pending_path.unlink(missing_ok=True)
        return False

    snapshot_user_state(root)

    _note_update_log(f"installing {target} over {previous} (profile {profile})")

    target_reset_ok = (
        _run_update_command(
            [*person_git_prefix(hooks=True), "reset", "--hard", target], root=root, timeout=120.0
        )
        == 0
    )
    failure_stage = None
    rollback_hook: str | None = None
    if target_reset_ok:
        # Read before the installer runs: a failed install may leave the file
        # in any state, and the hook is needed exactly then.
        rollback_hook = read_update_contract(root).rollback_hook
        installer_ok = (
            _run_update_command(_installer_command(root, profile), root=root, timeout=3600.0)
            == 0
        )
        if not installer_ok:
            failure_stage = "installer"
            _note_update_log("the new release's installer failed")
        elif not _ui_bundle_ready(root):
            failure_stage = "bundle"
            _note_update_log("the new release has no complete UI bundle")
    else:
        failure_stage = "checkout"
        _note_update_log("could not check out the new release")
    if failure_stage is None:
        pending_path.unlink(missing_ok=True)
        _write_update_result(
            root,
            ok=True,
            rolled_back=False,
            previous_revision=previous,
            target_revision=target,
        )
        _note_update_log("update installed")
        return True

    _note_update_log(f"rolling back to {previous}")
    if rollback_hook is not None:
        _run_rollback_hook(root, rollback_hook, previous=previous, target=target)
    rollback_reset_ok = (
        _run_update_command(
            [*person_git_prefix(hooks=True), "reset", "--hard", previous], root=root, timeout=120.0
        )
        == 0
    )
    rollback_install_ok = False
    if rollback_reset_ok:
        rollback_install_ok = _run_update_command(
            _installer_command(root, profile), root=root, timeout=3600.0
        ) == 0 and _ui_bundle_ready(root)
    pending_path.unlink(missing_ok=True)
    rolled_back = rollback_reset_ok and rollback_install_ok
    _write_update_result(
        root,
        ok=False,
        rolled_back=rolled_back,
        failure_stage=failure_stage,
        previous_revision=previous,
        target_revision=target,
    )
    _note_update_log("rolled back" if rolled_back else "ROLLBACK INCOMPLETE")
    return False


def main(
    argv: list[str] | None = None,
    *,
    _wait=wait_for_pid_exit,
    _spawn=subprocess.Popen,
    _sleep=time.sleep,
    _alive=pid_alive,
    _settled=_new_instance_settled,
    _finalize_update=finalize_pending_update,
    _serving=None,
    _report=None,
    attempts: int = 3,
) -> int:
    """Wait for the old app to exit, then start a fresh launcher — verified.

    The single-instance lock frees only once the old process is gone, so we
    wait for that first. After spawning the new launcher we verify it actually
    came up — either the spawn PID stayed alive, or (on Windows) the branded
    child bound the admin port after this PID handed off. Retry only when
    neither signal is present, so a branded hand-off is not mistaken for a
    bounce and doubled.

    Returns ``2`` on bad argv, ``0`` once a new instance is confirmed up, ``1``
    if every spawn attempt failed to bring one up.
    """
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) < 2:
        return 2
    try:
        pid = int(argv[0])
    except ValueError:
        return 2
    cwd = argv[1]
    # Only supported desktop overrides cross this process boundary. The
    # instance identity still comes from the inherited instance environment.
    import argparse  # noqa: PLC0415

    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--port", type=int)
    parser.add_argument("--dev", action="store_true")
    parser.add_argument("--no-lock", action="store_true")
    try:
        options = parser.parse_args(argv[2:])
        launcher_args = _desktop_overrides(
            port=options.port,
            dev=options.dev,
            no_lock=options.no_lock,
        )
    except (SystemExit, ValueError):
        logging.getLogger(__name__).error("Invalid desktop restart overrides")
        return 2
    _report = _report or _report_restart_failure
    serving = (
        _serving
        if _serving is not None
        else (lambda: _desktop_is_serving(cwd=cwd, port=options.port))
    )

    try:
        from dodaios.desktop_shell.desktop_log import desktop_log_path, install_desktop_log_sink

        install_desktop_log_sink(desktop_log_path())
        logging.getLogger(__name__).info("relauncher: start parent_pid=%s cwd=%s", pid, cwd)
    except Exception:  # noqa: BLE001, S110 — a mute helper is what we had before
        pass

    # Everything below the finalize step may run against a checkout that holds
    # another release, so the package modules it needs are loaded first.
    _load_modules_needed_after_update()
    base_env = mark_desktop_spawn(fresh_user_env())
    cmd = build_launch_command(sys.executable, launcher_args=launcher_args)
    env = _apply_branded_launch_env(base_env, cmd)

    update_finalized = False
    for attempt in range(attempts):
        # Never launch into a still-held lock: the old process must be gone.
        if _alive(pid):
            parent_exited = _wait(pid, timeout=45.0 if attempt == 0 else 15.0)
            if not parent_exited:
                continue
        # Extra grace so the kernel finishes releasing the mutex + the TCP port
        # before the new launcher tries to claim them. Short — the kernel frees
        # both the instant the old PID is gone; this only covers the tail.
        _sleep(0.2)

        # Update only after the old interpreter has released imported native
        # modules. The finalizer runs the complete installer and rolls back on
        # any incomplete dependency, UI, or desktop-registration result.
        if not update_finalized:
            _finalize_update(cwd)
            update_finalized = True
            # The command above describes the tree this helper started from.
            # Whatever the finalizer left installed — the new release, or the
            # previous one after a rollback — says where its launcher lives.
            cmd = build_launch_command(
                sys.executable,
                launcher_args=launcher_args,
                contract=read_update_contract(cwd),
            )
            env = _apply_branded_launch_env(base_env, cmd)

        proc = spawn_detached(cmd, cwd=cwd, env=env, _popen=_spawn)
        new_pid = getattr(proc, "pid", None)
        logging.getLogger(__name__).info(
            "relauncher: spawn attempt %s pid=%s cmd=%s",
            attempt + 1,
            new_pid,
            cmd[0] if cmd else "",
        )
        if _settled(new_pid, _alive=_alive, _sleep=_sleep, _serving=serving):
            logging.getLogger(__name__).info("relauncher: new instance is up (pid=%s)", new_pid)
            return 0
    _report(pid, still_alive=_alive(pid))
    return 1


#: Package modules this helper imports inside functions that can run after a
#: pending update was applied. ``dodaios.setup.macos_app_bundle`` is macOS-only
#: work and is loaded only there.
_MODULES_NEEDED_AFTER_UPDATE = (
    "dodaios.core.frozen",
    "dodaios.core.instance",
    "dodaios.core.process_utils",
    "dodaios.desktop_shell.native_dialog",
)
_MACOS_MODULES_NEEDED_AFTER_UPDATE = ("dodaios.setup.macos_app_bundle",)


def _load_modules_needed_after_update() -> None:
    """Import, now, every package module this helper still calls later.

    Applying a pending update replaces the checkout under this process, and
    the new release may have moved or renamed the package. A function-level
    import that first ran after that point would read the NEW tree — or find
    nothing at all — while the rest of this process still is the old version,
    and the app would never come back. Loading the modules up front pins them
    to the version that started the helper; the later imports are then served
    from ``sys.modules``.
    """
    import importlib

    names = _MODULES_NEEDED_AFTER_UPDATE
    if sys.platform == "darwin":
        names = (*names, *_MACOS_MODULES_NEEDED_AFTER_UPDATE)
    for name in names:
        try:
            importlib.import_module(name)
        except Exception:  # noqa: BLE001 - the restart must still be attempted
            logging.getLogger(__name__).warning(
                "relauncher: could not preload %s", name, exc_info=True
            )


def _report_restart_failure(old_pid: int, *, still_alive: bool) -> None:
    """Say out loud that the restart did not bring the app back.

    The relauncher is a windowless helper: its return code goes nowhere and the
    app it was replacing is gone, so a failed restart used to look exactly like
    "the app closed and never came back" — until the user found the Start menu
    (live incident 2026-08-25). One native box, best-effort, never raises.
    """
    if still_alive:
        message = (
            f"{PRODUCT_NAME} could not restart: the previous instance (process "
            f"{old_pid}) has not exited. End it in the task manager, then start "
            f"{LAUNCHER_ENTRY_NAME} from the Start menu."
        )
    else:
        message = (
            f"{PRODUCT_NAME} could not restart: the new instance did not stay up. "
            f"Start {LAUNCHER_ENTRY_NAME} from the Start menu; the log file has the details."
        )
    logging.getLogger(__name__).error(message)
    try:
        from dodaios.core.process_utils import standard_error_is_visible

        if standard_error_is_visible():
            print(message, file=sys.stderr, flush=True)
            return  # a readable stderr (terminal, pipe, test capture) is enough
        from dodaios.desktop_shell.native_dialog import show_error_dialog

        show_error_dialog(f"{PRODUCT_NAME} restart failed", message)
    except Exception:  # noqa: BLE001, S110 — a helper that cannot show a box stays quiet
        pass


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
