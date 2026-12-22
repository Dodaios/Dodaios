"""Exercise a freshly built local release on a GPU host with an empty profile."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import numpy as np
from PIL import Image, ImageStat
from station.installer import host_target
from station.process import DIMENSIONS, PROFILES
from Tools.build_native import MATERIALS
from Tools.freeze_unix import LAUNCHERS, NO_WINDOW_CREATIONFLAGS, ROOT, station_digest
from Tools.verify_release import require, verify

if TYPE_CHECKING:
    from playwright.sync_api import Page


def appearance(image: Image.Image) -> list:
    """Measure colour and fine detail in a 16 by 9 grid of the unobstructed scene."""
    rgb = np.asarray(image.convert("RGB").resize((1024, 576)), dtype=np.float32)
    tiles = rgb.reshape(9, 64, 16, 64, 3).transpose(0, 2, 1, 3, 4)
    colour = tiles.mean(axis=(2, 3))
    detail = sum(np.abs(np.diff(tiles, axis=axis)).mean(axis=(2, 3, 4)) for axis in (2, 3)) / 2
    return np.concatenate([colour, detail[..., None]], axis=2).round(2).tolist()


def compare_windows(frames: list[dict], reference: dict, version: str) -> None:
    """Reject broad visual changes without requiring identical temporal noise or moving props."""
    require(
        reference["platform"] == "Windows" and reference["version"] == version,
        "Use the Windows reference from the same release",
    )
    for frame, expected in zip(frames, reference["frames"], strict=True):
        require(frame.get("profile") == expected.get("profile"), "Different graphics profile")
        for key in ("district", "view", "mode", "width", "height", "triangles"):
            require(frame[key] == expected[key], f"Different {key} in {frame['screenshot']}")
        current = np.asarray(frame["appearance"])
        baseline = np.asarray(expected["appearance"])
        require(
            current.shape == baseline.shape == (9, 16, 4) and np.isfinite(baseline).all(),
            "Invalid appearance measurements",
        )
        # Per-channel colour values are in 8-bit units. Ignore small changes
        # in flat regions and allow local movement in up to a tenth of the tiles.
        colour = np.abs(current[:, :, :3] - baseline[:, :, :3]).max(axis=2)
        detail = np.abs(current[:, :, 3] - baseline[:, :, 3])
        changed = (colour > 22) | (detail > np.maximum(2, baseline[:, :, 3] * 0.45))
        require(
            changed.mean() <= 0.1,
            f"Colour or surface detail differs in {changed.sum()} tiles of {frame['screenshot']}",
        )


def verify_renderer(log: str) -> None:
    require("GPU Crashed" not in log and "DXGI_ERROR_DEVICE_HUNG" not in log, "GPU fault")
    require("workstation paint confirmed" in log, "Missing desktop monitor paint")
    require(f"Canopy surfaces ready: {len(MATERIALS)} on " in log, "Unverified surface shaders")
    require("Marking Job Queue overflow" not in log, "Virtual shadow map marking overflow")
    for line in log.splitlines():
        if "LogMaterial:" in line and any(
            message in line.lower()
            for message in (
                "default material will be used",
                "missing cached shadermap",
                "failed to compile material",
                "missing shader map",
            )
        ):
            raise ValueError("Material fallback in the Unreal log")


def verify_profiles(logs: list[str]) -> None:
    """Keep the original resolution sweep and prove each preset reached the renderer."""
    for profile in PROFILES:
        require(
            any(f"Canopy graphics {profile}:" in log for log in logs),
            f"Missing renderer profile {profile}",
        )
    for log in logs:
        verify_renderer(log)
        if "Canopy graphics eco:" not in log:
            require(
                "Canopy relief ready: timber 4096x4096, mineral 2048x2048" in log,
                "Missing full resolution surface maps",
            )
        if "Canopy graphics cinematic: Nanite=1" in log:
            parts = re.findall(
                r"Canopy (\w+): (\d+) Nanite meshes, (\d+) card sets, (\d+) distance fields",
                log,
            )
            require(
                {"campus", "loft", "redwood", "mesa"} <= {name for name, *_ in parts}
                and all(int(count) > 0 for _, count, _, _ in parts)
                and "reverting to runtime geometry" not in log,
                "Missing cinematic architecture",
            )
            if "Lumen=1" in log:
                require(
                    all(count == cards == fields for _, count, cards, fields in parts),
                    "Incomplete Lumen surface cards or distance fields",
                )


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
    # Each step changes dimensions so the previous stream cannot satisfy readiness.
    steps = [(mode, "ultra") for mode in DIMENSIONS]
    steps.extend((PROFILES[key][0], key) for key in ("balanced", "eco", "cinematic"))
    for mode, profile in steps:
        width, height = DIMENSIONS[mode]
        if frames:
            page.locator('[data-drawer="config"]').click()
            control = f'data-quality="{mode}"' if profile == "ultra" else f'data-preset="{profile}"'
            page.locator(f"[{control}]").click()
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
            page.locator("#entrance").wait_for(state="hidden")
            page.locator("#transfer").wait_for(state="hidden", timeout=65000)
            page.wait_for_function(
                """([w, h]) => {
                    const v = document.querySelector('#screen');
                    return v.videoWidth === w && v.videoHeight === h && v.readyState >= 2;
                }""",
                arg=[width, height],
            )
            video = page.locator("#screen")
            page.locator("#pause").click()
            page.locator('#pause[data-tip="resume"]').wait_for()
            # Site() begins a gradual approach even when the reported view
            # is already "home". An explicit Home takes the lens to its final
            # pose. Wait for the flight and subsequent decoded frames.
            page.keyboard.press("Home")
            page.keyboard.press("h")
            page.locator("#hud").wait_for(state="hidden")
            before = video.evaluate("""v => {
                const q = v.getVideoPlaybackQuality();
                return [v.currentTime, q.totalVideoFrames - q.droppedVideoFrames];
            }""")
            page.wait_for_function(
                """([t, n]) => {
                    const v = document.querySelector('#screen');
                    const q = v.getVideoPlaybackQuality();
                    const shown = q.totalVideoFrames - q.droppedVideoFrames;
                    return v.currentTime >= t + 2 && shown >= n + 30;
                }""",
                arg=before,
            )
            require(
                stats.get("paused")
                and stats.get("view") == "home"
                and stats.get("map") == district,
                "Camera or scene changed during capture",
            )
            require(stats.get("target") == PROFILES[profile][1], "Incorrect frame rate limit")
            name = f"{len(frames)}-{profile}-{mode}-{district}.png"
            page.screenshot(path=output / name)
            page.keyboard.press("h")
            page.locator("#pause").click()
            page.locator('#pause[data-tip="pause"]').wait_for()
            with Image.open(output / name) as image:
                require(image.size == (width, height), "Incorrect browser viewport")
                center = image.crop((width // 4, height // 4, 3 * width // 4, 3 * height // 4))
                require(ImageStat.Stat(center.convert("L")).stddev[0] > 8, "Blank campus")
                tiles = appearance(image)
            require(not errors, "Player script error")
            frames.append(
                {
                    "district": district,
                    "profile": profile,
                    "mode": mode,
                    "width": width,
                    "height": height,
                    "triangles": stats["triangles"],
                    "view": stats["view"],
                    "appearance": tiles,
                    "screenshot": name,
                }
            )
            print(
                f"Verified Unreal and decoded video: {width} x {height}, district {district}",
                flush=True,
            )
            if profile != "cinematic":
                continue
            # A cut from the walking camera to the glass workshop exposed a
            # shadow marking overflow even when the district overview was clean.
            for view in ("walk", "model") if district == 0 else ("ride",):
                page.locator("#shot").click()
                page.locator(f'#contents [data-view="{view}"]').click()
                start = stats.get("scene")
                page.wait_for_function(
                    "start => document.querySelector('#screen').currentTime >= start + 8",
                    arg=video.evaluate("v => v.currentTime"),
                    timeout=65000,
                )
                require(
                    stats.get("map") == district
                    and stats.get("view") == view
                    and not stats.get("paused")
                    and start is not None
                    and stats.get("scene", 0) > start,
                    f"Scene did not advance in the {view} view of district {district}",
                )
                require(not errors, "Player script error during camera change")
                print(f"Verified Cinematic camera: {view}, district {district}", flush=True)
    return frames


def request_exit(http, token: str) -> None:
    # A slow resolution switch can outlive a failed test. The station rejects
    # exit until that action finishes. Killing just the Windows bootstrapper
    # would leave the station holding files in the disposable profile.
    deadline = time.monotonic() + 180
    while True:
        response = http.post("/manage/exit", headers={"X-Canopy-Session": token}, max_redirects=0)
        if response.ok:
            return
        if response.status != 409 or time.monotonic() >= deadline:
            raise RuntimeError(f"Station rejected shutdown ({response.status})")
        time.sleep(1)


def qualify(build: Path, output: Path, channel: str | None, reference: Path | None) -> None:
    from playwright.sync_api import sync_playwright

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
                        request_exit(http, token)
                        require(process.wait(timeout=45) == 0, "Station shutdown failed")
                finally:
                    if process.poll() is None:
                        process.kill()
                    http.dispose()
                    if (base / "Logs").is_dir():
                        shutil.copytree(base / "Logs", output / "Logs")
        # Unreal rotates Theatre.log on every resolution change.
        logs = list((output / "Logs").glob("Theatre*.log"))
        require(len(logs) == len(DIMENSIONS) + len(PROFILES) - 1, "Missing renderer launch log")
        verify_profiles([path.read_text(encoding="utf-8", errors="replace") for path in logs])
        if reference:
            compare_windows(
                frames, json.loads(reference.read_text(encoding="utf-8")), info["version"]
            )
        result = {
            "platform": target,
            "package": info["package_sha256"],
            "frames": frames,
            "version": info["version"],
            "compared_to_windows": reference is not None,
        }
        (output / "render.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="Local build_native output (trusted builds only)")
    parser.add_argument("--out", type=Path, required=True, help="Fresh evidence directory")
    parser.add_argument("--channel", choices=("chrome", "msedge", "chromium"))
    parser.add_argument(
        "--windows-reference", type=Path, help="Windows render.json for this revision"
    )
    args = parser.parse_args()
    qualify(
        args.build.resolve(strict=True), args.out.resolve(), args.channel, args.windows_reference
    )
