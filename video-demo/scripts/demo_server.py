"""Isolated local demo server launcher and zero-spend loopback LLM responder.

Starts a throwaway headless Dodaios instance on 127.0.0.1:47990 backed strictly
by /tmp/dodaios-video-demo/ with zero cloud API keys exported and voice hardware
disabled. Optionally runs a local loopback OpenAI-compatible SSE responder on
127.0.0.1:47995 so typed chat demos stream deterministically at $0.00 spend.

CLI usage:
    python video-demo/scripts/demo_server.py start [--with-fake-llm]
    python video-demo/scripts/demo_server.py status
    python video-demo/scripts/demo_server.py stop
"""

from __future__ import annotations

import argparse
import http.server
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

WORKTREE_ROOT = Path(__file__).resolve().parents[2]
if str(WORKTREE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKTREE_ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

log = logging.getLogger("demo_server")

DEMO_ROOT = Path("/tmp/dodaios-video-demo")  # noqa: S108
DEMO_HOME = DEMO_ROOT / "home"
DEMO_STATE = DEMO_ROOT / "state"
DEMO_DATA = DEMO_STATE / "data"
DEMO_CONFIG = DEMO_STATE / "dodaios.toml"
DEMO_REPOS = DEMO_ROOT / "repos"
DEMO_TRANSCRIPTS = DEMO_ROOT / "transcripts"
DEMO_META = DEMO_ROOT / "meta"
DEMO_MANIFEST = DEMO_ROOT / "seed-manifest.json"
DEMO_PID_FILE = DEMO_ROOT / "server.pid"
DEMO_LOG_FILE = DEMO_ROOT / "server.log"

DEFAULT_PORT = 47990
FAKE_LLM_PORT = 47995
DEFAULT_VENV_PYTHON = Path("/tmp/dodaios-demo-venv/bin/python")  # noqa: S108
PLAYWRIGHT_BROWSERS_PATH = "/opt/ms-playwright"

# Strip every real cloud/provider secret before booting the isolated demo server
# so paid external APIs can never be called accidentally.
_STRIPPED_ENV_KEYS = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_CLOUD_PROJECT",
    "VERTEX_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "GROQ_API_KEY",
    "GROK_API_KEY",
    "XAI_API_KEY",
    "OPENROUTER_API_KEY",
    "ELEVENLABS_API_KEY",
    "CARTESIA_API_KEY",
    "DEEPGRAM_API_KEY",
    "MISTRAL_API_KEY",
    "COHERE_API_KEY",
    "TOGETHER_API_KEY",
    "PERPLEXITY_API_KEY",
    "DEEPSEEK_API_KEY",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GITHUB_TOKEN_FILE",
)
_STRIPPED_ENV_PREFIXES = (
    "JARVIS__",
    "DODAIOS__",
)


def demo_python() -> str:
    """Return the isolated demo venv Python path when present, else sys.executable."""
    if DEFAULT_VENV_PYTHON.is_file():
        return str(DEFAULT_VENV_PYTHON)
    return sys.executable


def ensure_demo_entry_points_meta(demo_root: Path = DEMO_ROOT) -> Path:
    """Synthesize dodaios-0.0.0.dist-info metadata from pyproject.toml without pip install -e.

    Putting the generated ``meta`` directory ahead of the worktree on ``PYTHONPATH`` lets
    ``importlib.metadata.entry_points`` discover every built-in provider (including
    ``local-openai``) while keeping the shared checkout and user environment untouched.
    """
    meta_dir = demo_root / "meta"
    dist_info = meta_dir / "dodaios-0.0.0.dist-info"
    dist_info.mkdir(parents=True, exist_ok=True)

    pyproject_path = WORKTREE_ROOT / "pyproject.toml"
    pyproject_data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    project = pyproject_data.get("project", {})
    raw_entry_points = project.get("entry-points", {})

    metadata_text = "Metadata-Version: 2.1\nName: dodaios\nVersion: 0.0.0\n"
    metadata_path = dist_info / "METADATA"
    if not metadata_path.is_file() or metadata_path.read_text(encoding="utf-8") != metadata_text:
        metadata_path.write_text(metadata_text, encoding="utf-8")

    sections: list[str] = []
    if isinstance(raw_entry_points, dict):
        for group, entries in raw_entry_points.items():
            if not isinstance(entries, dict) or not entries:
                continue
            lines = [f"[{group}]"]
            for name, target in entries.items():
                if isinstance(name, str) and isinstance(target, str):
                    lines.append(f"{name} = {target}")
            sections.append("\n".join(lines))
    ep_text = "\n\n".join(sections) + ("\n" if sections else "")
    ep_path = dist_info / "entry_points.txt"
    if not ep_path.is_file() or ep_path.read_text(encoding="utf-8") != ep_text:
        ep_path.write_text(ep_text, encoding="utf-8")

    # Bridge httpx.Timeout -> httpx2.Timeout when the isolated demo venv carries openai>=3
    # (which switched internally to httpx2) so LocalOpenAIBrain streams cleanly against the
    # loopback responder without touching any production dodaios/ package files.
    compat_text = (
        '"""Isolated demo-only httpx/httpx2 Timeout compatibility shim."""\n'
        "from __future__ import annotations\n\n"
        "def _install_httpx2_timeout_compat() -> None:\n"
        "    try:\n"
        "        import httpx\n"
        "        import httpx2\n"
        "        from httpx2._config import UNSET\n"
        "    except ImportError:\n"
        "        return\n"
        "    orig_init = httpx2.Timeout.__init__\n"
        '    if getattr(orig_init, "_demo_httpx_compat", False):\n'
        "        return\n\n"
        "    def _compat_init(\n"
        "        self,\n"
        "        timeout=UNSET,\n"
        "        *,\n"
        "        connect=UNSET,\n"
        "        read=UNSET,\n"
        "        write=UNSET,\n"
        "        pool=UNSET,\n"
        "    ) -> None:\n"
        "        if isinstance(timeout, httpx.Timeout):\n"
        "            self.connect = timeout.connect\n"
        "            self.read = timeout.read\n"
        "            self.write = timeout.write\n"
        "            self.pool = timeout.pool\n"
        "            return\n"
        "        orig_init(\n"
        "            self,\n"
        "            timeout=timeout,\n"
        "            connect=connect,\n"
        "            read=read,\n"
        "            write=write,\n"
        "            pool=pool,\n"
        "        )\n\n"
        "    _compat_init._demo_httpx_compat = True\n"
        "    httpx2.Timeout.__init__ = _compat_init\n\n\n"
        "_install_httpx2_timeout_compat()\n"
    )
    site_path = meta_dir / "sitecustomize.py"
    if not site_path.is_file() or site_path.read_text(encoding="utf-8") != compat_text:
        site_path.write_text(compat_text, encoding="utf-8")

    return meta_dir


def build_demo_env(
    *,
    demo_root: Path = DEMO_ROOT,
    port: int = DEFAULT_PORT,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Construct a clean, zero-API-spend environment isolated under demo_root."""
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in _STRIPPED_ENV_KEYS
        and not any(k.startswith(prefix) for prefix in _STRIPPED_ENV_PREFIXES)
    }
    home_dir = demo_root / "home"
    state_dir = demo_root / "state"
    data_dir = state_dir / "data"
    config_file = state_dir / "dodaios.toml"
    meta_dir = ensure_demo_entry_points_meta(demo_root)

    py_bin_dir = str(Path(demo_python()).parent)
    existing_path = env.get("PATH", "")
    if py_bin_dir not in existing_path.split(os.pathsep):
        env["PATH"] = f"{py_bin_dir}{os.pathsep}{existing_path}" if existing_path else py_bin_dir

    env.update(
        {
            "HOME": str(home_dir),
            "XDG_CONFIG_HOME": str(home_dir / ".config"),
            "XDG_DATA_HOME": str(home_dir / ".local" / "share"),
            "XDG_CACHE_HOME": str(home_dir / ".cache"),
            "JARVIS_DATA_DIR": str(data_dir),
            "DODAIOS_DATA_DIR": str(data_dir),
            "JARVIS_CONFIG": str(config_file),
            "DODAIOS_CONFIG": str(config_file),
            "JARVIS_ISOLATION_ROOT": str(data_dir / "jarvis-agent-outputs"),
            "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring",
            "JARVIS_VOICE": "0",
            "JARVIS_NONINTERACTIVE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "PYTHONPATH": f"{meta_dir}{os.pathsep}{WORKTREE_ROOT}",
            "PLAYWRIGHT_BROWSERS_PATH": PLAYWRIGHT_BROWSERS_PATH,
            "PYTHONUTF8": "1",
            "DEMO_PORT": str(port),
        }
    )
    if extra:
        env.update(extra)
    return env


def _http_get_status(url: str, timeout: float = 2.0) -> tuple[int, str]:
    if not url.startswith(("http://127.0.0.1:", "http://localhost:")):
        raise ValueError(f"Loopback HTTP URL required, got: {url}")
    req = urllib.request.Request(url, method="GET")  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, body
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, ""


def wait_for_server(
    port: int = DEFAULT_PORT,
    *,
    timeout_s: float = 90.0,
    poll_s: float = 0.4,
    proc: subprocess.Popen[str] | None = None,
) -> dict[str, Any]:
    """Block until both /api/health and full mounted FastAPI routes answer 200 OK."""
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + timeout_s
    last_reason = "not started"
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(
                f"Demo server exited early with code {proc.returncode}; check {DEMO_LOG_FILE}"
            )
        health_code, health_body = _http_get_status(f"{base}/api/health")
        if health_code != 200:
            last_reason = f"/api/health returned {health_code}"
            time.sleep(poll_s)
            continue
        # Probe a full-app mounted route so we do not return while fast_bootstrap is still warming.
        trust_code, _ = _http_get_status(f"{base}/api/trust/rules")
        if trust_code != 200:
            last_reason = f"/api/trust/rules returned {trust_code} (still warming)"
            time.sleep(poll_s)
            continue
        onb_code, onb_body = _http_get_status(f"{base}/api/onboarding/state")
        root_code, root_body = _http_get_status(f"{base}/")
        if onb_code == 200 and root_code == 200 and "<html" in root_body.lower():
            try:
                onb = json.loads(onb_body)
            except ValueError:
                onb = {}
            try:
                health = json.loads(health_body)
            except ValueError:
                health = {"raw": health_body[:200]}
            return {
                "url": base,
                "health": health,
                "onboarding_completed": bool(onb.get("completed")),
                "first_conversation_due": bool(onb.get("first_conversation_due")),
            }
        last_reason = f"onboarding={onb_code} root={root_code}"
        time.sleep(poll_s)
    raise TimeoutError(
        f"Demo server on port {port} did not become ready in {timeout_s}s ({last_reason})"
    )


class _DemoOpenAIHandler(http.server.BaseHTTPRequestHandler):
    """Deterministic OpenAI-compatible SSE responder for $0.00 live chat streaming."""

    MODEL_ID = "demo-local-model"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/").endswith("/models"):
            self._send_json(
                200,
                {
                    "object": "list",
                    "data": [
                        {
                            "id": self.MODEL_ID,
                            "object": "model",
                            "max_model_len": 131072,
                        }
                    ],
                },
            )
            return
        self._send_json(200, {"status": "ok", "model": self.MODEL_ID})

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._send_json(400, {"error": {"message": "invalid json"}})
            return
        messages = body.get("messages") or []
        user_text = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                content = msg.get("content")
                if isinstance(content, str):
                    user_text = content
                elif isinstance(content, list):
                    user_text = " ".join(
                        str(p.get("text", "")) for p in content if isinstance(p, dict)
                    )
                break

        reply = self._reply_for(user_text)
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            created = int(time.time())
            words = reply.split(" ")
            for idx, word in enumerate(words):
                piece = word if idx == 0 else f" {word}"
                chunk = {
                    "id": "chatcmpl-demo",
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": self.MODEL_ID,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": piece},
                            "finish_reason": None,
                        }
                    ],
                }
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.015)
            end_chunk = {
                "id": "chatcmpl-demo",
                "object": "chat.completion.chunk",
                "created": created,
                "model": self.MODEL_ID,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            self.wfile.write(f"data: {json.dumps(end_chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        self._send_json(
            200,
            {
                "id": "chatcmpl-demo",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": self.MODEL_ID,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": reply},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 42, "completion_tokens": 48, "total_tokens": 90},
            },
        )

    @staticmethod
    def _reply_for(prompt: str) -> str:
        low = prompt.lower()
        if "vat" in low or "rounding" in low or "invoice" in low:
            return (
                "Brief prepared for `ledger` (`wt/vat-fix`).\n\n"
                "- **Root cause:** `ledger/invoice.py` rounds VAT per line instead of once on "
                "`self.net`, causing `INV-2041`, `INV-2043`, and `INV-2045` to differ by 0.01 EUR."
                "\n- **Fix:** compute `to_cents(self.net * self.vat_rate)` with `ROUND_HALF_UP` "
                "from `ledger/money.py`.\n"
                "- **Verification:** run `python -m pytest -q` and hand off to the Agentic IDE "
                "worktree thread."
            )
        return (
            "Context loaded from your local SQLite vault and workspace repositories. "
            "Ready to coordinate coding threads, nodes, or verification checks."
        )


class DemoFakeOpenAIServer:
    """Thread-backed loopback OpenAI server bound to 127.0.0.1."""

    def __init__(self, host: str = "127.0.0.1", port: int = FAKE_LLM_PORT) -> None:
        self.host = host
        self.port = port
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> str:
        server = http.server.ThreadingHTTPServer((self.host, self.port), _DemoOpenAIHandler)
        server.daemon_threads = True
        self._httpd = server
        self.port = int(server.server_address[1])
        self._thread = threading.Thread(target=server.serve_forever, daemon=True)
        self._thread.start()
        return f"http://{self.host}:{self.port}"

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def stop_recorded_server(pid_file: Path = DEMO_PID_FILE) -> bool:
    """Terminate a previously started background demo server if running."""
    if not pid_file.is_file():
        return False
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        pid_file.unlink(missing_ok=True)
        return False

    stopped = False
    try:
        os.killpg(pid, signal.SIGTERM)
        stopped = True
    except ProcessLookupError:
        stopped = True
    except PermissionError:
        try:
            os.kill(pid, signal.SIGTERM)
            stopped = True
        except ProcessLookupError:
            stopped = True
    except OSError as exc:
        log.warning("SIGTERM failed for pid %s: %s", pid, exc)

    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.2)
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError as exc:
            log.debug("SIGKILL fallback for pid %s: %s", pid, exc)

    pid_file.unlink(missing_ok=True)
    return stopped


class DemoServer:
    """Context-managed headless Dodaios server for deterministic verification & capture."""

    def __init__(
        self,
        *,
        demo_root: Path = DEMO_ROOT,
        port: int = DEFAULT_PORT,
        with_fake_llm: bool = False,
        fake_llm_port: int = FAKE_LLM_PORT,
    ) -> None:
        self.demo_root = demo_root
        self.port = port
        self.with_fake_llm = with_fake_llm
        self.fake_llm_port = fake_llm_port
        self._proc: subprocess.Popen[str] | None = None
        self._log_fp: Any = None
        self._fake_llm: DemoFakeOpenAIServer | None = None

    def start(self, *, timeout_s: float = 90.0) -> dict[str, Any]:
        stop_recorded_server(self.demo_root / "server.pid")
        if _port_open(self.port):
            raise RuntimeError(
                f"Port {self.port} is already in use; stop the existing process first."
            )

        if self.with_fake_llm:
            self._fake_llm = DemoFakeOpenAIServer(port=self.fake_llm_port)
            self._fake_llm.start()

        env = build_demo_env(demo_root=self.demo_root, port=self.port)
        (self.demo_root / "home").mkdir(parents=True, exist_ok=True)
        log_path = self.demo_root / "server.log"
        self._log_fp = log_path.open("w", encoding="utf-8")

        cmd = [
            demo_python(),
            "-m",
            "dodaios.ui.web.launcher",
            "--headless",
            "--no-lock",
            "--port",
            str(self.port),
        ]
        popen_kwargs: dict[str, Any] = {
            "cwd": str(self.demo_root / "home"),
            "env": env,
            "stdout": self._log_fp,
            "stderr": subprocess.STDOUT,
            "encoding": "utf-8",
            "creationflags": NO_WINDOW_CREATIONFLAGS,
        }
        if os.name != "nt":
            popen_kwargs["start_new_session"] = True

        self._proc = subprocess.Popen(cmd, **popen_kwargs)
        (self.demo_root / "server.pid").write_text(f"{self._proc.pid}\n", encoding="utf-8")
        try:
            info = wait_for_server(self.port, timeout_s=timeout_s, proc=self._proc)
        except Exception:
            self.stop()
            raise
        return info

    def stop(self) -> None:
        if self._proc is not None:
            pid = self._proc.pid
            if self._proc.poll() is None:
                try:
                    if os.name != "nt":
                        os.killpg(pid, signal.SIGTERM)
                    else:
                        self._proc.terminate()
                    self._proc.wait(timeout=8.0)
                except (subprocess.TimeoutExpired, OSError):
                    try:
                        if os.name != "nt":
                            os.killpg(pid, signal.SIGKILL)
                        else:
                            self._proc.kill()
                        self._proc.wait(timeout=3.0)
                    except OSError as exc:
                        log.debug("Force kill failed for pid %s: %s", pid, exc)
            self._proc = None
        (self.demo_root / "server.pid").unlink(missing_ok=True)
        if self._log_fp is not None:
            try:
                self._log_fp.close()
            except OSError as exc:
                log.debug("Closing server log handle failed: %s", exc)
            self._log_fp = None
        if self._fake_llm is not None:
            self._fake_llm.stop()
            self._fake_llm = None

    def __enter__(self) -> DemoServer:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage the isolated local Dodaios demo server.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    start_p = sub.add_parser("start", help="Start the isolated demo server")
    start_p.add_argument("--port", type=int, default=DEFAULT_PORT)
    start_p.add_argument("--timeout", type=float, default=90.0)
    start_p.add_argument("--with-fake-llm", action="store_true")
    start_p.add_argument("--foreground", action="store_true")

    stop_p = sub.add_parser("stop", help="Stop the recorded background demo server")
    stop_p.add_argument("--port", type=int, default=DEFAULT_PORT)

    status_p = sub.add_parser("status", help="Check demo server health")
    status_p.add_argument("--port", type=int, default=DEFAULT_PORT)

    args = parser.parse_args(argv)
    if args.cmd == "stop":
        stopped = stop_recorded_server()
        print(json.dumps({"stopped": stopped}))
        return 0
    if args.cmd == "status":
        code, body = _http_get_status(f"http://127.0.0.1:{args.port}/api/health")
        print(json.dumps({"port": args.port, "status": code, "body": body[:300]}))
        return 0 if code == 200 else 1

    server = DemoServer(port=args.port, with_fake_llm=args.with_fake_llm)
    info = server.start(timeout_s=args.timeout)
    print(json.dumps(info, indent=2), flush=True)
    if args.foreground:
        try:
            while server._proc is not None and server._proc.poll() is None:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
