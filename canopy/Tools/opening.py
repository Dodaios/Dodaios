"""Measure how long a person waits for the campus, from the click to the open scene.

Every run starts a fresh station with a disposable profile and a real browser.
The report splits the wait into the steps of the launcher, the engine, the
scene and the picture. Run it from canopy, for example

    python -B -m Tools.opening --game <Canopy.exe> --runs 3
    python -B -m Tools.opening --station <Canopy-Station.exe> --base <installed profile>
"""

from __future__ import annotations

import argparse
import http.client
import json
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
NO_WINDOW_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STAMP = re.compile(r"^\[(\d{4}\.\d\d\.\d\d-\d\d\.\d\d\.\d\d):(\d{3})\]")
# The first line of the renderer log that proves each step.
MARKS = {
    "engine": "Canopy graphics ",
    "scene": "Canopy opened map ",
    "screens": "workstation paint ",
}
OPEN = "() => document.querySelector('#entrance')?.classList.contains('depart')"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def listening(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.05)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def renderer_steps(log: Path, start: float) -> dict[str, float]:
    steps = {}
    for line in log.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        stamp = STAMP.match(line)
        if not stamp:
            continue
        for name, text in MARKS.items():
            if name not in steps and text in line:
                at = datetime.strptime(stamp[1], "%Y.%m.%d-%H.%M.%S").replace(tzinfo=UTC)
                steps[name] = round(at.timestamp() + int(stamp[2]) / 1000 - start, 2)
    return steps


def opening(browser, args, base: Path) -> dict[str, float]:
    port = free_port()
    source = [sys.executable, "-B", "-m", "station.server"]
    command = [str(args.station)] if args.station else source
    command += ["--no-open", "--port", str(port), "--base", str(base), "--quality", args.quality]
    if args.game:
        command += ["--game", str(args.game), "--scene", str(args.scene)]
    if args.data:
        command += ["--data", str(args.data)]
    page = browser.new_page(viewport={"width": 1600, "height": 900})
    start = time.time()
    station = subprocess.Popen(
        command,
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    try:
        while not listening(port):
            if station.poll() is not None or time.time() - start > 60:
                raise RuntimeError("The station did not open its port")
            time.sleep(0.02)
        steps = {"station": round(time.time() - start, 2)}
        page.goto(f"http://localhost:{port}/?join=1")
        page.wait_for_function(OPEN, timeout=150_000, polling=50)
        steps["open"] = round(time.time() - start, 2)
        if args.shot:
            page.wait_for_timeout(1500)
            page.screenshot(path=args.shot)
        steps.update(renderer_steps(base / "Logs" / "Theatre.log", start))
        if args.again:
            # Close the window as a person would, then come back to it.
            page.close()
            time.sleep(args.again)
            page = browser.new_page(viewport={"width": 1600, "height": 900})
            back = time.time()
            page.goto(f"http://localhost:{port}/?join=1")
            page.wait_for_function(OPEN, timeout=150_000, polling=50)
            steps["again"] = round(time.time() - back, 2)
        return steps
    finally:
        page.close()
        try:
            link = http.client.HTTPConnection("localhost", port, timeout=5)
            link.request("GET", "/session")
            token = json.load(link.getresponse())["token"]
            link.request("POST", "/manage/exit", headers={"X-Canopy-Session": token})
            link.getresponse().read()
            station.wait(45)
        except (OSError, subprocess.TimeoutExpired):
            station.terminate()
            station.wait(20)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--game", type=Path, help="Packaged game, started by the source station")
    source.add_argument("--station", type=Path, help="Frozen station with its installed game")
    parser.add_argument("--scene", type=Path, default=ROOT / "Saved" / "Scene")
    parser.add_argument("--base", type=Path, help="Profile to use. The default is disposable")
    parser.add_argument("--data", type=Path, help="Read-only session data for the desks")
    parser.add_argument("--workspaces", type=Path, help="Copy this workspace list to the profile")
    parser.add_argument("--quality", choices=("4k", "1440", "1080"), default="4k")
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--again", type=float, default=0, help="Reopen after this many seconds")
    parser.add_argument("--shot", type=Path, help="Save the first view of the last run")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    for name in ("game", "station", "scene", "base", "data"):
        if getattr(args, name):
            setattr(args, name, getattr(args, name).resolve())
    runs = []
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel=args.channel)
        for _ in range(args.runs):
            base = args.base or Path(tempfile.mkdtemp(prefix="canopy-opening-"))
            try:
                if args.workspaces:
                    shutil.copyfile(args.workspaces, base / "workspaces.json")
                runs.append(opening(browser, args, base))
                print(json.dumps(runs[-1]), flush=True)
            finally:
                if not args.base:
                    shutil.rmtree(base, ignore_errors=True)
        browser.close()
    report = {"runs": runs, "median": round(statistics.median(r["open"] for r in runs), 2)}
    print(json.dumps({"median": report["median"]}))
    if args.out:
        args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
