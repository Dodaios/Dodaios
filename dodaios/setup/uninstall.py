"""Dodaios uninstaller — remove a local install cleanly for a re-test.

A download leaves FOUR things on a machine, and a plain folder-delete only
gets the first:

1. **The install folder** (``~/.dodaios``, ``~/.personal-jarvis`` before the
   rename) — code, the Python venv, the config file, ``data/`` and the
   ``.setup-complete`` marker. A folder that moved to its current name left a
   link at the earlier path; the link is removed as a link, never followed.
2. **Desktop-shell registration** (Windows Start menu + Installed Apps, a
   macOS ``.app`` bundle, or a Linux application-menu entry).
3. **A login-autostart entry** next to it (a Windows logon task / a macOS
   ``LaunchAgent`` / a Linux XDG ``.desktop``) — survives a folder delete and
   then points at nothing.
4. **API keys in the OS keyring** (service ``dodaios``, and ``personal-jarvis``
   from before the rename — Windows Credential Manager / macOS Keychain / Linux
   Secret Service) — survive a folder delete, so a fresh install would show
   them as "already set".

This module removes all four (with an explicit confirmation, a ``--dry-run``
preview and per-item ``--keep-*`` opt-outs) so "download → test → wipe → re-test"
is one command. It is intentionally cross-platform and has **no** heavy imports,
so it runs on a headless VPS as happily as on a laptop.

Self-delete note (Windows): when invoked as ``python -m dodaios --uninstall`` the
running interpreter lives INSIDE the folder we must delete, and Windows locks a
running ``.exe``/loaded ``.dll``. We can't ``rmtree`` our own venv there, so on
Windows we hand the final folder removal to a tiny detached batch that waits for
this process to exit and then deletes the tree. On POSIX the unlink succeeds
while we run (open handles keep working from memory), so we delete directly. The
``install/uninstall.ps1`` / ``install/uninstall.sh`` bootstraps sidestep the lock
entirely: they pass ``--keep-folder`` and remove the tree themselves from OUTSIDE
the venv.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.theme import Theme

from dodaios.core import config as cfg
from dodaios.core.branding import DEFAULT_INSTALL_DIR_NAME, LEGACY_DEFAULT_INSTALL_DIR_NAMES
from dodaios.core.identity_boot import resolve_config_file
from dodaios.core.identity_migration import LegacyState, inspect_legacy, is_directory_link
from dodaios.core.process_utils import wait_procs
from dodaios.setup.wizard import SECRETS

log = logging.getLogger(__name__)

# Same Charcoal + Gold palette as install/installer.py and the first-run wizard,
# so uninstalling reads as part of the same on-brand experience. Rich strips
# color on a non-TTY (headless/CI/piped), so these calls degrade to plain text.
_THEME = Theme(
    {
        "brand": "#e7c46e",
        "brand.bold": "bold #e7c46e",
        "ok": "#7ac88c",
        "muted": "#8c8c8c",
        "bad": "#e07a6e",
    }
)
_console = Console(theme=_THEME, highlight=False)


@dataclass(slots=True, frozen=True)
class UninstallPlan:
    """What an uninstall WOULD remove — computed without any side effect."""

    install_dir: Path
    is_jarvis_install: bool
    autostart_supported: bool
    autostart_entry: str | None
    keyring_keys: list[str] = field(default_factory=list)
    running_pids: list[int] = field(default_factory=list)
    #: Links that lead to the install folder from another path (the earlier
    #: folder name a move left behind). Removed with the folder, as links.
    install_links: tuple[Path, ...] = ()

    @property
    def config_file(self) -> Path:
        return resolve_config_file(self.install_dir)

    @property
    def data_dir(self) -> Path:
        return self.install_dir / "data"


# ---------------------------------------------------------------- discovery
def _looks_like_jarvis_install(path: Path) -> bool:
    """Safety guard: only ever touch a directory that really is a Jarvis tree.

    ``PROJECT_ROOT`` is derived from this package's own ``__file__``, so under
    normal use it is always the real install root. This guard is the
    belt-and-suspenders that stops a mis-set path (or a future caller) from
    handing ``rmtree`` an unrelated directory."""
    try:
        return (path / "dodaios").is_dir() and (path / "pyproject.toml").is_file()
    except OSError:
        return False


def _install_links(install_dir: Path, *, home: Path | None = None) -> tuple[Path, ...]:
    """Every link that leads to ``install_dir`` from a path an install may have used.

    That is each name the install folder has had in the home directory, and the
    path this program runs from. Only a link that leads to ``install_dir``
    itself is listed; a real folder or a link elsewhere is somebody else's.
    """
    home = home or Path.home()
    names = (DEFAULT_INSTALL_DIR_NAME, *LEGACY_DEFAULT_INSTALL_DIR_NAMES)
    candidates = [Path(cfg.PROJECT_ROOT), *(home / name for name in names)]
    target = os.path.normcase(os.path.abspath(install_dir))
    seen = {target}
    links: list[Path] = []
    for candidate in candidates:
        key = os.path.normcase(os.path.abspath(candidate))
        if key in seen:
            continue
        seen.add(key)
        if inspect_legacy(candidate, install_dir) is LegacyState.LINK_TO_CURRENT:
            links.append(Path(os.path.abspath(candidate)))
    return tuple(links)


def _remove_link(link: Path) -> None:
    """Remove a directory link itself, never what it leads to. Raises ``OSError``.

    ``unlink`` removes a symlink; a Windows junction or directory symlink is
    removed by ``rmdir``, which deletes the link and refuses a real folder that
    still holds anything. Neither call ever descends into the target.
    """
    if not is_directory_link(link):
        raise OSError(f"{link} is not a link")
    try:
        os.unlink(link)
    except OSError:  # A junction refuses unlink; rmdir removes it, and its own error propagates.
        os.rmdir(link)


def _remove_install_links(links: tuple[Path, ...]) -> None:
    for link in links:
        try:
            _remove_link(link)
            _console.print(f"    [ok]→ removed the link {escape(str(link))}.[/]")
        except OSError as exc:
            _console.print(
                f"    [bad]⚠ could not remove the link {escape(str(link))}: "
                f"{escape(str(exc))}[/]"
            )


def _credential_services() -> tuple[str, ...]:
    """The current credential service and every one an earlier version used."""
    return (cfg.KEYRING_SERVICE, *cfg.LEGACY_KEYRING_SERVICES)


def _macos_keychain_item_present(key: str) -> bool | None:
    """Attributes-only macOS Keychain lookup — never decrypts, never prompts.

    The Keychain guards the secret DATA of each item: any read of the value
    (``keyring.get_password``) pops one password dialog per item per binary.
    ``security find-generic-password`` WITHOUT ``-w`` returns only the item's
    attributes, which needs no access to the secret — so probing all secret
    slots stays silent. Returns ``None`` when the probe cannot answer (not
    macOS, or ``security`` unavailable) so the caller falls back. Every
    credential service counts, the legacy ones included."""
    if sys.platform != "darwin":
        return None
    for service in _credential_services():
        try:
            res = subprocess.run(  # noqa: S603, S607 — fixed argv, no shell
                ["security", "find-generic-password", "-s", service, "-a", key],
                capture_output=True,
                timeout=15,
                check=False,
            )
        except Exception:  # noqa: BLE001 — probe unavailable → generic fallback
            return None
        if res.returncode == 0:
            return True
    return False


def _macos_delete_keychain_items(key: str) -> bool:
    """Delete a macOS Keychain item WITHOUT ever reading it — so no prompt.

    Deletion needs no access to the secret data, only the read does. keyring's
    delete/verify path reads each item back, which turned one uninstall into
    dozens of per-item Keychain password dialogs. Duplicate service+account
    items can exist across keychains and ``security`` deletes one match per
    call — loop with a small safety cap. Returns True when at least one item
    was removed. Runs under every credential service, the legacy ones too."""
    if sys.platform != "darwin":
        return False
    gone_any = False
    for service in _credential_services():
        for _ in range(8):
            try:
                res = subprocess.run(  # noqa: S603, S607 — fixed argv, no shell
                    ["security", "delete-generic-password", "-s", service, "-a", key],
                    capture_output=True,
                    timeout=15,
                    check=False,
                )
            except Exception:  # noqa: BLE001 — best effort; delete_secret still runs
                break
            if res.returncode != 0:
                break
            gone_any = True
    return gone_any


def _file_fallback_copy_present(key: str) -> bool:
    """A copy in the portable 0600 file store must be uninstalled too.

    Saved there when the OS store was declined or locked; reading it never
    prompts on any OS."""
    try:
        store = cfg._FileCredStore()
        return any(store.get(service, key) is not None for service in _credential_services())
    except Exception:  # noqa: BLE001 — unreadable fallback counts as absent
        return False


def _uninstall_key_candidates() -> list[str]:
    """Every credential name worth probing: the wizard's first, then the rest.

    ``dodaios.setup.secret_slot_sources`` adds the fixed slots and the names computed
    at runtime that can be listed (computers, CLIs, plugin tokens, ...).
    """
    names = [spec.key for spec in SECRETS]
    try:
        from dodaios.setup.secret_slot_sources import all_secret_keys

        names.extend(sorted(all_secret_keys()))
    except Exception as exc:  # noqa: BLE001 — the wizard's slots are still probed
        _console.print(
            f"    [muted]→ some saved-key names could not be listed: {escape(str(exc))}[/]"
        )
    return list(dict.fromkeys(names))


def _keyring_keys_present() -> list[str]:
    """Which of Jarvis's known secret slots are actually stored in the keyring.

    Prefers a direct keyring probe (so an ENV-provided key is NOT mistaken for a
    stored one — we never delete ENV vars, they aren't ours). Falls back to the
    general getter only if the keyring module is unavailable.

    On macOS the probe never READS a secret: reading pops one Keychain password
    dialog per stored item (30+ dialogs before the user even confirmed the
    uninstall). The attributes-only ``security`` lookup answers presence
    silently; the file-fallback store is checked alongside it."""
    cfg._ensure_keyring_backend()
    probe = None
    try:
        import keyring

        def probe(key: str) -> str | None:
            for service in _credential_services():
                value = keyring.get_password(service, key)
                if value:
                    return value
            return None
    except Exception:  # noqa: BLE001 — no keyring module → fall back to the getter

        def probe(key: str) -> str | None:
            return cfg.get_secret(key)

    present: list[str] = []
    for key in _uninstall_key_candidates():
        try:
            stored = _macos_keychain_item_present(key)
            if stored is None:
                stored = bool(probe(key))
            # A copy in the 0600 file store (a declined or locked OS store)
            # counts on every OS.
            if stored or _file_fallback_copy_present(key):
                present.append(key)
        except Exception:  # noqa: BLE001, S112 — a single unreadable slot must not abort
            continue
    return present


def _find_running_instances(install_dir: Path) -> list:
    """Processes that keep the install tree busy — a still-running Jarvis app.

    Matches a process when its executable lives inside ``install_dir`` (the
    venv's python/pythonw and every console script), or when it is a Python
    interpreter whose command line references the install dir (a system python
    driving code from the tree). On Windows any such process keeps ``.exe`` /
    ``.dll`` / ``.pyd`` files locked, which is exactly what made the final
    folder delete fail with "access denied".

    The current process and its whole parent chain are always excluded — the
    uninstall itself runs from the venv when invoked as
    ``python -m dodaios --uninstall``, and killing our own bootstrap would abort
    the uninstall mid-flight. Best-effort: returns [] when psutil is missing.
    """
    try:
        import psutil
    except ImportError:
        return []

    root = os.path.normcase(str(install_dir.resolve())) + os.sep

    def _inside(raw: str | None) -> bool:
        if not raw:
            return False
        try:
            return os.path.normcase(os.path.realpath(raw)).startswith(root)
        except OSError:
            return False

    protected: set[int] = {os.getpid()}
    # A broken parent probe must not stop the scan.
    with contextlib.suppress(Exception):
        protected.update(p.pid for p in psutil.Process().parents())

    found = []
    for proc in psutil.process_iter(["pid", "exe", "name", "cmdline"]):
        try:
            if proc.info["pid"] in protected:
                continue
            if _inside(proc.info["exe"]):
                found.append(proc)
                continue
            # A system interpreter running code out of the install tree. Only
            # python-named processes qualify so an editor or file manager that
            # merely has the path on its command line is never touched.
            name = (proc.info["name"] or "").lower()
            if name.startswith("python") and any(
                _inside(arg) for arg in (proc.info["cmdline"] or [])[1:]
            ):
                found.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return found


def _stop_running_instances(install_dir: Path) -> int:
    """Stop every running Jarvis process before anything is removed.

    Graceful terminate first, hard kill for stragglers. Never raises — a
    process we cannot stop is reported and the uninstall carries on (the
    bootstrap scripts retry the folder delete and explain what still blocks
    it). Returns the number of processes that are gone.
    """
    try:
        import psutil
    except ImportError:
        _console.print(
            "    [muted]→ process check unavailable (psutil missing) — "
            "close Dodaios yourself if it is still running.[/]"
        )
        return 0

    procs = _find_running_instances(install_dir)
    if not procs:
        return 0

    for proc in procs:
        try:
            proc.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    _gone, alive = wait_procs(procs, timeout=6)
    for proc in alive:
        try:
            proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if alive:
        _gone, alive = wait_procs(alive, timeout=4)

    stopped = len(procs) - len(alive)
    if stopped:
        _console.print(
            f"    [ok]→ stopped the running Dodaios app "
            f"({stopped} process{'es' if stopped != 1 else ''}).[/]"
        )
    for proc in alive:
        # Reporting must never abort the uninstall (the process may vanish
        # between the wait and the name() lookup).
        with contextlib.suppress(Exception):
            _console.print(
                f"    [bad]⚠ could not stop process {proc.pid} "
                f"({escape(proc.name())}) — it may keep files locked.[/]"
            )
    return stopped


def _autostart_state() -> tuple[bool, str | None]:
    """(supported, entry_path) for the current install's login-autostart entry.

    Best-effort and never raises — an autostart probe failure must not block the
    uninstall (the folder + keys are the important removals)."""
    try:
        from dodaios.autostart import make_autostart_manager, resolve_launch_spec
        from dodaios.platform.capabilities import detect_capabilities

        manager = make_autostart_manager(detect_capabilities())
        status = manager.status(resolve_launch_spec(None))
        return status.supported, (status.entry_path if status.installed else None)
    except Exception:  # noqa: BLE001
        return False, None


def build_plan() -> UninstallPlan:
    """Inspect the machine and report what an uninstall would remove. Pure."""
    install_dir = Path(cfg.PROJECT_ROOT).resolve()
    supported, entry = _autostart_state()
    try:
        running = [p.pid for p in _find_running_instances(install_dir)]
    except Exception:  # noqa: BLE001 — a scan failure must not block the uninstall
        running = []
    return UninstallPlan(
        install_dir=install_dir,
        is_jarvis_install=_looks_like_jarvis_install(install_dir),
        autostart_supported=supported,
        autostart_entry=entry,
        keyring_keys=_keyring_keys_present(),
        running_pids=running,
        install_links=_install_links(install_dir),
    )


# ---------------------------------------------------------------- presentation
def _print_plan(plan: UninstallPlan, *, keep_keys: bool, keep_folder: bool) -> None:
    _console.print()
    _console.print(" [brand.bold]Uninstall Dodaios[/]")
    lines = [
        "[bad]This removes Dodaios from THIS machine.[/] "
        "It does not touch your accounts or anything you created elsewhere.\n",
    ]
    if plan.running_pids:
        n = len(plan.running_pids)
        lines.append(
            f"[brand]•[/] Stop the running Dodaios app first "
            f"([brand.bold]{n}[/] process{'es' if n != 1 else ''} still active)"
        )
    if not keep_folder:
        lines.append(
            f"[brand]•[/] Delete the install folder:\n    [muted]{escape(str(plan.install_dir))}[/]"
        )
        lines.append("    [muted](code, the Python environment, jarvis.toml, and data folder)[/]")
        for link in plan.install_links:
            lines.append(
                f"[brand]•[/] Remove the link to it (the folder's earlier name):\n"
                f"    [muted]{escape(str(link))}[/]"
            )
    if plan.autostart_entry:
        lines.append(
            f"[brand]•[/] Remove the login-autostart entry:\n"
            f"    [muted]{escape(plan.autostart_entry)}[/]"
        )
    else:
        lines.append("[brand]•[/] Login autostart: [muted]nothing to remove[/]")
    lines.append("[brand]•[/] Remove the operating-system app launcher and registration")
    if not keep_keys:
        if plan.keyring_keys:
            lines.append(
                f"[brand]•[/] Delete [brand.bold]{len(plan.keyring_keys)}[/] saved API key(s) "
                "from your system keychain"
            )
        else:
            lines.append("[brand]•[/] Saved API keys: [muted]none found in the keychain[/]")
    _console.print(Panel("\n".join(lines), border_style="brand", padding=(1, 2)))


def _confirm() -> bool:
    """Fail-closed confirmation — the user must type 'yes' to proceed."""
    try:
        answer = input("  Type 'yes' to remove Dodaios (anything else cancels): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in ("yes", "y")


# ---------------------------------------------------------------- removal steps
def _remove_desktop_registration() -> None:
    try:
        from dodaios.setup.desktop_integration import remove_desktop_integration

        report = remove_desktop_integration()
        if report.ok:
            _console.print("    [ok]→ desktop app registration removed.[/]")
        else:
            detail = "; ".join(report.warnings)
            _console.print(
                f"    [bad]⚠ desktop app registration cleanup was incomplete: {escape(detail)}[/]"
            )
    except Exception as exc:  # noqa: BLE001 - never abort uninstall on shell cleanup
        _console.print(
            f"    [bad]⚠ could not remove desktop app registration: {escape(str(exc))}[/]"
        )


def _remove_autostart() -> None:
    try:
        from dodaios.autostart import make_autostart_manager
        from dodaios.platform.capabilities import detect_capabilities

        manager = make_autostart_manager(detect_capabilities())
        # interactive=True: on Windows removing the logon task may show one UAC
        # prompt; macOS/Linux ignore the flag (per-user entry, no elevation).
        status = manager.uninstall(interactive=True)
        if status.supported:
            _console.print("    [ok]→ login-autostart entry removed.[/]")
        else:
            _console.print("    [muted]→ login autostart not supported here — skipped.[/]")
    except Exception as exc:  # noqa: BLE001 — never abort the uninstall on this
        _console.print(f"    [bad]⚠ could not remove the autostart entry: {escape(str(exc))}[/]")


def _remove_cli_commands(install_dir: Path) -> None:
    """Take `jarvis` / `personal-jarvis` off the PATH again.

    The links in ``~/.local/bin``, the shell-profile line and the Windows
    per-user Path entry all live outside the install folder, so a folder
    delete would leave dead commands behind.
    """
    try:
        from dodaios.setup.cli_path import remove_commands, retired_install_roots

        removed = remove_commands(install_dir, retired_roots=retired_install_roots(install_dir))
        if removed:
            _console.print("    [ok]→ terminal commands removed.[/]")
    except Exception as exc:  # noqa: BLE001 - never abort the uninstall on this
        _console.print(f"    [bad]⚠ could not remove the terminal commands: {escape(str(exc))}[/]")


def _remove_signing_identity() -> bool:
    """Remove the per-user macOS code-signing identity created during install."""
    if sys.platform != "darwin":
        return False
    try:
        from dodaios.setup.macos_signing_identity import remove_signing_identity

        removed = remove_signing_identity()
        if removed:
            _console.print("    [ok]→ local macOS signing identity removed.[/]")
        return removed
    except (ImportError, OSError, subprocess.SubprocessError, RuntimeError) as exc:
        log.warning("uninstall: could not remove macOS signing identity: %s", exc)
        _console.print(
            f"    [bad]⚠ could not remove the macOS signing identity: {escape(str(exc))}[/]"
        )
        return False


def _remove_windows_env_overrides() -> int:
    """Remove persisted ``JARVIS__*`` and ``DODAIOS__*`` entries from ``HKCU\\Environment``."""
    if sys.platform != "win32":
        return 0
    try:
        import winreg  # local import: Windows-only module
    except ImportError:
        log.debug("uninstall: winreg unavailable; skipping Windows registry env cleanup")
        return 0
    removed = 0
    try:
        access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, access) as key:
            names: list[str] = []
            idx = 0
            while True:
                try:
                    name, _val, _kind = winreg.EnumValue(key, idx)
                except OSError:
                    log.debug(
                        "uninstall: finished enumerating HKCU\\Environment after %d values", idx
                    )
                    break
                idx += 1
                if isinstance(name, str) and name.upper().startswith(("JARVIS__", "DODAIOS__")):
                    names.append(name)
            for name in names:
                try:
                    winreg.DeleteValue(key, name)
                    removed += 1
                except OSError as exc:
                    log.warning("uninstall: could not delete HKCU\\Environment\\%s: %s", name, exc)
    except OSError as exc:
        log.warning("uninstall: could not clean HKCU\\Environment overrides: %s", exc)
        return removed
    if removed:
        try:
            import ctypes

            ctypes.windll.user32.SendMessageTimeoutW(
                0xFFFF, 0x001A, 0, "Environment", 0x0002, 1000, None
            )
        except (ImportError, AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
            log.debug("uninstall: WM_SETTINGCHANGE broadcast skipped: %s", exc)
        _console.print(
            f"    [ok]→ removed {removed} user environment override(s) from Windows registry.[/]"
        )
    return removed


def _remove_keys(keys: list[str]) -> int:
    deleted = 0
    for key in keys:
        # macOS first: remove the Keychain item without ever reading it, so
        # the Keychain shows no password dialog (one per item otherwise).
        macos_gone = _macos_delete_keychain_items(key)
        # Shared cleanup for every OS: removes the platform keyring entry
        # (non-macOS) and the file-fallback copy. With the Keychain item
        # already gone this path reads nothing on macOS and stays silent.
        if cfg.delete_secret(key) or macos_gone:
            deleted += 1
    _remove_credential_bookkeeping()
    if deleted:
        _console.print(f"    [ok]→ removed {deleted} saved key(s) from the keychain.[/]")
    elif keys:
        _console.print("    [muted]→ no keychain keys were removed.[/]")
    return deleted


def _remove_credential_bookkeeping() -> None:
    """Remove the entries the app keeps beside the keys themselves.

    The migration marker (``__migrated_from__<legacy>``) under the current
    service, and on macOS the one vault item per service that holds every key
    (deleting it also takes keys whose names could not be listed). Deleting
    never reads a secret, so no Keychain dialog appears.
    """
    from dodaios.core.identity_migration import keyring_marker_key
    from dodaios.core.keychain_bundle import VAULT_ACCOUNT

    for legacy in cfg.LEGACY_KEYRING_SERVICES:
        marker = keyring_marker_key(legacy)
        _macos_delete_keychain_items(marker)
        cfg.delete_secret(marker)
    _macos_delete_keychain_items(VAULT_ACCOUNT)


def _running_inside(path: Path) -> bool:
    """True when the current interpreter lives inside ``path`` (self-hosted).

    On Windows this means the venv ``.exe``/DLLs are locked and we cannot delete
    the tree from within our own process."""
    try:
        exe = Path(sys.executable).resolve()
        path = path.resolve()
        return path == exe or path in exe.parents
    except OSError:
        return False


def _spawn_windows_self_deleter(target: Path) -> None:
    """Hand the folder removal to a detached batch that waits for us to exit.

    Uses ``ping`` (not ``timeout``) for its delays because ``timeout`` needs a
    console this detached process does not have. The batch retries until the
    tree is gone, then deletes itself. Spawned with CREATE_NO_WINDOW so no
    console flashes (AP-1) and DETACHED so it outlives this process."""
    pid = os.getpid()
    bat = Path(tempfile.gettempdir()) / f"jarvis_uninstall_{pid}.bat"
    script = textwrap.dedent(
        f"""\
        @echo off
        :waitloop
        tasklist /FI "PID eq {pid}" | find "{pid}" >nul
        if not errorlevel 1 (
            ping -n 2 127.0.0.1 >nul
            goto waitloop
        )
        :delloop
        rmdir /s /q "{target}" 2>nul
        if exist "{target}" (
            ping -n 2 127.0.0.1 >nul
            goto delloop
        )
        del "%~f0" >nul 2>&1
        """
    )
    bat.write_text(script, encoding="utf-8")
    creationflags = 0
    # DETACHED_PROCESS | CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP — the deleter
    # must survive our exit and never pop a window.
    for name in ("DETACHED_PROCESS", "CREATE_NO_WINDOW", "CREATE_NEW_PROCESS_GROUP"):
        creationflags |= getattr(subprocess, name, 0)
    subprocess.Popen(  # noqa: S603 — fixed cmd, no shell, self-authored batch
        ["cmd", "/c", str(bat)],
        creationflags=creationflags,
        close_fds=True,
    )


def _remove_folder(install_dir: Path) -> bool:
    """Remove the install tree. Returns True when it is gone (or scheduled to be).

    POSIX (and Windows when NOT self-hosted): direct ``rmtree``. Windows +
    self-hosted: schedule a detached deleter and report that it will finish a
    moment after we exit. A link is never followed: given one, only the link
    goes."""
    if is_directory_link(install_dir):
        _remove_install_links((install_dir,))
        return not os.path.lexists(install_dir)
    if sys.platform == "win32" and _running_inside(install_dir):
        try:
            _spawn_windows_self_deleter(install_dir)
            _console.print(
                "    [ok]→ the install folder will be removed a moment after this window closes.[/]"
            )
            return True
        except Exception as exc:  # noqa: BLE001
            _console.print(
                f"    [bad]⚠ could not schedule folder removal: {escape(str(exc))}[/]\n"
                f"    [muted]Delete it yourself: {escape(str(install_dir))}[/]"
            )
            return False
    try:
        shutil.rmtree(install_dir)
        _console.print("    [ok]→ install folder deleted.[/]")
        return True
    except Exception as exc:  # noqa: BLE001
        _console.print(
            f"    [bad]⚠ could not delete the folder: {escape(str(exc))}[/]\n"
            f"    [muted]Delete it yourself: {escape(str(install_dir))}[/]"
        )
        return False


# ---------------------------------------------------------------- orchestrator
def run_uninstall(
    *,
    assume_yes: bool = False,
    keep_keys: bool = False,
    keep_folder: bool = False,
    dry_run: bool = False,
) -> int:
    """Uninstall Dodaios from this machine.

    Returns: 0 success, 1 aborted by the user, 2 not a Jarvis install.
    """
    plan = build_plan()

    if not plan.is_jarvis_install:
        _console.print(
            f"[bad]This does not look like a Dodaios install:[/] "
            f"{escape(str(plan.install_dir))}\n[muted]Refusing to delete anything.[/]"
        )
        return 2

    _print_plan(plan, keep_keys=keep_keys, keep_folder=keep_folder)

    if dry_run:
        _console.print("  [muted](dry run — nothing was changed.)[/]\n")
        return 0

    if not assume_yes and not _confirm():
        _console.print("  [muted]Cancelled — nothing was changed.[/]\n")
        return 1

    _console.print()
    _console.print(" [brand.bold]Removing…[/]")

    # Order matters: stop the running app FIRST (a live process keeps venv
    # files locked on Windows and the folder delete would fail), then remove
    # every external registration and the keys, then the folder last — on
    # Windows the folder step may end this process's ability to do further
    # work if it self-deletes.
    _stop_running_instances(plan.install_dir)
    _remove_desktop_registration()
    _remove_autostart()
    _remove_cli_commands(plan.install_dir)
    _remove_signing_identity()
    _remove_windows_env_overrides()
    if not keep_keys:
        _remove_keys(plan.keyring_keys)
    if not keep_folder:
        # The links first: once the folder is gone they would dangle.
        _remove_install_links(plan.install_links)
        _remove_folder(plan.install_dir)

    _console.print()
    if keep_folder:
        # The bootstrap script (uninstall.ps1 / uninstall.sh) deletes the
        # folder next — claiming "removed" here would be dishonest if that
        # final step still fails.
        _console.print("  [ok]Cleanup done.[/] [muted]Removing the install folder itself…[/]\n")
    else:
        _console.print(
            "  [ok]Done.[/] [muted]Dodaios has been removed. "
            "Re-run the installer any time to start fresh.[/]\n"
        )
    return 0
