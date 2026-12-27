"""Python-side supervisor and control bridge for the Dodaios Electron desktop shell.

Spawns ``dodaios/ui/electron_shell/main.js`` pointing at the live FastAPI
backend, waits for the loopback control handshake on stdout, and implements the
same window/surface contract as the legacy pywebview host so ``DesktopApp`` and
``desktop_routes.py`` work identically with zero duplicate routing logic.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from dodaios.core.process_tree import ProcessTree, make_process_tree
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.platform.own_windows import register_window_process, unregister_window_process
from dodaios.ui.electron_runtime import find_electron_executable, shell_source_dir

log = logging.getLogger(__name__)

_READY_TIMEOUT_S = 20.0
_RPC_TIMEOUT_S = 5.0
_SHUTDOWN_WAIT_S = 3.0


def _pick_free_loopback_port() -> int:
    """Reserve an ephemeral loopback TCP port for Electron's local CDP endpoint."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@dataclass(frozen=True)
class ElectronLaunchConfig:
    """Immutable launch specification for one Electron desktop shell process."""

    app_url: str
    window_title: str
    theme_background: str
    session_token: str
    broker_token: str
    user_data_dir: Path | None = None
    icon_path: Path | None = None
    frameless: bool = True
    allow_cdp: bool = True
    allowed_drag_dirs: tuple[Path, ...] = ()
    data_dir: Path | None = None
    app_name: str = ""
    app_user_model_id: str = ""
    relaunch_command: str = ""
    relaunch_display_name: str = ""
    linux_wm_class: str = ""
    linux_desktop_name: str = ""


def _resolve_shell_icon_path(*, platform_name: str | None = None) -> Path | None:
    """Resolve the best window/dock icon format for the Electron shell on this OS.

    Windows uses the multi-resolution ``.ico`` (matching Start-Menu and taskbar
    shortcuts); macOS and Linux prefer the bundled ``.png`` because Electron's
    ``dock.setIcon`` and X11/Wayland window icons decode PNG rather than ICO.
    """
    plat = platform_name or sys.platform
    if plat != "win32":
        try:
            from dodaios.assets import bundled_app_icon_png  # noqa: PLC0415

            png = bundled_app_icon_png()
            if png is not None and png.is_file():
                return Path(png)
        except (ImportError, OSError) as exc:
            log.debug("PNG icon path unavailable for Electron shell: %s", exc)
    try:
        from dodaios.ui.icon_utils import project_icon_path  # noqa: PLC0415

        candidate = project_icon_path()
        if candidate is not None:
            return Path(candidate)
    except (ImportError, OSError) as exc:
        log.debug("Window icon path unavailable for Electron shell: %s", exc)
    return None


def _resolve_windows_relaunch_target() -> Path | None:
    """Resolve the Windows relaunch executable matching the Start-Menu shortcut."""
    try:
        from dodaios.ui.icon_utils import ensure_branded_launcher_exe  # noqa: PLC0415

        branded = ensure_branded_launcher_exe()
        if branded is not None and (branded.parent.parent / "pyvenv.cfg").is_file():
            return branded
    except (ImportError, OSError) as exc:
        log.debug("Branded launcher lookup unavailable for Electron shell: %s", exc)

    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    if pythonw.exists():
        return pythonw
    return exe if exe.exists() else None


def _resolve_windows_relaunch_command(
    identity: Any, *, platform_name: str | None = None
) -> str:
    """Return the Windows taskbar RelaunchCommand for ``identity``."""
    plat = platform_name or sys.platform
    if plat != "win32":
        return ""
    extra_args = tuple(getattr(identity, "launcher_args", ()) or ())
    try:
        from dodaios.core.frozen import is_frozen  # noqa: PLC0415

        if is_frozen():
            exe = Path(sys.executable)
            if not exe.exists():
                return ""
            return " ".join((f'"{exe}"', *extra_args))
    except (ImportError, OSError) as exc:
        log.debug("Frozen-state probe unavailable for Electron relaunch command: %s", exc)

    target = _resolve_windows_relaunch_target()
    if target is None:
        return ""
    args = " ".join(("-m", "dodaios.ui.web.launcher", *extra_args))
    return f'"{target}" {args}'


def _resolve_desktop_identity_fields(*, platform_name: str | None = None) -> dict[str, str]:
    """Resolve per-instance OS desktop identity forwarded to Electron."""
    plat = platform_name or sys.platform
    try:
        from dodaios.core.instance import current_instance  # noqa: PLC0415

        identity = current_instance()
    except (ImportError, OSError, ValueError) as exc:
        log.debug("Instance identity unavailable for Electron shell: %s", exc)
        return {}
    fields: dict[str, str] = {
        "app_name": identity.display_name,
        "app_user_model_id": "",
        "relaunch_command": "",
        "relaunch_display_name": "",
        "linux_wm_class": "",
        "linux_desktop_name": "",
    }
    if plat == "win32":
        fields["app_user_model_id"] = identity.windows_aumid
        fields["relaunch_command"] = _resolve_windows_relaunch_command(
            identity, platform_name=plat
        )
        fields["relaunch_display_name"] = identity.windows_launcher_entry_name
    elif plat == "linux":
        fields["linux_wm_class"] = identity.linux_wm_class
        fields["linux_desktop_name"] = identity.linux_desktop_entry_file_name
    return fields


class ElectronDesktopHost:
    """Supervises one running Electron shell and proxies window + browser controls."""

    def __init__(self, config: ElectronLaunchConfig) -> None:
        self.config = config
        self._control_token = secrets.token_urlsafe(24)
        self._proc: subprocess.Popen[str] | None = None
        self._tree: ProcessTree | None = None
        self._control_url = ""
        self._cdp_url = ""
        self._lock = threading.RLock()
        self._rpc_lock = threading.Lock()
        self._rpc_conn: http.client.HTTPConnection | None = None
        self._rpc_target: tuple[str, int] | None = None
        self._ready = threading.Event()
        self._ready_error = ""
        self.on_chat_visibility: Callable[[bool], None] | None = None
        self._closed = False
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None and not self._closed

    @property
    def control_url(self) -> str:
        return self._control_url

    @property
    def cdp_url(self) -> str:
        return self._cdp_url

    def _build_env(self, cdp_port: int) -> dict[str, str]:
        env = dict(os.environ)
        # Never inherit ELECTRON_RUN_AS_NODE; the shell must launch as Electron.
        env.pop("ELECTRON_RUN_AS_NODE", None)
        env.update(
            {
                "DODAIOS_APP_URL": self.config.app_url,
                "DODAIOS_WINDOW_TITLE": self.config.window_title,
                "DODAIOS_THEME_BG": self.config.theme_background,
                "DODAIOS_SESSION_TOKEN": self.config.session_token,
                "DODAIOS_BROKER_TOKEN": self.config.broker_token,
                "DODAIOS_SHELL_CONTROL_TOKEN": self._control_token,
                "DODAIOS_FRAMELESS": "1" if self.config.frameless else "0",
                "DODAIOS_ALLOW_CDP": "1" if self.config.allow_cdp else "0",
                "DODAIOS_ELECTRON_CDP_PORT": str(cdp_port if self.config.allow_cdp else 0),
            }
        )
        if os.name == "posix":
            env["DODAIOS_SHELL_WATCH_STDIN"] = "1"
        if self.config.user_data_dir is not None:
            env["DODAIOS_ELECTRON_USER_DATA"] = str(self.config.user_data_dir)
        if self.config.icon_path is not None and self.config.icon_path.is_file():
            env["DODAIOS_ICON_PATH"] = str(self.config.icon_path)
        if self.config.allowed_drag_dirs:
            env["DODAIOS_ALLOWED_DRAG_DIRS"] = os.pathsep.join(
                str(p) for p in self.config.allowed_drag_dirs
            )
        if self.config.app_name:
            env["DODAIOS_APP_NAME"] = self.config.app_name
        if self.config.app_user_model_id:
            env["DODAIOS_APP_USER_MODEL_ID"] = self.config.app_user_model_id
        if self.config.relaunch_command:
            env["DODAIOS_RELAUNCH_COMMAND"] = self.config.relaunch_command
        if self.config.relaunch_display_name:
            env["DODAIOS_RELAUNCH_DISPLAY_NAME"] = self.config.relaunch_display_name
        if self.config.linux_wm_class:
            env["DODAIOS_LINUX_WM_CLASS"] = self.config.linux_wm_class
        if self.config.linux_desktop_name:
            env["DODAIOS_LINUX_DESKTOP_NAME"] = self.config.linux_desktop_name
        return env

    def start(self, *, timeout_s: float = _READY_TIMEOUT_S) -> None:
        """Spawn the Electron shell and wait for its authenticated control endpoint."""
        exe = find_electron_executable(self.config.data_dir)
        if exe is None:
            raise RuntimeError(
                "Electron desktop runtime is not installed. "
                "Install it from the Browser panel or run `npm install` in "
                "dodaios/ui/electron_shell."
            )
        shell_dir = shell_source_dir()
        if not (shell_dir / "main.js").is_file():
            raise RuntimeError(f"Electron shell entrypoint missing at {shell_dir / 'main.js'}")

        cdp_port = _pick_free_loopback_port() if self.config.allow_cdp else 0
        env = self._build_env(cdp_port)
        tree = make_process_tree("electron-shell")
        cmd = [str(exe), str(shell_dir)]
        no_sandbox = (
            env.get("DODAIOS_ELECTRON_NO_SANDBOX") or env.get("JARVIS_ELECTRON_NO_SANDBOX") or ""
        ).strip() == "1"
        if sys.platform == "linux" and self.config.linux_wm_class:
            cmd.insert(1, f"--class={self.config.linux_wm_class}")
        if sys.platform == "linux" and no_sandbox:
            env["DODAIOS_ELECTRON_NO_SANDBOX"] = "1"
            cmd.insert(1, "--no-sandbox")

        popen_extra: dict[str, Any] = {"start_new_session": True} if os.name != "nt" else {}
        proc = subprocess.Popen(  # noqa: S603
            cmd,
            cwd=str(shell_dir),
            # A detached POSIX shell gets EOF even if the launcher exits without cleanup.
            stdin=subprocess.PIPE if os.name == "posix" else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            **popen_extra,
        )
        tree.assign(proc.pid)
        # The window belongs to this child, not to the backend process.
        register_window_process(proc.pid)
        self._proc = proc
        self._tree = tree
        self._stdout_thread = threading.Thread(
            target=self._read_stdout, name="dodaios-electron-stdout", daemon=True
        )
        self._stderr_thread = threading.Thread(
            target=self._read_stderr, name="dodaios-electron-stderr", daemon=True
        )
        self._stdout_thread.start()
        self._stderr_thread.start()

        deadline = time.monotonic() + timeout_s
        while not self._ready.is_set():
            if proc.poll() is not None:
                err = self._ready_error or f"Electron shell exited early (code {proc.returncode})"
                self.shutdown()
                raise RuntimeError(err)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.shutdown()
                raise RuntimeError("Timed out waiting for the Electron desktop shell to start")
            self._ready.wait(timeout=min(0.1, remaining))

        if self._ready_error or not self._control_url:
            err = self._ready_error or "Electron shell reported no control URL"
            self.shutdown()
            raise RuntimeError(err)

    def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except ValueError:
                log.debug("electron stdout: %s", line)
                continue
            if not isinstance(payload, dict):
                continue
            kind = payload.get("kind")
            if kind == "ready":
                self._control_url = str(payload.get("control_url") or "")
                self._cdp_url = str(payload.get("cdp_url") or "")
                self._ready.set()
            elif kind == "chat_visibility" and self.on_chat_visibility:
                try:
                    self.on_chat_visibility(payload.get("visible") is True)
                except (OSError, RuntimeError):
                    log.exception("Could not switch between the bar and its chat")
            elif kind == "error":
                self._ready_error = str(payload.get("error") or "Electron shell error")
                log.warning("Electron shell reported error: %s", self._ready_error)

    def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for raw_line in proc.stderr:
            line = raw_line.strip()
            if line:
                log.debug("electron stderr: %s", line)

    def wait(self) -> int:
        """Block until the Electron desktop shell exits (matches ``webview.start()``)."""
        proc = self._proc
        if proc is None:
            return 0
        return int(proc.wait())

    def _close_rpc_conn_locked(self) -> None:
        conn, self._rpc_conn = self._rpc_conn, None
        self._rpc_target = None
        if conn is not None:
            try:
                conn.close()
            except OSError as exc:
                log.debug("Electron shell keep-alive socket close skipped: %s", exc)

    def _rpc_once(
        self,
        host: str,
        port: int,
        method: str,
        path: str,
        payload: bytes | None,
        headers: dict[str, str],
        timeout_s: float,
    ) -> dict[str, Any]:
        conn = self._rpc_conn
        if conn is None or self._rpc_target != (host, port):
            self._close_rpc_conn_locked()
            conn = http.client.HTTPConnection(host, port, timeout=timeout_s)
            self._rpc_conn = conn
            self._rpc_target = (host, port)
        else:
            conn.timeout = timeout_s
            if conn.sock is not None:
                conn.sock.settimeout(timeout_s)
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        if resp.status >= 400:
            raise http.client.HTTPException(f"HTTP {resp.status}")
        parsed = json.loads(raw) if raw else {}
        return parsed if isinstance(parsed, dict) else {"ok": True}

    def _rpc(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        timeout_s: float = _RPC_TIMEOUT_S,
        _allow_closed: bool = False,
    ) -> dict[str, Any]:
        proc_alive = (
            self._proc is not None and self._proc.poll() is None
            if _allow_closed
            else self.is_running
        )
        if not self._control_url or not proc_alive:
            return {"ok": False, "reason": "shell_not_running"}
        if not self._control_url.startswith("http://127.0.0.1:"):
            return {"ok": False, "reason": "invalid_control_url"}
        parsed_url = urlparse(self._control_url)
        host = parsed_url.hostname or ""
        port = parsed_url.port or 0
        if host != "127.0.0.1" or port <= 0:
            return {"ok": False, "reason": "invalid_control_url"}
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {
            "X-Dodaios-Shell-Token": self._control_token,
            "Content-Type": "application/json",
            "Connection": "keep-alive",
        }
        if payload is not None:
            headers["Content-Length"] = str(len(payload))
        with self._rpc_lock:
            for attempt in range(2):
                try:
                    return self._rpc_once(host, port, method, path, payload, headers, timeout_s)
                except (
                    http.client.HTTPException,
                    ConnectionError,
                    TimeoutError,
                    OSError,
                    ValueError,
                ) as exc:
                    self._close_rpc_conn_locked()
                    retryable = attempt == 0 and isinstance(
                        exc,
                        (
                            http.client.RemoteDisconnected,
                            http.client.BadStatusLine,
                            http.client.CannotSendRequest,
                            ConnectionResetError,
                            BrokenPipeError,
                        ),
                    )
                    if retryable:
                        continue
                    log.warning("Electron shell RPC %s %s failed: %s", method, path, exc)
                    return {"ok": False, "reason": type(exc).__name__}
        return {"ok": False, "reason": "rpc_failed"}

    def set_accessibility(self, enabled: bool) -> dict[str, Any]:
        return self._rpc("POST", "/shell/accessibility", {"enabled": bool(enabled)})

    # ---- DesktopApp shell contract -----------------------------------------

    def _repeatable_window_request(
        self, method: str, path: str, body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Retry only window reads and idempotent show requests after a lost socket.

        Windows can abort an idle keep-alive connection on the first click
        (WSAECONNABORTED, 10053). The transport discards the failed connection
        before returning, so a second call uses a fresh one. Never replay a
        toggle, close, or navigation to new content.
        """
        result = self._rpc(method, path, body)
        if not result.get("ok") and result.get("reason") in {
            "ConnectionAbortedError", "ConnectionResetError", "RemoteDisconnected",
            "BrokenPipeError", "TimeoutError", "URLError",
        }:
            return self._rpc(method, path, body)
        return result

    def focus_window(self) -> dict[str, Any]:
        return self._repeatable_window_request("POST", "/window/focus", {})

    def window_chrome_snapshot(self) -> dict[str, Any]:
        res = self._repeatable_window_request("GET", "/window/chrome")
        if not res.get("ok"):
            return {"ok": False, "frameless": False, "controls": "none", "shell": "electron"}
        return res

    def window_command(self, action: str, view: str | None = None) -> dict[str, Any]:
        return self._rpc("POST", "/window/command", {"action": action, "view": view})

    def set_window_zoom(self, factor: float, view: str | None = None) -> dict[str, Any]:
        return self._rpc("POST", "/window/zoom", {"factor": float(factor), "view": view})

    def set_fullscreen(self, enabled: bool) -> dict[str, Any]:
        return self._rpc("POST", "/window/fullscreen", {"enabled": bool(enabled)})

    def open_detached_window(
        self, view: str, *, title: str = "", url_path: str = "",
        anchor: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        body = {"view": view, "title": title, "url_path": url_path, "anchor": anchor}
        if view == "quick-chat":
            # The shell focuses an existing bar chat without reloading its draft.
            return self._repeatable_window_request("POST", "/window/detach", body)
        return self._rpc("POST", "/window/detach", body)

    def detached_views_snapshot(self) -> list[str]:
        res = self._repeatable_window_request("GET", "/window/detached")
        views = res.get("views")
        return [str(v) for v in views] if isinstance(views, list) else []

    def close_detached_window(self, view: str) -> dict[str, Any]:
        return self._rpc("POST", "/window/reattach", {"view": view})

    def reload_windows(self) -> dict[str, Any]:
        return self._rpc("POST", "/window/reload", {})

    # ---- Native WebContentsView browser surfaces ---------------------------

    def ensure_browser_surface(
        self,
        surface_id: str,
        *,
        partition: str = "",
        url: str = "",
    ) -> dict[str, Any]:
        return self._rpc(
            "POST",
            "/browser/ensure-surface",
            {"surface_id": surface_id, "partition": partition, "url": url},
        )

    def list_browser_surfaces(self) -> list[dict[str, Any]]:
        res = self._rpc("GET", "/browser/surfaces")
        surfaces = res.get("surfaces")
        return surfaces if isinstance(surfaces, list) else []

    def browser_cdp_target(self, surface_id: str) -> dict[str, Any]:
        return self._rpc("POST", "/browser/cdp-target", {"surface_id": surface_id})

    def shutdown(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self._control_url and self._proc is not None and self._proc.poll() is None:
            self._rpc("POST", "/shell/shutdown", {}, timeout_s=1.5, _allow_closed=True)
        with self._rpc_lock:
            self._close_rpc_conn_locked()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=_SHUTDOWN_WAIT_S)
            except subprocess.TimeoutExpired:
                log.info("Electron shell did not exit gracefully; terminating process tree")
                if self._tree is not None:
                    self._tree.close()
                else:
                    proc.terminate()
        if self._tree is not None:
            try:
                self._tree.close()
            except OSError as exc:
                log.debug("ProcessTree close failed after Electron exit: %s", exc)
            self._tree = None
        if proc is not None:
            if proc.stdin is not None:
                proc.stdin.close()
            unregister_window_process(proc.pid)


def active_electron_host(desktop_app: Any) -> ElectronDesktopHost | None:
    """Return the running Electron host attached to ``desktop_app``, or ``None``.

    Also recognizes a running ``_prestarted_electron_host`` during parallel
    boot before ``try_run_electron_shell`` hands ownership to ``_electron_host``,
    so early ``/api/window/chrome`` and ``/api/window/command`` requests never
    fall through to the inactive pywebview branch.
    """
    for attr in ("_electron_host", "_prestarted_electron_host"):
        host = getattr(desktop_app, attr, None)
        if isinstance(host, ElectronDesktopHost) and host.is_running:
            return host
        if host is not None and getattr(host, "is_running", False):
            return host
    return None


def electron_cdp_url(desktop_app: Any) -> str:
    """Return the active Electron shell's loopback CDP URL, or an empty string."""
    host = active_electron_host(desktop_app)
    return str(host.cdp_url) if host is not None else ""


def ensure_electron_browser_surface(
    desktop_app: Any,
    surface_id: str,
    *,
    partition: str = "",
    url: str = "",
) -> dict[str, Any]:
    """Ensure a native Chromium WebContentsView surface in the active Electron shell."""
    host = active_electron_host(desktop_app)
    if host is None:
        return {"ok": False, "reason": "electron_not_running"}
    return host.ensure_browser_surface(surface_id, partition=partition, url=url)


def make_electron_surface_cdp_resolver(desktop_app: Any) -> Any:
    """Build an async callback compatible with ``LiveSessions.surface_cdp_resolver``.

    Resolves ``(cdp_url, cdp_target_id)`` for a named Electron ``WebContentsView``
    surface on demand while keeping ``dodaios.society`` free of ``dodaios.ui`` imports.
    """
    import asyncio  # noqa: PLC0415

    async def _resolve(surface_id: str) -> tuple[str, str] | None:
        host = active_electron_host(desktop_app)
        if host is None or not host.cdp_url:
            return None
        info = await asyncio.to_thread(host.browser_cdp_target, surface_id)
        if not info.get("ok"):
            return None
        cdp_url = str(info.get("cdpUrl") or host.cdp_url)
        target_id = str(info.get("cdpTargetId") or "")
        if not cdp_url or not target_id:
            return None
        return (cdp_url, target_id)

    return _resolve


def dispatch_window_fullscreen(desktop_app: Any, enabled: bool) -> dict[str, Any]:
    """Route fullscreen toggles to Electron when active, else pywebview."""
    host = active_electron_host(desktop_app)
    if host is not None:
        return host.set_fullscreen(enabled)
    from dodaios.ui.window_fullscreen import set_window_fullscreen  # noqa: PLC0415

    return set_window_fullscreen(getattr(desktop_app, "_window", None), enabled)


def dispatch_window_chrome(desktop_app: Any) -> dict[str, Any]:
    """Return title-bar chrome metadata from Electron when active, else pywebview."""
    host = active_electron_host(desktop_app)
    if host is not None:
        return host.window_chrome_snapshot()
    from dodaios.ui.window_command import window_chrome  # noqa: PLC0415

    info = window_chrome()
    window = getattr(desktop_app, "_window", None)
    frameless = bool(getattr(window, "frameless", False)) if window is not None else False
    info["frameless"] = frameless
    if not frameless:
        info["controls"] = "none"
    return info


def dispatch_window_command(
    desktop_app: Any, action: str, view: str | None
) -> dict[str, Any]:
    """Route minimize/maximize/close to Electron when active, else pywebview."""
    host = active_electron_host(desktop_app)
    if host is not None:
        return host.window_command(action, view)
    from dodaios.ui.desktop_app import section_window  # noqa: PLC0415
    from dodaios.ui.window_command import run_window_command  # noqa: PLC0415

    detached = getattr(desktop_app, "_detached_windows", {})
    window = detached.get(section_window(view)) if view else getattr(desktop_app, "_window", None)
    maximized: bool | None = None
    if sys.platform == "win32" and window is not None:
        try:
            from dodaios.ui.window_frame import native_hwnd, window_is_maximized  # noqa: PLC0415

            hwnd = native_hwnd(window)
            if hwnd:
                maximized = window_is_maximized(hwnd)
        except Exception:  # noqa: BLE001 # broad-except: Win32 maximized probe is best-effort
            log.exception("Could not read whether the window is maximized")
    return run_window_command(window, action, maximized=maximized)


def dispatch_window_zoom(
    desktop_app: Any, factor: float, view: str | None
) -> dict[str, Any]:
    """Route zoom changes to Electron when active, else pywebview."""
    host = active_electron_host(desktop_app)
    if host is not None:
        return host.set_window_zoom(factor, view)
    from dodaios.ui.desktop_app import section_window  # noqa: PLC0415
    from dodaios.ui.window_zoom import set_window_zoom  # noqa: PLC0415

    detached = getattr(desktop_app, "_detached_windows", {})
    window = detached.get(section_window(view)) if view else getattr(desktop_app, "_window", None)
    return set_window_zoom(window, factor)


def dispatch_close_detached_window(desktop_app: Any, view: str) -> dict[str, Any]:
    """Close a detached tool window via Electron when active, else pywebview."""
    from dodaios.ui.desktop_app import section_window  # noqa: PLC0415

    view = section_window(view)
    host = active_electron_host(desktop_app)
    if host is not None:
        return host.close_detached_window(view)
    detached = getattr(desktop_app, "_detached_windows", {})
    window = detached.get(view)
    if window is None:
        return {"ok": False, "reason": "not_detached"}
    if view == "appshot-editor":
        try:
            window.hide()
            return {"ok": True, "view": view, "hidden": True}
        except Exception as exc:  # noqa: BLE001 # broad-except: a window that will not hide falls through to destroy
            log.debug("Appshot editor window would not hide; closing it: %s", exc)
    try:
        window.destroy()
    except Exception as exc:  # noqa: BLE001 # broad-except: reported via return payload
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "view": view}


def dispatch_destroy_all_windows(desktop_app: Any) -> None:
    """Destroy all active windows (Electron host, detached windows, main, background keeper)."""
    shutdown_electron_host(desktop_app)
    detached = getattr(desktop_app, "_detached_windows", {})
    for view in list(detached):
        window = detached.pop(view, None)
        if window is None:
            continue
        try:
            window.destroy()
        except Exception as exc:  # noqa: BLE001 # broad-except: teardown best-effort
            log.debug("Detached window %s destroy failed during teardown: %s", view, exc)
    window = getattr(desktop_app, "_window", None)
    if window is not None:
        try:
            window.destroy()
        except Exception as exc:  # noqa: BLE001 # broad-except: teardown best-effort
            log.debug("Main window destroy failed during teardown: %s", exc)
    desktop_app._destroy_background_keeper()


def safe_shutdown_electron_host(host: Any) -> None:
    """Best-effort shutdown for an Electron desktop host."""
    if host is None:
        return
    try:
        host.shutdown()
    except Exception as exc:  # noqa: BLE001 # broad-except: teardown best-effort
        log.debug("Electron host shutdown failed during cleanup: %s", exc)


def shutdown_electron_host(desktop_app: Any) -> None:
    """Shut down any active or prestarted Electron host attached to ``desktop_app``."""
    for attr in ("_electron_host", "_prestarted_electron_host"):
        host = getattr(desktop_app, attr, None)
        if host is not None:
            setattr(desktop_app, attr, None)
            host.shutdown()


def _resolve_fast_data_dir(data_dir: Path | None = None) -> Path:
    """Resolve the runtime data directory without importing ``dodaios.core.config``."""
    if data_dir is not None:
        return Path(data_dir)
    from dodaios.core.instance import resolve_data_dir  # noqa: PLC0415

    return resolve_data_dir(Path(__file__).resolve().parents[2])


def _resolve_fast_config_path(config_path: str | Path | None = None) -> Path:
    if config_path is not None:
        return Path(config_path)
    override = os.environ.get("JARVIS_CONFIG")
    if override and override.strip():
        return Path(override.strip())
    from dodaios.core.identity_boot import resolve_config_file  # noqa: PLC0415

    return resolve_config_file(Path(__file__).resolve().parents[2])


def resolve_fast_theme_background(config_path: str | Path | None = None) -> str:
    """Read ``[ui].theme`` via ``tomllib`` and return its native window background hex."""
    from dodaios.ui.theme import window_background  # noqa: PLC0415

    configured: str | None = None
    try:
        import tomllib  # noqa: PLC0415

        path = _resolve_fast_config_path(config_path)
        if path.is_file():
            raw = path.read_bytes().removeprefix(b"\xef\xbb\xbf").decode("utf-8")
            value = tomllib.loads(raw).get("ui", {}).get("theme")
            if isinstance(value, str) and value.strip():
                configured = value
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        log.debug("Fast theme background lookup fell back to default: %s", exc)
    return window_background(configured)


def _parallel_electron_boot_enabled() -> bool:
    raw = (
        os.environ.get("DODAIOS_PARALLEL_ELECTRON_BOOT")
        or os.environ.get("JARVIS_PARALLEL_ELECTRON_BOOT")
        or "1"
    ).strip().lower()
    return raw not in ("0", "off", "false")


def _build_launch_config(
    *,
    app_url: str,
    session_token: str,
    broker_token: str,
    data_dir: Path,
    theme_background: str,
    window_title: str | None = None,
) -> ElectronLaunchConfig:
    """Build an :class:`ElectronLaunchConfig` without importing heavy config modules."""
    from dodaios.ui.web.surface_security import browser_login_required  # noqa: PLC0415

    drag_dirs: list[Path] = []
    try:
        from dodaios.appshot.dragfile import drag_folder  # noqa: PLC0415
        from dodaios.platform.user_dirs import downloads_dir  # noqa: PLC0415

        drag_dirs = [downloads_dir(), drag_folder()]
    except (ImportError, OSError) as exc:
        log.debug("Native drag folders unavailable for Electron shell: %s", exc)

    icon_path = _resolve_shell_icon_path()
    identity_fields = _resolve_desktop_identity_fields()

    user_data_dir: Path | None = (Path(data_dir) / "desktop" / "electron-profile").resolve()
    try:
        user_data_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log.warning("Could not prepare Electron profile dir %s: %s", user_data_dir, exc)
        user_data_dir = None

    resolved_title = window_title or identity_fields.get("app_name") or "Dodaios"
    cdp_opt_in = (
        os.environ.get("DODAIOS_ALLOW_CDP")
        or os.environ.get("JARVIS_ALLOW_CDP")
        or os.environ.get("DODAIOS_CDP")
        or os.environ.get("JARVIS_CDP")
        or "0"
    ).strip() == "1"
    return ElectronLaunchConfig(
        app_url=app_url,
        window_title=resolved_title,
        theme_background=theme_background,
        session_token=session_token,
        broker_token=broker_token,
        user_data_dir=user_data_dir,
        icon_path=icon_path,
        frameless=True,
        allow_cdp=cdp_opt_in and not browser_login_required(),
        allowed_drag_dirs=tuple(drag_dirs),
        data_dir=Path(data_dir),
        app_name=identity_fields.get("app_name", resolved_title),
        app_user_model_id=identity_fields.get("app_user_model_id", ""),
        relaunch_command=identity_fields.get("relaunch_command", ""),
        relaunch_display_name=identity_fields.get("relaunch_display_name", ""),
        linux_wm_class=identity_fields.get("linux_wm_class", ""),
        linux_desktop_name=identity_fields.get("linux_desktop_name", ""),
    )


def prestart_electron_shell(
    *,
    app_url: str,
    session_token: str,
    broker_token: str,
    data_dir: Path | None = None,
    theme_background: str | None = None,
    window_title: str | None = None,
) -> ElectronDesktopHost | None:
    """Spawn Electron in parallel with Python backend init once FastBootstrap is bound.

    Returns a running :class:`ElectronDesktopHost` on success, or ``None`` when
    parallel boot is disabled, another shell is selected, or Electron fails to start.
    """
    if not _parallel_electron_boot_enabled():
        return None
    from dodaios.ui.electron_runtime import resolve_desktop_shell  # noqa: PLC0415

    resolved_data_dir = _resolve_fast_data_dir(data_dir)
    if resolve_desktop_shell(resolved_data_dir) != "electron":
        return None

    bg = theme_background if theme_background is not None else resolve_fast_theme_background()
    config = _build_launch_config(
        app_url=app_url,
        session_token=session_token,
        broker_token=broker_token,
        data_dir=resolved_data_dir,
        theme_background=bg,
        window_title=window_title,
    )
    host = ElectronDesktopHost(config)
    try:
        host.start()
    except RuntimeError as exc:
        log.warning("Parallel Electron prestart failed (%s); will retry on window launch", exc)
        return None
    return host


def prestart_electron_after_bootstrap(
    bootstrap_bound: threading.Event,
    app_ready: threading.Event,
    app_url: str,
    session_token: str,
    broker_token: str,
    *,
    timeout_s: float = 60.0,
) -> ElectronDesktopHost | None:
    """Wait for ``bootstrap_bound`` or ``app_ready`` and prestart Electron if bound first."""
    deadline = time.monotonic() + timeout_s
    while not app_ready.is_set():
        if bootstrap_bound.is_set():
            return prestart_electron_shell(
                app_url=app_url,
                session_token=session_token,
                broker_token=broker_token,
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        bootstrap_bound.wait(timeout=min(0.01, remaining))
    return None


def _prestarted_matches_app(prestarted: Any, desktop_app: Any) -> bool:
    """Return True when a prestarted host's URL and tokens agree with ``desktop_app``."""
    cfg = getattr(prestarted, "config", None)
    if cfg is None:
        return True
    url_fn = getattr(desktop_app, "_url", None)
    if callable(url_fn) and cfg.app_url != url_fn():
        return False
    sess = getattr(desktop_app, "session_token", None)
    if sess is not None and cfg.session_token != sess:
        return False
    broker = getattr(desktop_app, "realtime_transport_broker_token", None)
    if broker is not None and cfg.broker_token != broker:
        return False
    return True


def try_run_electron_shell(desktop_app: Any) -> int | None:
    """Launch the Electron desktop shell when selected/available; return None to fall back.

    Returns an integer exit code when Electron took ownership of the window
    lifecycle, or ``None`` when ``pywebview`` should be used instead.
    """
    from dodaios.core.config import DATA_DIR  # noqa: PLC0415
    from dodaios.ui.electron_runtime import (  # noqa: PLC0415
        SHELL_ENV_VAR,
        maybe_auto_provision_electron,
        resolve_desktop_shell,
    )

    prestarted = getattr(desktop_app, "_prestarted_electron_host", None)
    if prestarted is not None:
        desktop_app._prestarted_electron_host = None

    if resolve_desktop_shell(DATA_DIR) != "electron":
        safe_shutdown_electron_host(prestarted)
        maybe_auto_provision_electron(DATA_DIR)
        return None

    if not desktop_app._wait_for_backend():
        safe_shutdown_electron_host(prestarted)
        detail = desktop_app._format_backend_boot_failure()
        sys.stderr.write(detail + "\n")
        return desktop_app.shutdown() or 2

    host: Any = None
    if prestarted is not None:
        if prestarted.is_running and _prestarted_matches_app(prestarted, desktop_app):
            host = prestarted
        else:
            safe_shutdown_electron_host(prestarted)

    if host is None:
        from dodaios.ui.desktop_app import WINDOW_TITLE  # noqa: PLC0415

        config = _build_launch_config(
            app_url=desktop_app._url(),
            session_token=desktop_app.session_token,
            broker_token=desktop_app.realtime_transport_broker_token,
            data_dir=Path(DATA_DIR),
            theme_background=desktop_app._window_background(),
            window_title=WINDOW_TITLE,
        )
        candidate = ElectronDesktopHost(config)
        forced = (
            os.environ.get(SHELL_ENV_VAR) or os.environ.get("JARVIS_DESKTOP_SHELL") or ""
        ).strip().lower() == "electron"
        try:
            candidate.start()
        except RuntimeError as exc:
            if forced:
                raise
            log.warning("Electron desktop shell unavailable (%s); falling back to pywebview", exc)
            return None
        host = candidate

    desktop_app._electron_host = host
    desktop_app._window_visible = True
    desktop_app._webview_persistent_profile = (
        getattr(getattr(host, "config", None), "user_data_dir", None) is not None
    )
    desktop_app._start_tray_and_bridge()
    desktop_app._start_desktop_integration_repair()
    exit_code = 0
    try:
        from dodaios.ui.macos_app_lifecycle import wait_for_electron_host_macos  # noqa: PLC0415

        exit_code = wait_for_electron_host_macos(host, desktop_app)
    finally:
        desktop_app._window_visible = False
        desktop_app._electron_host = None
        host.shutdown()

    if exit_code == 0 and not getattr(desktop_app, "_user_requested_quit", False):
        desktop_app._user_requested_quit = True
    if desktop_app._user_requested_quit:
        desktop_app._arm_force_exit(after_s=20.0)
        desktop_app._hand_off_to_background_service()
    code = desktop_app.shutdown()
    if desktop_app._user_requested_quit:
        desktop_app._exit_after_backend_shutdown(code)
    return int(code)

