"""One immutable checkout per build. One private profile per process."""

from __future__ import annotations

import hashlib
import html
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import psutil

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts import dev_preview
from scripts.previews.repository import Repository, command

BUILD_LOCK = threading.Lock()
HOST = "127.0.0.1"


def cache_root(repo: Path) -> Path:
    key = hashlib.sha256(os.fsencode(repo.resolve())).hexdigest()[:12]
    return Path.home() / ".cache" / "dodaios" / key


def environment(profile: Path, slot: int) -> dict[str, str]:
    # No inherited provider variables, SSH agent, CLI config or shared browser profile.
    safe = {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "SYSTEMDRIVE",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "LANG",
        "LC_ALL",
        "SSL_CERT_FILE",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in safe}
    profile.mkdir(parents=True, exist_ok=True)
    for key in (
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_CACHE_HOME",
        "TEMP",
        "TMP",
        "TMPDIR",
    ):
        env[key] = str(profile)
    env.update(
        JARVIS_INSTANCE="dev",
        JARVIS_DATA_DIR=str(profile / "data"),
        JARVIS_CONFIG=str(profile / "preview.toml"),
        JARVIS_BIND_HOST=HOST,
        PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring",
        DODAIOS_PREVIEW_SLOT=str(slot),
        PYTHONUTF8="1",
    )
    return env


def prepare(repo: Repository, items: list[dict], root: Path) -> Path:
    head = repo.materialize(items)
    tag = hashlib.sha256(badge(items).encode()).hexdigest()[:10]
    wt = root / "builds" / f"{head}-{tag}"
    with BUILD_LOCK:
        if not (wt / ".git").exists():
            wt.parent.mkdir(parents=True, exist_ok=True)
            command(
                repo.path,
                "git",
                "clone",
                "-q",
                "--shared",
                "--no-checkout",
                "--",
                str(repo.path),
                str(wt),
            )
        if command(wt, "git", "rev-parse", "HEAD") != head:
            command(wt, "git", "checkout", "--detach", "--quiet", head)
        elif not (wt / dev_preview.FRONTEND / "package.json").is_file():
            command(wt, "git", "checkout", "--detach", "--quiet", head)
        if command(wt, "git", "status", "--porcelain", "--untracked-files=no"):
            raise ValueError("dirty")
        index = wt / dev_preview.DIST / "index.html"
        marker = wt / ".git" / "preview-complete"
        if index.exists() and marker.exists() and marker.read_text(encoding="utf-8") == head:
            return wt
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not npm:
            raise ValueError("npm")
        with (wt / ".git" / "build.log").open("w", encoding="utf-8") as log:
            for args in (["ci", "--no-audit", "--no-fund"], ["run", "build"]):
                subprocess.run(
                    [npm, *args],
                    cwd=wt / dev_preview.FRONTEND,
                    env=environment(root / "builder", 0),
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    encoding="utf-8",
                    creationflags=NO_WINDOW_CREATIONFLAGS,
                    check=True,
                    timeout=1500,
                )
        if not index.is_file():
            raise ValueError("build")
        stamp(index, items)
        marker.write_text(head, encoding="utf-8")
    return wt


def badge(items: list[dict]) -> str:
    return " + ".join(f"#{i['number']} · {i['agent']} · {i['head'][:9]}" for i in items)


def stamp(index: Path, items: list[dict]) -> None:
    """The banner is part of the preview build only, never the tracked source."""
    label = html.escape(badge(items))
    details = html.escape(" / ".join(i["title"] for i in items))
    markup = (
        '<aside id="preview-identity" style="position:fixed;bottom:5px;right:10px;'
        "z-index:2147483647;pointer-events:none;background:#31205c;color:#fff;"
        "font:600 12px system-ui;padding:5px 10px;border-radius:8px;max-width:70vw;"
        'overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'
        f"DEV · {label} · {details}</aside>"
    )
    text = index.read_text(encoding="utf-8")
    if 'id="preview-identity"' not in text:
        if "</body>" not in text:
            raise ValueError("build")
        index.write_text(text.replace("</body>", markup + "</body>"), encoding="utf-8")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return int(sock.getsockname()[1])


def stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        parent = psutil.Process(process.pid)
        group = [*parent.children(recursive=True), parent]
    except psutil.NoSuchProcess:
        return
    for proc in group:
        try:
            proc.terminate()
        except psutil.NoSuchProcess:
            continue
    for proc in psutil.wait_procs(group, timeout=8)[1]:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            continue
    process.wait(timeout=10)


def seed_profile(profile: Path, view: str) -> None:
    """Give a fresh test profile an empty workspace without accepting terms or adding accounts."""
    from dodaios.setup import state

    if view == "onboarding":
        return
    path = profile / "data" / "setup_state.json"
    state.mark_onboarding_complete(path)
    state.finish_first_conversation("skipped", path)
    state.mark_tour_complete(path)


def desktop_available() -> bool:
    return sys.platform in {"win32", "darwin"} or bool(
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    )


def native_launch(repo: Path, items: list[dict], slot: int, env: dict[str, str]) -> list[str]:
    """Start the actual app shell with a private profile and the installed Electron runtime."""
    if not desktop_available():
        return ["--headless"]
    from dodaios.ui.electron_runtime import find_electron_executable

    for key in (
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "XDG_RUNTIME_DIR",
        "XAUTHORITY",
        "DBUS_SESSION_BUS_ADDRESS",
    ):
        if key in os.environ:
            env[key] = os.environ[key]
    binary = find_electron_executable(repo / "data")
    if binary:
        env["JARVIS_ELECTRON_BIN"] = str(binary)
    env["JARVIS_BRANDED_LAUNCH"] = "1"  # Keep the monitored parent, Electron owns the app icon.
    env["JARVIS_PREVIEW_VIEW"] = items[0]["view"]
    numbers = " + ".join(f"#{item['number']}" for item in items)
    role = f"Agent {slot}" if slot else "Review"
    env["JARVIS_PREVIEW_CAPTION"] = f"{numbers} · {items[0]['agent']} · {role}"
    return ["--instance", "dev"]


def boot(
    repo: Repository,
    items: list[dict],
    profile: Path,
    slot: int,
    cancel: threading.Event,
    *,
    mode: str,
) -> tuple[subprocess.Popen, str]:
    wt = prepare(repo, items, cache_root(repo.path))
    if cancel.is_set():
        raise ValueError("cancelled")
    for item in items:
        repo.facts(item["number"], item["head"])
    port = free_port()
    exe = repo.path / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = environment(profile, slot)
    env["DODAIOS_PREVIEW_PROJECT"] = hashlib.sha256(os.fsencode(repo.path)).hexdigest()[:20]
    seed_profile(profile, items[0]["view"])
    with (profile / "launcher.log").open("a", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [
                str(exe) if exe.is_file() else sys.executable,
                "-m",
                "dodaios.ui.web.launcher",
                *(
                    native_launch(repo.path, items, slot, env)
                    if mode == "desktop"
                    else ["--headless"]
                ),
                "--port",
                str(port),
                "--no-lock",
            ],
            cwd=wt,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    url = f"http://{HOST}:{port}/"
    try:
        deadline = time.monotonic() + 240
        while not cancel.wait(1) and proc.poll() is None and time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=3) as response:  # noqa: S310 - fixed loopback host
                    if b"preview-identity" in response.read():
                        return proc, url
            except OSError:
                continue
        raise RuntimeError("boot")
    except BaseException:
        stop(proc)
        raise
