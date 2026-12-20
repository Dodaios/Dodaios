"""Exercise a freshly built local release on a GPU host with an empty profile."""

from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageStat
from playwright.sync_api import Page, sync_playwright
from station.installer import host_target
from station.process import DIMENSIONS
from Tools.freeze_unix import LAUNCHERS, NO_WINDOW_CREATIONFLAGS, ROOT, station_digest
from Tools.verify_release import require, verify


def exercise(page: Page, origin: str, output: Path) -> list[dict]:
    stats: dict = {}
    errors = []
    frames = []

    def receive(message):
        data = json.loads(message)
        if data.get("type") == "stats":
            stats.clear()
            stats.update(data)

    def control(ws):
        if urlsplit(ws.url).path == "/control":
            ws.on("framereceived", receive)

    page.on("websocket", control)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(origin + "/?lang=de&join=0")
    page.locator("#options").wait_for()
    page.screenshot(path=output / "menu.png")
    page.locator("#start").click()
    for mode, (width, height) in DIMENSIONS.items():
        if mode != "4k":
            page.locator('[data-drawer="config"]').click()
            page.locator(f'[data-quality="{mode}"]').click()
        page.set_viewport_size({"width": width, "height": height})
        # Return home before switching resolution. Each switch must actually
        # replace the stream, even if the previous frame is still displayed.
        for district in (0, 1, 2, 3, 0) if mode == "4k" else (0,):
            if frames and frames[-1]["district"] != district:
                page.keyboard.press(str(district + 1))
            deadline = time.monotonic() + 180
            while not (
                stats.get("ready")
                and stats.get("map") == district
                and (stats.get("width"), stats.get("height")) == (width, height)
                and stats.get("triangles", 0) > 0
            ):
                if page.locator("#explain.notice").is_visible() or time.monotonic() > deadline:
                    raise RuntimeError(f"No native scene at {mode}, district {district}")
                page.wait_for_timeout(200)
            page.locator("#hud").wait_for()
            page.locator("#transfer").wait_for(state="hidden", timeout=65000)
            page.wait_for_function(
                """([w, h]) => {
                    const v = document.querySelector('#screen');
                    return v.videoWidth === w && v.videoHeight === h && v.readyState >= 2;
                }""",
                arg=[width, height],
            )
            video = page.locator("#screen")
            before = video.evaluate("v => v.getVideoPlaybackQuality().totalVideoFrames")
            page.wait_for_function(
                """n => document.querySelector('#screen').getVideoPlaybackQuality()
                    .totalVideoFrames >= n + 10""",
                arg=before,
            )
            if not frames:
                for state in ("resume", "pause"):
                    page.locator("#pause").click()
                    page.locator(f'#pause[data-tip="{state}"]').wait_for()
            name = f"{len(frames)}-{mode}-{district}.png"
            page.screenshot(path=output / name)
            with Image.open(output / name) as image:
                require(image.size == (width, height), "Incorrect browser viewport")
                center = image.crop((width // 4, height // 4, 3 * width // 4, 3 * height // 4))
                require(ImageStat.Stat(center.convert("L")).stddev[0] > 8, "Blank campus")
            require(not errors, "Player script error")
            frames.append(
                {
                    "district": district,
                    "mode": mode,
                    "width": width,
                    "height": height,
                    "triangles": stats["triangles"],
                    "view": stats["view"],
                    "screenshot": name,
                }
            )
            print(
                f"Verified Unreal and decoded video: {width} x {height}, district {district}",
                flush=True,
            )
    return frames


def qualify(build: Path, output: Path, channel: str | None) -> None:
    target = host_target()
    release = build / "Release"
    info = verify(release, ROOT, portable=target != "Windows")
    require(info.get("platform", "Windows") == target, "Wrong native target")
    if target == "Windows":
        launcher = Path("Station/Canopy-Station.exe")
    else:
        launcher = LAUNCHERS[target]
        report = json.loads((build / "launcher.json").read_text(encoding="utf-8"))
        require(
            station_digest(release, launcher, installed=False) == report["station_digest"],
            "Changed frozen station",
        )
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=output) as temp, sync_playwright() as driver:
        base = Path(temp)
        (base / "Data").mkdir()
        if target == "Windows":
            shutil.copytree(release / "Station/Portal", base / "Station/Portal")
            for name in ("package.json", "Canopy.zip"):
                shutil.copyfile(release / "Station" / name, base / "Station" / name)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with subprocess.Popen(
            [
                str(release / launcher),
                "--no-open",
                "--base",
                str(base),
                "--data",
                str(base / "Data"),
                "--port",
                str(port),
            ],
            cwd=release,
            encoding="utf-8",
            creationflags=NO_WINDOW_CREATIONFLAGS,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as process:
            origin = f"http://127.0.0.1:{port}"
            http = driver.request.new_context(base_url=origin)
            token = None
            try:
                deadline = time.monotonic() + 60
                while True:
                    require(process.poll() is None, "Station exited before readiness")
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=1):
                            break
                    except (ConnectionRefusedError, TimeoutError):
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(0.25)
                session = http.get("/session", max_redirects=0).json()
                require(
                    session["app"] == "dodaios-canopy"
                    and not session["staging"]
                    and not session["installed"]
                    and session["version"] == info["version"]
                    and session["quality"] == "4k",
                    "Unexpected station or quality",
                )
                token = session["token"]
                browser = driver.chromium.launch(channel=channel)
                try:
                    page = browser.new_page(viewport={"width": 1440, "height": 900})
                    frames = exercise(page, origin, output)
                finally:
                    browser.close()
            finally:
                try:
                    if token and process.poll() is None:
                        http.post(
                            "/manage/exit", headers={"X-Canopy-Session": token}, max_redirects=0
                        )
                        require(process.wait(timeout=45) == 0, "Station shutdown failed")
                finally:
                    if process.poll() is None:
                        process.kill()
                    http.dispose()
                    if (base / "Logs").is_dir():
                        shutil.copytree(base / "Logs", output / "Logs")
        # Unreal rotates Theatre.log on every resolution change.
        logs = list((output / "Logs").glob("Theatre*.log"))
        require(len(logs) == len(DIMENSIONS), "Missing renderer launch log")
        for path in logs:
            log = path.read_text(encoding="utf-8", errors="replace")
            require("workstation paint confirmed" in log, "Missing desktop monitor paint")
        result = {"platform": target, "package": info["package_sha256"], "frames": frames}
        (output / "render.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="Local build_native output (trusted builds only)")
    parser.add_argument("--out", type=Path, required=True, help="Fresh evidence directory")
    parser.add_argument("--channel", choices=("chrome", "msedge", "chromium"))
    args = parser.parse_args()
    qualify(args.build.resolve(strict=True), args.out.resolve(), args.channel)
