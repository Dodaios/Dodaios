"""Electron desktop shell discovery, selection, and on-demand managed provisioning.

Keeps module import cost near zero (stdlib only) so headless servers and the
desktop boot critical path pay nothing until a window is actually opened.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

ELECTRON_VERSION = "45.6.1"
SHELL_ENV_VAR = "DODAIOS_DESKTOP_SHELL"
BIN_ENV_VAR = "DODAIOS_ELECTRON_BIN"
_INSTALL_LOCK = threading.RLock()
_INSTALL_STATE: dict[str, dict[str, Any]] = {}
_INSTALL_THREADS: dict[str, threading.Thread] = {}


def shell_source_dir() -> Path:
    """Directory holding the committed Electron main/preload/browser-manager files."""
    return Path(__file__).resolve().parent / "electron_shell"


def shell_entrypoint() -> Path:
    """Path to the Electron shell's main.js entrypoint."""
    return shell_source_dir() / "main.js"


def managed_electron_root(data_dir: Path | None = None) -> Path:
    """Per-instance directory where Dodaios provisions its managed Electron binary."""
    if data_dir is None:
        from dodaios.core.config import DATA_DIR  # noqa: PLC0415

        data_dir = DATA_DIR
    return (Path(data_dir) / "desktop" / "electron").resolve()


def _platform_electron_candidates(base_dir: Path, platform_name: str | None = None) -> list[Path]:
    """Candidate executable paths inside an npm `electron` package directory."""
    plat = platform_name or sys.platform
    dist = base_dir / "node_modules" / "electron" / "dist"
    if plat == "win32":
        return [dist / "electron.exe", base_dir / "electron.exe"]
    if plat == "darwin":
        return [
            dist / "Electron.app" / "Contents" / "MacOS" / "Electron",
            base_dir / "Electron.app" / "Contents" / "MacOS" / "Electron",
        ]
    return [dist / "electron", base_dir / "electron"]


def find_electron_executable(
    data_dir: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    platform_name: str | None = None,
) -> Path | None:
    """Locate a runnable Electron binary without spawning any subprocesses.

    Resolution order:
      1. Explicit ``DODAIOS_ELECTRON_BIN`` override.
      2. Source-adjacent ``dodaios/ui/electron_shell/node_modules/electron/dist/...``.
      3. Managed runtime under ``<data_dir>/desktop/electron/...``.
      4. ``electron`` binary on ``PATH``.
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    plat = platform_name or sys.platform

    override = (environ.get(BIN_ENV_VAR) or "").strip()
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return candidate.resolve()

    search_roots = [shell_source_dir()]
    try:
        search_roots.append(managed_electron_root(data_dir))
    except OSError as exc:
        log.debug("Managed Electron root unavailable: %s", exc)

    for root in search_roots:
        for candidate in _platform_electron_candidates(root, plat):
            if candidate.is_file():
                return candidate.resolve()

    on_path = shutil.which("electron", path=environ.get("PATH"))
    if on_path:
        return Path(on_path).resolve()
    return None


def resolve_desktop_shell(
    data_dir: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Return ``'electron'`` or ``'pywebview'`` for the active desktop launch.

    ``DODAIOS_DESKTOP_SHELL`` accepts:
      * ``electron`` — prefer Electron when available (caller surfaces error if absent).
      * ``pywebview`` — force the legacy pywebview shell.
      * ``auto`` (default) — use Electron whenever both the binary and shell
        entrypoint are present; otherwise fall back cleanly to pywebview.
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    requested = (environ.get(SHELL_ENV_VAR) or "auto").strip().lower()
    if requested == "pywebview":
        return "pywebview"
    if requested == "electron":
        return "electron"
    if shell_entrypoint().is_file() and find_electron_executable(data_dir, env=environ) is not None:
        return "electron"
    return "pywebview"


def _install_snapshot_key(data_dir: Path | None) -> str:
    return str(managed_electron_root(data_dir))


def install_snapshot(data_dir: Path | None = None) -> dict[str, Any]:
    """Current status of the managed Electron shell runtime."""
    key = _install_snapshot_key(data_dir)
    exe = find_electron_executable(data_dir)
    source_ok = shell_entrypoint().is_file()
    with _INSTALL_LOCK:
        state = dict(_INSTALL_STATE.get(key, {}))
    return {
        "engine": resolve_desktop_shell(data_dir),
        "electron_available": bool(exe is not None and source_ok),
        "electron_path": str(exe) if exe is not None else "",
        "electron_version": ELECTRON_VERSION,
        "shell_source_ready": source_ok,
        "running": bool(state.get("running", False)),
        "percent": int(state.get("percent", 100 if exe else 0)),
        "detail": str(state.get("detail", "")),
        "error": str(state.get("error", "")),
    }


def _set_install_state(key: str, **updates: Any) -> None:
    with _INSTALL_LOCK:
        current = _INSTALL_STATE.get(key, {})
        current.update(updates)
        _INSTALL_STATE[key] = current


def _npm_executable() -> str | None:
    return shutil.which("npm.cmd" if sys.platform == "win32" else "npm") or shutil.which("npm")


def ensure_electron_runtime(data_dir: Path | None = None) -> Path:
    """Synchronously provision Electron into ``<data_dir>/desktop/electron`` if absent."""
    existing = find_electron_executable(data_dir)
    if existing is not None:
        return existing
    npm = _npm_executable()
    if not npm:
        raise RuntimeError(
            "Node.js / npm is required to provision the Electron desktop runtime."
        )
    root = managed_electron_root(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    key = str(root)
    _set_install_state(
        key,
        running=True,
        percent=15,
        detail=f"Installing Electron {ELECTRON_VERSION}...",
        error="",
    )
    manifest_pkg = root / "package.json"
    if not manifest_pkg.is_file():
        manifest_pkg.write_text(
            json.dumps(
                {
                    "name": "dodaios-electron-runtime",
                    "private": True,
                    "version": "1.0.0",
                    "allowScripts": ["electron"],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    cmd = [
        npm,
        "install",
        "--no-audit",
        "--no-fund",
        "--prefer-offline",
        f"electron@{ELECTRON_VERSION}",
    ]
    proc = subprocess.run(  # noqa: S603
        cmd,
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-400:]
        _set_install_state(
            key,
            running=False,
            percent=0,
            detail="",
            error=f"Electron install failed (exit {proc.returncode}): {detail}",
        )
        raise RuntimeError(f"Electron install failed (exit {proc.returncode}): {detail}")

    exe = find_electron_executable(data_dir)
    if exe is None:
        install_script = root / "node_modules" / "electron" / "install.js"
        node = shutil.which("node")
        if install_script.is_file() and node:
            subprocess.run(  # noqa: S603
                [node, str(install_script)],
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                check=False,
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
            exe = find_electron_executable(data_dir)
    if exe is None:
        _set_install_state(
            key,
            running=False,
            percent=0,
            detail="",
            error="Electron package installed, but the executable was not found.",
        )
        raise RuntimeError("Electron package installed, but the executable was not found.")

    atomic_manifest = root / "installed.json"
    tmp = atomic_manifest.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(
            {
                "electron_version": ELECTRON_VERSION,
                "executable": str(exe),
                "installed_at": time.time(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    os.replace(tmp, atomic_manifest)
    _set_install_state(key, running=False, percent=100, detail="Ready", error="")
    return exe


def start_electron_install(data_dir: Path | None = None) -> dict[str, Any]:
    """Begin provisioning Electron on a background daemon thread (idempotent)."""
    key = _install_snapshot_key(data_dir)
    if find_electron_executable(data_dir) is not None:
        return install_snapshot(data_dir)
    with _INSTALL_LOCK:
        existing_thread = _INSTALL_THREADS.get(key)
        if existing_thread is not None and existing_thread.is_alive():
            return install_snapshot(data_dir)
        _set_install_state(
            key,
            running=True,
            percent=5,
            detail="Preparing Electron desktop runtime...",
            error="",
        )

        def _worker() -> None:
            try:
                ensure_electron_runtime(data_dir)
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                log.warning("Electron runtime provisioning failed: %s", exc)
                _set_install_state(key, running=False, percent=0, detail="", error=str(exc))

        thread = threading.Thread(target=_worker, name="dodaios-electron-install", daemon=True)
        _INSTALL_THREADS[key] = thread
        thread.start()
    return install_snapshot(data_dir)
