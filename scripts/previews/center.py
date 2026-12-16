"""Local review UI. No external listeners, CORS or GET requests with side effects."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts.previews import screens
from scripts.previews.pool import Pool
from scripts.previews.repository import Repository
from scripts.previews.runtime import HOST, cache_root

PORT = 48970
URL = f"http://{HOST}:{PORT}"
OPEN_THREAD = "/api/agentic-ide/git/github/review/open-thread"
ASSETS = Path(__file__).parent
LOG = logging.getLogger(__name__)


def project(path: Path) -> str:
    return hashlib.sha256(os.fsencode(path.resolve())).hexdigest()[:20]


def permitted(origin: str, host: str, request: str, mode: str) -> bool:
    if host != f"{HOST}:{PORT}" or request != "review":
        return False
    return (mode == "agent" and not origin) or (mode == "user" and origin == URL)


def agent_call(pool: Pool, payload: dict) -> dict:
    action = payload["action"]
    key = payload.get("key", "")
    if action == "register":
        raw = payload["number"]
        if type(raw) is not int or not 1 <= raw <= 2147483647:
            raise ValueError("number")
        key = pool.register(int(raw), payload["head"], payload["agent"], payload["view"])
        return dict(key=key)
    if action == "start":
        return dict(id=pool.launch([key], False, mode=payload.get("mode")))
    if action == "tested":
        pool.complete(
            key,
            payload["notes"],
            payload.get("photos"),
            browser_proof=payload.get("browser_proof") is True,
        )
    elif action == "verified":
        pool.checked(key)
    elif action == "failed":
        with pool.lock:
            if pool.rows[key]["stage"] in {"checking", "verified"}:
                pool.rows[key]["stage"] = "failed"
    elif action == "stop" and key != "personal":
        return pool.action(action, key, payload["id"])
    elif action != "status":
        raise ValueError("invalid")
    snap = pool.snapshot()
    return dict(row=snap["rows"][key], job=snap["jobs"].get(key))


def open_agent(pool: Pool, key: str) -> dict:
    """Ask the person's own app to show the coding thread that opened this PR."""
    from scripts.dev_preview import _read_meta

    row = pool.rows[key]
    port = _read_meta(pool.repo.path / "data").get("port")
    if not isinstance(port, int) or not 0 < port < 65536:
        raise ValueError("noapp")
    body = json.dumps(dict(repo=pool.repo.slug, number=row["number"], created=pool.created(key)))
    conn = HTTPConnection(HOST, port, timeout=20)
    try:
        conn.request("POST", OPEN_THREAD, body, {"Content-Type": "application/json"})
        answer = conn.getresponse()
        found = json.loads(answer.read()) if answer.status == 200 else None
        if not isinstance(found, dict):
            raise ValueError("noapp")
        if not found.get("thread"):
            raise ValueError("nothread")
        conn.request("POST", "/api/window/focus")
        conn.getresponse().read()
    except (OSError, HTTPException, json.JSONDecodeError) as exc:
        raise ValueError("noapp") from exc
    finally:
        conn.close()
    return {}


def user_call(pool: Pool, payload: dict) -> dict:
    action = payload["action"]
    if action == "sync":
        threading.Thread(target=pool.refresh, args=(15,), daemon=True).start()
        return {}
    if action == "agent":
        return open_agent(pool, payload["key"])
    if action == "test":
        return dict(id=pool.launch(payload["keys"], True, mode=payload.get("mode")))
    if action == "stop" and payload["key"] != "personal":
        raise ValueError("invalid")
    return pool.action(action, payload["key"], payload.get("id", ""), payload.get("body", ""))


class Center(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, repo: Repository):
        self.pool = Pool(repo, cache_root(repo.path))
        super().__init__((HOST, PORT), Handler)
        threading.Thread(target=self.monitor, daemon=True).start()

    def monitor(self) -> None:
        while True:
            self.pool.refresh()
            time.sleep(120)


class Handler(BaseHTTPRequestHandler):
    server: Center

    def frame_parents(self) -> str:
        # Only the local app and currently running slots can embed review controls.
        from scripts.dev_preview import _read_meta

        pool = self.server.pool
        port = _read_meta(pool.repo.path / "data").get("port")
        ports = {port} if isinstance(port, int) and 0 < port < 65536 else set()
        for job in pool.snapshot()["jobs"].values():
            if job["state"] == "running" and job["desktop"]:
                ports.add(urlsplit(job["origin"]).port)
        return " ".join(f"http://{HOST}:{p}" for p in ports if p) or "'none'"

    def log_request(self, code="-", size="-") -> None:
        if code != 200:
            LOG.info("Review HTTP %s returned %s", self.command, code)

    def send_data(self, data: bytes, kind: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors "
            + (self.frame_parents() if kind == "text/html" else "'none'"),
        )
        self.end_headers()
        self.wfile.write(data)

    def json(self, data: dict, status: int = 200) -> None:
        self.send_data(json.dumps(data).encode(), "application/json", status)

    def do_GET(self) -> None:
        if self.headers.get("Host") != f"{HOST}:{PORT}":
            return self.send_error(403)
        if self.path.startswith("/photos/"):
            try:
                key, digest = self.path.removeprefix("/photos/").split("/")
                row = self.server.pool.snapshot()["rows"][key]
                if digest not in {p["digest"] for p in row.get("photos", [])}:
                    return self.send_error(404)
                data = screens.read(self.server.pool.root, key, digest)
            except (KeyError, OSError, ValueError):
                return self.send_error(404)
            return self.send_data(data, "image/png")
        if self.path == "/state":
            return self.json(self.server.pool.snapshot())
        if self.path == "/project":
            return self.json(dict(project=project(self.server.pool.repo.path)))
        files = {
            "/": ("review.html", "text/html"),
            "/review.js": ("review.js", "text/javascript"),
            "/review.css": ("review.css", "text/css"),
            "/locales.json": ("locales/reviews.json", "application/json"),
        }
        if self.path not in files:
            return self.send_error(404)
        name, kind = files[self.path]
        self.send_data((ASSETS / name).read_bytes(), kind)

    def do_POST(self) -> None:
        mode = self.path.removeprefix("/")
        if not permitted(
            self.headers.get("Origin", ""),
            self.headers.get("Host", ""),
            self.headers.get("X-Dodaios", ""),
            mode,
        ):
            return self.send_error(403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length < 16384:
                raise ValueError("invalid")
            payload = json.loads(self.rfile.read(length))
            operation = agent_call if mode == "agent" else user_call
            result = operation(self.server.pool, payload)
        except (ValueError, KeyError, TypeError) as exc:
            self.json(dict(error=str(exc) if isinstance(exc, ValueError) else "invalid"), 409)
        except Exception:
            LOG.exception("Review action failed")
            self.json(dict(error="failed"), 500)
        else:
            self.json(result)


def request(payload: dict | None = None) -> dict:
    conn = HTTPConnection(HOST, PORT, timeout=240 if payload else 2)
    try:
        if payload is None:
            conn.request("GET", "/project")
        else:
            conn.request(
                "POST",
                "/agent",
                json.dumps(payload),
                {"X-Dodaios": "review", "Content-Type": "application/json"},
            )
        response = conn.getresponse()
        result = json.loads(response.read())
        if response.status != 200:
            raise RuntimeError(result["error"])
        return result
    finally:
        conn.close()


def ensure(repo: Path) -> None:
    try:
        info = request()
    except (ConnectionRefusedError, TimeoutError):
        root = cache_root(repo)
        root.mkdir(parents=True, exist_ok=True)
        options = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            if os.name == "nt"
            else 0
        )
        with (root / "center.log").open("a", encoding="utf-8") as log:
            subprocess.Popen(
                [sys.executable, "-m", "scripts.previews.center", str(repo)],
                cwd=ASSETS.parents[1],
                stdin=subprocess.DEVNULL,
                stderr=log,
                stdout=log,
                start_new_session=os.name != "nt",
                creationflags=options | NO_WINDOW_CREATIONFLAGS,
                encoding="utf-8",
            )
        for _ in range(120):
            time.sleep(0.25)
            try:
                info = request()
                break
            except (ConnectionRefusedError, TimeoutError):
                continue
        else:
            raise RuntimeError(f"Center startup failed. See {root / 'center.log'}") from None
    if info.get("project") != project(repo):
        raise RuntimeError("Review port in use by another project")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    Center(Repository(Path(sys.argv[1]))).serve_forever()
