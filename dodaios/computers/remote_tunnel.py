"""Zero-config remote access tunnel via Cloudflare Tunnel or Tailscale Funnel.

Inspired by pingdotgg/t3code's T3 Connect remote access UX, MIT License,
Copyright (c) 2026 T3 Tools Inc. Full text: third_party/t3code/LICENSE.

Provides a vendor-neutral local tunnel manager for Windows, macOS, and Linux:
- ``cloudflared``: spawns ``cloudflared tunnel --url http://127.0.0.1:<port>``
  and parses the live ``https://*.trycloudflare.com`` URL from process output.
- ``tailscale_funnel``: runs ``tailscale funnel --bg <port>`` and reads this
  machine's MagicDNS HTTPS URL from ``tailscale status --json``.
"""

from __future__ import annotations

import atexit
import json
import logging
import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from typing import Any, Literal

from dodaios.computers.tailscale import binary as tailscale_binary
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

TunnelProvider = Literal["cloudflared", "tailscale_funnel"]
VALID_PROVIDERS: tuple[TunnelProvider, ...] = ("cloudflared", "tailscale_funnel")
DEFAULT_LOCAL_PORT = 8765

_TRYCLOUDFLARE_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com\b")
_TAILSCALE_CMD_TIMEOUT_S = 15.0
_CLOUDFLARED_STARTUP_WAIT_S = 10.0
_STOP_WAIT_S = 3.0


class RemoteTunnelError(RuntimeError):
    """Raised when a remote tunnel operation cannot be completed."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def parse_trycloudflare_url(text: str) -> str | None:
    """Extract the first ``https://*.trycloudflare.com`` URL from ``text``."""
    match = _TRYCLOUDFLARE_RE.search(text)
    return match.group(0) if match else None


def parse_tailscale_self_url(raw: str) -> str | None:
    """Extract this machine's MagicDNS ``https://`` URL from ``tailscale status --json``."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:  # unreadable tailscale status JSON
        return None
    if not isinstance(data, dict):
        return None
    self_node = data.get("Self")
    if not isinstance(self_node, dict):
        return None
    dns_name = str(self_node.get("DNSName") or "").strip().rstrip(".")
    if not dns_name:
        return None
    return f"https://{dns_name}"


def _default_which(name: str) -> str | None:
    if name == "tailscale":
        return tailscale_binary()
    return shutil.which(name)


def _default_popen(cmd: list[str]) -> Any:
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


def _default_run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


class RemoteTunnelManager:
    """Manages one active zero-config remote tunnel (Cloudflare or Tailscale)."""

    def __init__(
        self,
        *,
        which: Callable[[str], str | None] = _default_which,
        popen: Callable[[list[str]], Any] = _default_popen,
        run_cmd: Callable[[list[str], float], Any] = _default_run,
        startup_wait_s: float = _CLOUDFLARED_STARTUP_WAIT_S,
        default_port: int = DEFAULT_LOCAL_PORT,
    ) -> None:
        self._which = which
        self._popen = popen
        self._run_cmd = run_cmd
        self._startup_wait_s = startup_wait_s
        self._lock = threading.Lock()
        # Serialize ownership changes without blocking status or callbacks
        # while a provider starts, stops or supplies its public address.
        self._lifecycle = threading.Lock()
        self._running = False
        self._provider: TunnelProvider | None = None
        self._public_url: str | None = None
        self._local_port = default_port
        self._error: str | None = None
        self._proc: Any = None
        self._reader_thread: threading.Thread | None = None

    def available_providers(self) -> dict[str, bool]:
        """Return whether each supported tunnel CLI is available on this host."""
        return {
            "cloudflared": self._which("cloudflared") is not None,
            "tailscale_funnel": self._which("tailscale") is not None,
        }

    def status(self) -> dict[str, Any]:
        """Return the current tunnel state and provider availability."""
        with self._lock:
            self._refresh_process_locked()
            return {
                "running": self._running,
                "provider": self._provider,
                "public_url": self._public_url,
                "local_port": self._local_port,
                "available_providers": self.available_providers(),
                "error": self._error,
            }

    def start(self, provider: str, port: int = DEFAULT_LOCAL_PORT) -> dict[str, Any]:
        """Start a tunnel using ``provider`` forwarding to ``127.0.0.1:<port>``."""
        if provider not in VALID_PROVIDERS:
            raise RemoteTunnelError(
                f"Unsupported tunnel provider: {provider!r}. Expected one of {VALID_PROVIDERS}.",
                status_code=400,
            )
        if type(port) is not int or port < 1 or port > 65535:
            raise RemoteTunnelError(f"Invalid local port: {port!r}.", status_code=400)

        with self._lifecycle:
            self._stop()
            if provider == "cloudflared":
                return self._start_cloudflared(port)
            return self._start_tailscale_funnel(port)

    def stop(self) -> dict[str, Any]:
        """Retain ownership on failed shutdown so Stop can safely be retried."""
        with self._lifecycle:
            return self._stop()

    def _stop(self) -> dict[str, Any]:
        with self._lock:
            proc, reader, provider = self._proc, self._reader_thread, self._provider
        stopped = True
        if proc is not None:
            self._terminate_process(proc)
            stopped = proc.poll() is not None
        if provider == "tailscale_funnel":
            stopped = self._stop_tailscale_funnel()
        if not stopped:
            message = (
                "Could not confirm tunnel shutdown. The address may still be public. Retry Stop."
            )
            with self._lock:
                self._error = message
            raise RemoteTunnelError(message, status_code=502)
        if reader is not None and reader.is_alive():
            reader.join(timeout=1.0)
        with self._lock:
            self._proc = None
            self._reader_thread = None
            self._running = False
            self._provider = None
            self._public_url = None
            self._error = None
        return self.status()

    def _start_cloudflared(self, port: int) -> dict[str, Any]:
        exe = self._which("cloudflared")
        if exe is None:
            msg = "cloudflared is not installed or not on PATH."
            with self._lock:
                self._error = msg
            raise RemoteTunnelError(msg, status_code=400)

        cmd = [exe, "tunnel", "--url", f"http://127.0.0.1:{port}"]
        try:
            proc = self._popen(cmd)
        except OSError as exc:
            msg = "Failed to start cloudflared. Check the local installation."
            with self._lock:
                self._error = msg
            raise RemoteTunnelError(msg, status_code=500) from exc

        ready_event = threading.Event()
        reader = threading.Thread(
            target=self._read_cloudflared_output,
            args=(proc, ready_event),
            name="remote-tunnel-cloudflared",
            daemon=True,
        )
        with self._lock:
            self._proc = proc
            self._reader_thread = reader
            self._running = True
            self._provider = "cloudflared"
            self._public_url = None
            self._local_port = port
            self._error = None
        reader.start()

        ready_event.wait(timeout=self._startup_wait_s)
        return self.status()

    def _read_cloudflared_output(self, proc: Any, ready_event: threading.Event) -> None:
        stream = getattr(proc, "stdout", None)
        try:
            if stream is not None:
                while raw_line := stream.readline():
                    line = (
                        raw_line.decode("utf-8", errors="replace")
                        if isinstance(raw_line, bytes)
                        else str(raw_line)
                    ).strip()
                    url = parse_trycloudflare_url(line)
                    if url:
                        with self._lock:
                            if self._proc is proc:
                                self._public_url = url
                                self._error = None
                        ready_event.set()
        except OSError as exc:
            log.debug("remote_tunnel: cloudflared reader stopped: %s", exc)
        finally:
            self._handle_cloudflared_exit(proc)
            ready_event.set()

    def _handle_cloudflared_exit(self, proc: Any) -> None:
        with self._lock:
            if self._proc is proc:
                self._refresh_process_locked()

    def _start_tailscale_funnel(self, port: int) -> dict[str, Any]:
        exe = self._which("tailscale")
        if exe is None:
            msg = "tailscale is not installed or not on PATH."
            with self._lock:
                self._error = msg
            raise RemoteTunnelError(msg, status_code=400)

        try:
            res = self._run_cmd([exe, "funnel", "--bg", str(port)], _TAILSCALE_CMD_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as exc:
            msg = "Failed to start Tailscale Funnel. Check the local installation and login."
            with self._lock:
                self._error = msg
            raise RemoteTunnelError(msg, status_code=500) from exc

        if res.returncode != 0:
            detail = f"tailscale funnel exited with code {res.returncode}."
            with self._lock:
                self._error = detail
            raise RemoteTunnelError(detail, status_code=500)

        public_url = self._read_tailscale_url(exe)
        with self._lock:
            self._running = True
            self._provider = "tailscale_funnel"
            self._public_url = public_url
            self._local_port = port
            self._error = (
                None if public_url else "Tailscale Funnel started, but MagicDNS URL is unavailable."
            )
        return self.status()

    def _read_tailscale_url(self, exe: str) -> str | None:
        try:
            res = self._run_cmd([exe, "status", "--json"], _TAILSCALE_CMD_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.info("remote_tunnel: tailscale status --json failed: %s", exc)
            return None
        if res.returncode != 0:
            return None
        return parse_tailscale_self_url(res.stdout or "")

    def _stop_tailscale_funnel(self) -> bool:
        exe = self._which("tailscale")
        if exe is None:
            return False
        try:
            result = self._run_cmd([exe, "funnel", "off"], _TAILSCALE_CMD_TIMEOUT_S)
            return result.returncode == 0
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("remote_tunnel: tailscale funnel off failed: %s", exc)
            return False

    def _refresh_process_locked(self) -> None:
        if self._proc is None:
            return
        exit_code = self._proc.poll()
        if exit_code is not None:
            self._running = False
            self._proc = None
            self._public_url = None
            if not self._error:
                self._error = f"cloudflared exited with code {exit_code}."

    @staticmethod
    def _terminate_process(proc: Any) -> None:
        if proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=_STOP_WAIT_S)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired) as exc:
                log.debug("remote_tunnel: kill after timeout failed: %s", exc)
        except OSError as exc:
            log.debug("remote_tunnel: terminate failed: %s", exc)


_manager_lock = threading.Lock()
_manager: RemoteTunnelManager | None = None


def get_remote_tunnel_manager() -> RemoteTunnelManager:
    """Return the process-wide lazy :class:`RemoteTunnelManager` singleton."""
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = RemoteTunnelManager()
            atexit.register(_shutdown_singleton)
        return _manager


def _shutdown_singleton() -> None:
    if _manager is not None:
        try:
            _manager.stop()
        except (OSError, RemoteTunnelError) as exc:
            log.warning("remote_tunnel: atexit stop failed: %s", exc)
