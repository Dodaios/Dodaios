"""Launch the standalone Unreal world and serve its private loopback viewer."""

import argparse
import json
import logging
import os
import secrets
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402
from dodaios.i18n import phrase_locale  # noqa: E402
from Harbor.harbor_activity import MARKS, snapshot  # noqa: E402

LOCAL = "127.0.0.1"
ROOT = "/" + secrets.token_urlsafe(24) + "/"
LOCK = threading.RLock()
FRAME = threading.Condition()
camera = dict(focus=0, yaw=0, pitch=42, distance=1600)
agents = []
icons = {}
ICON_FILES = {key: key + ".rows" for key in MARKS}
ICON_FILES[""] = "generic.rows"
image = b""
last_visit = time.monotonic()
status = "launch"
stage = "launch"


def update():
    positions = {a["id"]: i for i, a in enumerate(agents)}
    docks = [
        dict(
            active=a["state"] == "active",
            sender=positions.get(a["sender"], -1),
            child=bool(a["children"]),
            files=len(a["files"]),
            icon=icons.get(a["mark"], ""),
        )
        for a in agents
    ]
    content = json.dumps(dict(**camera, docks=docks))
    if content == update.previous:
        return
    temp = folder / "next.json"
    temp.write_text(content, encoding="utf-8")
    try:
        temp.replace(folder / "view.json")
    except PermissionError:
        # A Windows reader can briefly hold the file. Retry on the next poll.
        return
    update.previous = content


update.previous = ""


def arrange(previous, incoming):
    """Keep live agents at their desks even if activity ordering changes."""
    pool = {a["id"]: a for a in incoming}
    slots = [None] * min(6, len(incoming))
    current = [a for a in incoming if a["state"] in ("active", "waiting")]
    for index, agent in enumerate(previous[: len(slots)]):
        if pool.get(agent["id"]) in current:
            slots[index] = pool.pop(agent["id"])
    for index, slot in enumerate(slots):
        if slot is None:
            slots[index] = pool.pop(next(iter(pool)))
    return slots


def refresh():
    global agents, status
    while True:
        try:
            rows = snapshot(database)
            with LOCK:
                agents = arrange(agents, rows)
                update()
                status = "live" if rows else "empty"
        except (sqlite3.Error, ValueError, OSError):
            logging.exception("Activity unavailable")
            status = "offline"
        time.sleep(2)


def frames():
    with listener.accept()[0] as connection:
        try:
            receive_frames(connection)
        except ConnectionError:
            # The renderer closes its socket when the final browser tab goes away.
            logging.debug("Renderer disconnected", exc_info=True)


def receive_frames(connection):
    global image
    with connection.makefile("rb") as stream:
        while len(header := stream.read(4)) == 4:
            (size,) = struct.unpack("<I", header)
            if not 0 < size <= 16_000_000:
                return
            data = stream.read(size)
            if len(data) != size:
                return
            with FRAME:
                image = data
                FRAME.notify_all()


class Viewer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # The request URL contains a private, per-launch capability.
        return

    def send(self, mime, body):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'",
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        if self.headers.get("Host") != host or not self.path.startswith(ROOT):
            return None
        return self.path[len(ROOT) :]

    def do_GET(self):
        global last_visit
        route = self.route()
        if route in ("", "harbor_viewer.js"):
            name = route or "index.html"
            mime = "text/javascript" if route else "text/html"
            self.send(mime + "; charset=utf-8", (HERE / name).read_bytes())
        elif route == "state":
            last_visit = time.monotonic()
            locale = phrase_locale(self.headers.get("Accept-Language", "").split(",")[0])
            self.send(
                "application/json",
                json.dumps(
                    dict(
                        agents=agents,
                        status=status,
                        stage=stage,
                        locale=locale,
                        labels=labels[locale],
                        camera=camera,
                    )
                ).encode(),
            )
        elif route and route.startswith("mark/") and route[5:] in MARKS:
            self.send("image/svg+xml", MARKS[route[5:]].read_bytes())
        elif route == "world":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=harbor")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            previous = None
            try:
                while True:
                    with FRAME:
                        FRAME.wait_for(lambda prev=previous: image and prev is not image)
                        previous = image
                    self.wfile.write(
                        b"--harbor\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(previous)).encode()
                        + b"\r\n\r\n"
                        + previous
                        + b"\r\n"
                    )
            except ConnectionError:
                return  # The tab was closed.
        else:
            self.send_error(404)

    def do_POST(self):
        route = self.route()
        if self.headers.get("Origin") != "http://" + host or route not in ("camera", "icon"):
            return self.send_error(403)
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size < 300000:
                return self.send_error(413)
            data = json.loads(self.rfile.read(size))
            with LOCK:
                if route == "camera":
                    for key, low, high in (
                        ("yaw", -3600, 3600),
                        ("pitch", 2, 80),
                        ("distance", 290, 3300),
                        ("focus", -1, 5),
                    ):
                        camera[key] = max(low, min(high, float(data[key])))
                else:
                    key = data["mark"]
                    if not isinstance(key, str) or key not in ICON_FILES:
                        return self.send_error(400)
                    lines = []
                    for x, y, n, color in data["rows"]:
                        if not (
                            0 <= x < 96 and 0 <= y < 96 and 1 <= n <= 96 and 0 <= color <= 0xFFFFFF
                        ):
                            return self.send_error(400)
                        lines.append(f"{int(x)} {int(y)} {int(n)} {int(color)}")
                    filename = ICON_FILES[key]
                    (folder / filename).write_text("\n".join(lines), encoding="ascii")
                    icons[key] = filename
                update()
        except (ValueError, KeyError, TypeError):
            return self.send_error(400)
        self.send("text/plain", b"")


def engine():
    if os.environ.get("UE_ROOT"):
        return Path(os.environ["UE_ROOT"]) / "Engine"
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, r"Software\Epic Games\Unreal Engine\Builds"
            ) as key:
                return Path(winreg.QueryValueEx(key, "5.9")[0]) / "Engine"
        except OSError:
            return Path(os.environ["ProgramFiles"]) / "Epic Games/UE_5.9/Engine"
    return (
        Path("/Users/Shared/Epic Games/UE_5.9/Engine")
        if sys.platform == "darwin"
        else Path.home() / "UE_5.9/Engine"
    )


def launch():
    global stage
    ue = engine()
    platform, binary, build = {
        "win32": ("Win64", "UnrealEditor.exe", "Build.bat"),
        "darwin": ("Mac", "UnrealEditor.app/Contents/MacOS/UnrealEditor", "Mac/Build.sh"),
        "linux": ("Linux", "UnrealEditor", "Linux/Build.sh"),
    }[sys.platform]
    editor = ue / "Binaries" / platform / binary
    project = HERE / "Harbor.uproject"
    options = dict(
        creationflags=NO_WINDOW_CREATIONFLAGS, encoding="utf-8", errors="replace", cwd=HERE
    )
    if not (HERE / "Binaries" / platform / "UnrealEditor.modules").exists() or args.build:
        stage = "build"
        subprocess.run(
            [
                ue / "Build/BatchFiles" / build,
                "HarborEditor",
                platform,
                "Development",
                "-Project=" + str(project),
                "-WaitMutex",
            ],
            check=True,
            **options,
        )
    common = [editor, project, "-RenderOffscreen", "-NoSound", "-unattended", "-nosplash", "-nop4"]
    if args.build or not all(
        (HERE / "Content" / (m + ".uasset")).exists() for m in ("Beacon", "Porcelain")
    ):
        stage = "shader"
        subprocess.run(
            [*common, "-run=pythonscript", "-NullRHI", "-script=" + str(HERE / "materials.py")],
            check=True,
            **options,
        )
    stage = "loading"
    return subprocess.Popen(
        [
            *common,
            "-game",
            "-ResX=1600",
            "-ResY=900",
            "-windowed",
            "-ForceRes",
            "-ExecCmds=DisableAllScreenMessages",
            "-HarborPort=" + folder.name,
        ],
        **options,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=HERE.parent / "data/agent_chat.db")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    database = args.db
    labels = json.loads((HERE / "locales/harbor.json").read_text(encoding="utf-8"))
    listener = socket.create_server((LOCAL, 0))
    folder = HERE / "Saved" / str(listener.getsockname()[1])
    folder.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((LOCAL, 0), Viewer)
    host = LOCAL + ":" + str(server.server_port)
    url = "http://" + host + ROOT
    for target in (frames, refresh, server.serve_forever):
        threading.Thread(target=target, daemon=True).start()
    if args.no_browser:
        print(url, flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        process = launch()
        while process.poll() is None:
            log = HERE / "Saved/Logs/Harbor.log"
            if not image and log.exists():
                with log.open("rb") as stream:
                    stream.seek(max(0, log.stat().st_size - 32768))
                    tail = stream.read()
                if b"LogShaderCompilers:" in tail or b"shadermap" in tail:
                    stage = "shader"
                if b"LoadMap:" in tail:
                    stage = "loading"
            if time.monotonic() - last_visit > (90 if image else 900):
                process.terminate()
                break
            time.sleep(1)
        if process.returncode:
            stage = "failed"
            time.sleep(5)
    except (OSError, subprocess.CalledProcessError):
        logging.exception("Unreal could not launch")
        stage = "failed"
        time.sleep(20)
    finally:
        server.shutdown()
        listener.close()
        shutil.rmtree(folder)
