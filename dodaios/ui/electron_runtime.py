"""Electron desktop shell discovery, selection, and zero-Node managed provisioning.

Keeps module import cost near zero (stdlib only) so headless servers and the
desktop boot critical path pay nothing until a window is actually opened.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import shutil
import stat
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

ELECTRON_VERSION = "45.6.1"
SHELL_ENV_VAR = "DODAIOS_DESKTOP_SHELL"
BIN_ENV_VAR = "DODAIOS_ELECTRON_BIN"
MIRROR_ENV_VAR = "DODAIOS_ELECTRON_MIRROR"
NO_AUTO_ENV_VAR = "DODAIOS_NO_AUTO_ELECTRON"
_OFFICIAL_RELEASE_BASE = (
    f"https://github.com/electron/electron/releases/download/v{ELECTRON_VERSION}"
)
_DOWNLOAD_CHUNK_BYTES = 256 * 1024
_HTTP_TIMEOUT_S = 60.0
_AUTO_PROVISION_DELAY_S = 5.0
_USER_AGENT = f"Dodaios-Desktop-Electron-Provisioner/{ELECTRON_VERSION}"

_INSTALL_LOCK = threading.RLock()
_INSTALL_STATE: dict[str, dict[str, Any]] = {}
_INSTALL_THREADS: dict[str, threading.Thread] = {}
_AUTO_SCHEDULED: set[str] = set()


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
    """Candidate executable paths inside a managed runtime or npm electron directory."""
    plat = platform_name or sys.platform
    runtime = base_dir / "runtime"
    dist = base_dir / "node_modules" / "electron" / "dist"
    if plat == "win32":
        return [runtime / "electron.exe", dist / "electron.exe", base_dir / "electron.exe"]
    if plat == "darwin":
        return [
            runtime / "Electron.app" / "Contents" / "MacOS" / "Electron",
            dist / "Electron.app" / "Contents" / "MacOS" / "Electron",
            base_dir / "Electron.app" / "Contents" / "MacOS" / "Electron",
        ]
    return [runtime / "electron", dist / "electron", base_dir / "electron"]


def _electron_asset_name(
    platform_name: str | None = None,
    machine: str | None = None,
) -> str:
    """Official Electron GitHub Release ZIP filename for this OS + CPU architecture."""
    plat = (platform_name or sys.platform).lower()
    raw_arch = (machine or platform.machine() or "").strip().lower()
    if raw_arch in {"arm64", "aarch64"}:
        arch = "arm64"
    elif raw_arch in {"x86_64", "amd64", "x64"}:
        arch = "x64"
    else:
        raise RuntimeError(f"Unsupported CPU architecture for Electron runtime: {raw_arch!r}")

    if plat == "win32":
        os_tag = "win32"
    elif plat == "darwin":
        os_tag = "darwin"
    elif plat.startswith("linux"):
        os_tag = "linux"
    else:
        raise RuntimeError(f"Unsupported operating system for Electron runtime: {plat!r}")
    return f"electron-v{ELECTRON_VERSION}-{os_tag}-{arch}.zip"


def _read_env(environ: Mapping[str, str], suffix: str) -> str:
    """Read a Dodaios env var under either its ``DODAIOS_`` or adopted ``JARVIS_`` prefix.

    ``dodaios.__init__`` moves ``DODAIOS_<NAME>`` to ``JARVIS_<NAME>`` on import
    (``dodaios.core.env_prefix``), while tests or post-import callers may set
    ``DODAIOS_<NAME>`` directly. Checking both keeps every caller consistent.
    """
    return (environ.get(f"DODAIOS_{suffix}") or environ.get(f"JARVIS_{suffix}") or "").strip()


def _release_base_url(env: Mapping[str, str] | None = None) -> str:
    environ: Mapping[str, str] = os.environ if env is None else env
    override = (
        _read_env(environ, "ELECTRON_MIRROR") or environ.get("ELECTRON_MIRROR") or ""
    ).strip().rstrip("/")
    return override or _OFFICIAL_RELEASE_BASE


def _validated_release_url(base_url: str, filename: str) -> str:
    """Build and validate a download URL."""
    return _secure_url(f"{base_url.rstrip('/')}/{filename.lstrip('/')}")


def _secure_url(url: str) -> str:
    """``url`` when it is HTTPS (or loopback HTTP, for local tests); raises otherwise."""
    parsed = urlparse(url)
    if parsed.scheme == "https" and parsed.netloc:
        return url
    if parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}:
        return url
    raise RuntimeError(f"Refusing insecure Electron download URL: {url}")


class _SecureRedirects(HTTPRedirectHandler):
    """The checksums and the archive come from one place: over plain http, whoever
    is on the way supplies both."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        return super().redirect_request(req, fp, code, msg, headers, _secure_url(newurl))


def urlopen(req: Request, timeout: float) -> Any:
    return build_opener(_SecureRedirects).open(req, timeout=timeout)


def _parse_shasums256(text: str, asset_name: str) -> str:
    """Extract the expected lowercase SHA-256 hex digest for ``asset_name``."""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, name = parts[0].strip().lower(), parts[1].strip().lstrip("*")
        if name == asset_name and len(digest) == 64:
            return digest
    raise RuntimeError(f"Expected SHA-256 digest for {asset_name} not found in SHASUMS256.txt")


def _extract_zip_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, dest_root: Path) -> None:
    """Safely extract one ZIP entry, preserving POSIX symlinks and executable bits."""
    target = (dest_root / info.filename).resolve()
    if not target.is_relative_to(dest_root):
        raise RuntimeError(f"Refusing path traversal entry in Electron archive: {info.filename!r}")
    if info.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        return

    target.parent.mkdir(parents=True, exist_ok=True)
    unix_mode = info.external_attr >> 16
    if os.name != "nt" and stat.S_ISLNK(unix_mode):
        link_target = zf.read(info).decode("utf-8")
        resolved_link = (target.parent / link_target).resolve()
        if not resolved_link.is_relative_to(dest_root):
            raise RuntimeError(
                f"Refusing symlink escaping Electron runtime directory: {info.filename!r}"
            )
        if target.exists() or target.is_symlink():
            target.unlink()
        os.symlink(link_target, target)
        return

    with zf.open(info, "r") as src, target.open("wb") as dst:
        shutil.copyfileobj(src, dst, length=_DOWNLOAD_CHUNK_BYTES)
    if os.name != "nt" and unix_mode:
        perms = (stat.S_IMODE(unix_mode) & 0o777) | 0o600
        target.chmod(perms)


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """Extract an Electron ZIP archive safely into ``dest_dir``."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            _extract_zip_entry(zf, info, dest_root)


def _swap_runtime_dir(staging: Path, target: Path) -> None:
    """Atomically swap ``staging`` into ``target`` across Windows, macOS, and Linux."""
    backup = target.parent / f".{target.name}.old.{os.getpid()}.{time.time_ns()}"
    if target.exists():
        target.rename(backup)
    try:
        staging.rename(target)
    except OSError:
        if backup.exists() and not target.exists():
            backup.rename(target)
        raise
    if backup.exists():
        shutil.rmtree(backup, ignore_errors=True)


def find_electron_executable(
    data_dir: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    platform_name: str | None = None,
) -> Path | None:
    """Locate a runnable Electron binary without spawning any subprocesses.

    Resolution order:
      1. Explicit ``DODAIOS_ELECTRON_BIN`` override.
      2. Source-adjacent ``dodaios/ui/electron_shell/...``.
      3. Managed runtime under ``<data_dir>/desktop/electron/...``.
      4. ``electron`` binary on ``PATH``.
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    plat = platform_name or sys.platform

    override = _read_env(environ, "ELECTRON_BIN")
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
    requested = (_read_env(environ, "DESKTOP_SHELL") or "auto").lower()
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


def _write_installed_manifest(root: Path, exe: Path, method: str) -> None:
    atomic_manifest = root / "installed.json"
    tmp = atomic_manifest.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(
            {
                "electron_version": ELECTRON_VERSION,
                "executable": str(exe),
                "method": method,
                "installed_at": time.time(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    os.replace(tmp, atomic_manifest)


def _download_file_with_sha256(url: str, dest: Path, key: str) -> str:
    """Stream-download ``url`` to ``dest`` while reporting live progress and SHA-256."""
    req = Request(url, headers={"User-Agent": _USER_AGENT})  # noqa: S310 — validated URL
    hasher = hashlib.sha256()
    downloaded = 0
    with urlopen(req, timeout=_HTTP_TIMEOUT_S) as resp, dest.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        last_pct = 10
        while True:
            chunk = resp.read(_DOWNLOAD_CHUNK_BYTES)
            if not chunk:
                break
            out.write(chunk)
            hasher.update(chunk)
            downloaded += len(chunk)
            if total > 0:
                pct = 10 + int(min(1.0, downloaded / total) * 72)
                if pct != last_pct:
                    last_pct = pct
                    mb_done = downloaded / (1024 * 1024)
                    mb_total = total / (1024 * 1024)
                    _set_install_state(
                        key,
                        running=True,
                        percent=pct,
                        detail=(
                            f"Downloading Electron {ELECTRON_VERSION} "
                            f"({mb_done:.0f}/{mb_total:.0f} MB)..."
                        ),
                        error="",
                    )
    return hasher.hexdigest().lower()


def _download_official_electron_zip(
    root: Path,
    key: str,
    *,
    platform_name: str | None = None,
    machine: str | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Download, SHA-256 verify, and extract the official prebuilt Electron ZIP."""
    plat = platform_name or sys.platform
    asset_name = _electron_asset_name(plat, machine)
    base_url = _release_base_url(env)
    shasums_url = _validated_release_url(base_url, "SHASUMS256.txt")
    archive_url = _validated_release_url(base_url, asset_name)

    _set_install_state(
        key,
        running=True,
        percent=8,
        detail=f"Fetching Electron {ELECTRON_VERSION} checksums...",
        error="",
    )
    req = Request(shasums_url, headers={"User-Agent": _USER_AGENT})  # noqa: S310
    with urlopen(req, timeout=_HTTP_TIMEOUT_S) as resp:
        shasums_text = resp.read().decode("utf-8", errors="replace")
    expected_sha = _parse_shasums256(shasums_text, asset_name)

    zip_tmp = root / f".{asset_name}.{os.getpid()}.tmp"
    staging = root / f".runtime-staging-{os.getpid()}-{time.time_ns()}"
    try:
        actual_sha = _download_file_with_sha256(archive_url, zip_tmp, key)
        if actual_sha != expected_sha:
            raise RuntimeError(
                f"Electron archive SHA-256 mismatch for {asset_name}: "
                f"expected {expected_sha[:12]}..., got {actual_sha[:12]}..."
            )
        _set_install_state(
            key,
            running=True,
            percent=88,
            detail=f"Extracting Electron {ELECTRON_VERSION}...",
            error="",
        )
        _safe_extract_zip(zip_tmp, staging)
        runtime_dir = root / "runtime"
        _swap_runtime_dir(staging, runtime_dir)
    finally:
        zip_tmp.unlink(missing_ok=True)
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

    exe = next((c for c in _platform_electron_candidates(root, plat) if c.is_file()), None)
    if exe is None:
        raise RuntimeError(f"Electron archive {asset_name} extracted without executable.")
    return exe.resolve()


def _npm_executable() -> str | None:
    return shutil.which("npm.cmd" if sys.platform == "win32" else "npm") or shutil.which("npm")


def _install_via_npm(root: Path, key: str) -> Path:
    """Fallback provisioning path using npm when direct ZIP download is unavailable."""
    npm = _npm_executable()
    if not npm:
        raise RuntimeError("npm is not installed for fallback Electron provisioning.")
    _set_install_state(
        key,
        running=True,
        percent=20,
        detail=f"Installing Electron {ELECTRON_VERSION} via npm...",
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
        raise RuntimeError(f"Electron npm install failed (exit {proc.returncode}): {detail}")

    exe = next((c for c in _platform_electron_candidates(root) if c.is_file()), None)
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
            exe = next((c for c in _platform_electron_candidates(root) if c.is_file()), None)
    if exe is None:
        raise RuntimeError("Electron package installed, but the executable was not found.")
    return exe.resolve()


def ensure_electron_runtime(
    data_dir: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    platform_name: str | None = None,
    machine: str | None = None,
) -> Path:
    """Synchronously provision Electron into ``<data_dir>/desktop/electron`` if absent.

    Downloads and SHA-256-verifies the official prebuilt Electron archive in pure
    Python (no Node.js or npm required). Falls back to ``npm`` only if the direct
    download fails and ``npm`` is present on ``PATH``.
    """
    existing = find_electron_executable(data_dir, env=env, platform_name=platform_name)
    if existing is not None:
        return existing
    root = managed_electron_root(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    key = str(root)
    _set_install_state(
        key,
        running=True,
        percent=5,
        detail=f"Preparing Electron {ELECTRON_VERSION}...",
        error="",
    )
    method = "direct-zip"
    try:
        exe = _download_official_electron_zip(
            root,
            key,
            platform_name=platform_name,
            machine=machine,
            env=env,
        )
    except (OSError, RuntimeError, HTTPError, URLError, zipfile.BadZipFile) as direct_exc:
        log.warning("Direct Electron ZIP download failed (%s)", direct_exc)
        if _npm_executable() is None:
            _set_install_state(key, running=False, percent=0, detail="", error=str(direct_exc))
            raise RuntimeError(f"Electron download failed: {direct_exc}") from direct_exc
        method = "npm-fallback"
        try:
            exe = _install_via_npm(root, key)
        except (OSError, RuntimeError, subprocess.SubprocessError) as npm_exc:
            msg = f"Electron install failed: {direct_exc}; npm fallback: {npm_exc}"
            _set_install_state(key, running=False, percent=0, detail="", error=msg)
            raise RuntimeError(msg) from npm_exc

    _write_installed_manifest(root, exe, method)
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


def maybe_auto_provision_electron(
    data_dir: Path | None = None,
    *,
    delay_s: float = _AUTO_PROVISION_DELAY_S,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Schedule off-boot-path Electron provisioning when auto shell fell back to pywebview.

    Never runs during tests, when ``DODAIOS_DESKTOP_SHELL=pywebview`` is set,
    when ``DODAIOS_NO_AUTO_ELECTRON=1`` is set, or when Electron is already present.
    Returns ``True`` when a background download timer was newly scheduled.
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    if environ.get("PYTEST_CURRENT_TEST"):
        return False
    if _read_env(environ, "NO_AUTO_ELECTRON") == "1":
        return False
    requested = (_read_env(environ, "DESKTOP_SHELL") or "auto").lower()
    if requested == "pywebview":
        return False
    if not shell_entrypoint().is_file():
        return False
    if find_electron_executable(data_dir, env=environ) is not None:
        return False

    key = _install_snapshot_key(data_dir)
    with _INSTALL_LOCK:
        if key in _AUTO_SCHEDULED:
            return False
        existing_thread = _INSTALL_THREADS.get(key)
        if existing_thread is not None and existing_thread.is_alive():
            return False
        _AUTO_SCHEDULED.add(key)

    def _trigger() -> None:
        log.info(
            "Starting background provisioning of Electron %s for native in-app browser",
            ELECTRON_VERSION,
        )
        start_electron_install(data_dir)

    timer = threading.Timer(max(0.0, float(delay_s)), _trigger)
    timer.daemon = True
    timer.name = "dodaios-electron-autoprovision"
    timer.start()
    return True
