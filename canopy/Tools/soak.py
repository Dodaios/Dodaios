"""One continuous test on a marked temporary Windows station.

Use an isolated, installed test station with Tools/rehearsal.py --init.
The full run visits all districts, crosses daylight boundaries, moves by
hand, inspects work, spends one minute at 30 fps, pauses, and resumes.
--travel instead repeats the same four locations to measure allocation reuse.
--hour measures one hour of second-screen use and yields to the installed game.
No user database, desktop capture, persistent watcher or remote service is used.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import sys
import subprocess
from builtins import BaseExceptionGroup
import tempfile
import time

import aiohttp
import psutil

ROOT = Path(__file__).absolute().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools import capture, performance  # noqa: E402

NO_WINDOW_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SEQUENCE = [
    (0, "view", "home"),
    (0.01, "cycle", True),
    (0.1, "rate", 1),
    (10, "drift", True),
    (32, "view", "atrium", False),
    (35, "drift", False),
    (44, "view", "walk"),
    (83, "view", "home"),
    (101, "view", "model"),
    (118, "view", "proofing"),
    (135, "view", "history"),
    (156, "map", 1),
    (168, "view", "map"),
    (179, "view", "ride"),
    (218, "view", "home"),
    (235, "map", 2),
    (245, "view", "atrium"),
    (263, "view", "ride"),
    (297, "view", "map"),
    (320, "map", 3),
    (331, "view", "map"),
    (347, "view", "ride"),
    (414, "view", "home"),
    (421, "map", 0),
    (438, "view", "garden"),
    (448, "view", "walk"),
    (492, "view", "home"),
    (508, "seat", 1),
    (517, "code", 1),
    (526, "face", 1),
    (534, "hands", 1),
    (541, "view", "atrium"),
    (556, "view", "home"),
    (566, "pan", 0, 0.07, 0.025),
    (568, "zoom", -0.34, -0.065, -0.04),
    (571, "orbit", 0, 0.19, 0.021),
    (576, "orbit", 0, -0.23, -0.066),
    (582, "view", "home"),
    (593, "view", "line"),
    (607, "view", "plotter"),
    (620, "view", "home"),
    (630, "eco", True),
    (649, "view", "model"),
    (681, "view", "home"),
    (690, "eco", False),
    (701, "view", "library"),
    (724, "view", "home"),
    (740, "drift", True),
    (772, "drift", False),
    (774, "view", "home"),
    (804, "cycle", False),
    (806, "time", 16.21),
    (810, "pause", True),
    (818, "pause", False),
    (822, "view", "home"),
]
STILLS = [
    6,
    28,
    40,
    61,
    87,
    108,
    125,
    142,
    175,
    194,
    215,
    249,
    278,
    306,
    342,
    374,
    399,
    430,
    449,
    475,
    498,
    513,
    520,
    530,
    538,
    549,
    573,
    598,
    614,
    638,
    675,
    704,
    751,
    780,
    820,
]
MIB = 1024**2


def hour_route():
    """Keep the first and last minute comparable and use 30 fps in between."""
    events = [
        (0.0, "view", "home"),
        (0.05, "time", 16.21),
        (0.12, "rate", 1),
        (60, "eco", True),
        (75, "cycle", True),
    ]
    for lap in range(4):
        begin = 105 + lap * 780
        events.extend(
            (begin + seconds, op, value)
            for seconds, op, value in [
                (0, "view", "walk"),
                (55, "view", "atrium"),
                (95, "seat", 1),
                (108, "code", 1),
                (120, "hands", 1),
                (136, "view", "home"),
                (155, "drift", True),
                (199, "drift", False),
                (206, "map", 1),
                (221, "view", "map"),
                (243, "view", "ride"),
                (305, "view", "home"),
                (340, "map", 2),
                (360, "view", "ride"),
                (439, "view", "map"),
                (484, "map", 3),
                (501, "view", "ride"),
                (572, "view", "home"),
                (614, "map", 0),
                (640, "view", "line"),
                (665, "view", "model"),
                (691, "view", "plotter"),
                (716, "view", "proofing"),
                (734, "view", "home"),
            ]
        )
    events.extend(
        [
            (3240, "view", "history"),
            (3280, "view", "home"),
            (3340, "pause", True),
            (3350, "pause", False),
            (3370, "drift", True),
            (3490, "drift", False),
            (3500, "cycle", False),
            (3502, "time", 16.21),
            (3505, "view", "home"),
            (3540, "eco", False),
        ]
    )
    return [
        (float(t), dict(type=kind, value=value, cut=True)) for t, kind, value in events
    ]


def commands(travel=False):
    if travel:
        return [
            (0.0, {"type": "time", "value": 16.21}),
            *[
                (n * 10.0, {"type": "map", "value": n % 4, "cut": True})
                for n in range(1, 21)
            ],
        ]
    out = []
    for stamp, kind, value, *extra in SEQUENCE:
        cmd = dict(type=kind, value=value, cut=True)
        if len(extra) == 2:
            cmd.update(x=extra[0], y=extra[1])
        elif extra:
            cmd["cut"] = extra[0]
        out.append((float(stamp), cmd))
    return out


def temporary(folder):
    folder = folder.resolve(strict=True)
    root = Path(tempfile.gettempdir()).resolve()
    if not folder.is_relative_to(root) or folder == root:
        raise ValueError("A marked temporary station is required")
    return folder


async def validate(args, origin):
    args.base = temporary(args.base)
    args.profile = temporary(args.profile)
    marker = (args.profile / "studio-qa").read_text(encoding="ascii")
    if not re.fullmatch("[a-f0-9]{32}", marker):
        raise ValueError("Unrecognised rehearsal marker")
    threads = {
        hashlib.sha256(("canopy/thread/" + marker + str(i)).encode()).hexdigest()
        for i in range(24)
    }
    async with aiohttp.ClientSession(
        trust_env=False, cookie_jar=aiohttp.DummyCookieJar()
    ) as client:
        async with client.get(origin + "/session", allow_redirects=False) as response:
            state = await response.json()
        if not (
            state.get("installed")
            and state.get("quality") == "4k"
            and state.get("phase_game") == "idle"
            and state.get("app") == "dodaios-canopy"
            and not state.get("staging")
        ):
            raise ValueError("Start an idle packaged QA station at 4K")
        async with client.ws_connect(
            origin + "/control", origin=origin, params={"token": state["token"]}
        ) as socket:
            async with asyncio.timeout(16):
                while True:
                    message = await socket.receive_json()
                    if message.get("type") != "frame":
                        continue
                    current = {a.get("thread") for a in message["agents"] if a}
                    if current != threads:
                        raise ValueError(
                            "The station is not bound to the named synthetic profile"
                        )
                    return


def renderer(base):
    log = base / "Logs" / "Station.log"
    if not log.is_file():
        return None
    ids = re.findall(rb"Opened renderer PID (\d+)", log.read_bytes()[-48000:])
    if not ids:
        return None
    try:
        job = psutil.Process(int(ids[-1]))
        if (
            Path(job.exe()).resolve()
            != (base / "Runtime/Windows/Canopy/Binaries/Win64/Canopy.exe").resolve()
        ):
            return None
        return job
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None


def check_live():
    # Look up only the installed game's last PID and executable. Do not
    # connect to the live controller or capture any of its content.
    home = os.environ.get("LOCALAPPDATA")
    if home and renderer(Path(home) / "Dodaios/Canopy") is not None:
        raise capture.CaptureError("live_viewer_has_priority")


async def observe(args, report, done):
    # The helper belongs to this QA receiver only. No management settings
    # are changed. Board values include any other applications using it.
    binary = (
        Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/nvidia-smi.exe"
    )
    meter = await asyncio.create_subprocess_exec(
        str(binary),
        "--query-gpu=temperature.gpu,utilization.gpu,utilization.encoder,utilization.decoder,memory.used,power.draw",
        "--format=csv,noheader,nounits",
        "--loop-ms=2000",
        "--id=0",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    job = None
    try:
        psutil.cpu_percent()
        with (args.out / "hardware.jsonl").open("x", encoding="utf-8") as out:
            while not done.is_set():
                raw = await asyncio.wait_for(meter.stdout.readline(), timeout=20)
                if args.hour:
                    check_live()
                if not raw:
                    raise RuntimeError("The board monitor stopped")
                fields = raw.decode("utf-8").strip().split(",")
                if len(fields) != 6:
                    continue
                try:
                    gpu = dict(
                        zip(
                            (
                                "temperature_c",
                                "graphics_pct",
                                "encoder_pct",
                                "decoder_pct",
                                "board_mib",
                                "board_watts",
                            ),
                            (float(x) for x in fields),
                        )
                    )
                except ValueError:
                    # An unavailable counter must not be reported as zero.
                    continue
                if job is None:
                    job = renderer(args.base)
                if not job:
                    continue
                try:
                    ram = job.memory_info()
                except psutil.NoSuchProcess as err:
                    raise RuntimeError("Renderer exited") from err
                state = report["stats"][-1] if report["stats"] else {}
                row = dict(
                    at_s=round(report["elapsed_s"], 3),
                    frame=report["decoded_frames"],
                    map=state.get("map"),
                    view=state.get("view"),
                    limit=state.get("target"),
                    cpu_pct=psutil.cpu_percent(),
                    rss_mib=round(ram.rss / MIB, 2),
                    private_mib=round(ram.private / MIB, 2),
                    available_mib=round(psutil.virtual_memory().available / MIB, 2),
                    **gpu,
                )
                print(json.dumps(row, allow_nan=False), file=out, flush=True)
                if row["private_mib"] > 16384:
                    raise capture.CaptureError("test_commit_budget_exceeded")
    finally:
        if meter.returncode is None:
            meter.terminate()
        await meter.wait()


def metrics(args, report):
    summary = performance.summarize(report)
    stats = [
        r for r in report["stats"] if r.get("ready") and r.get("time_s") is not None
    ]
    logs = [
        json.loads(line)
        for line in (args.out / "hardware.jsonl").read_text().splitlines()
    ]
    clocks = [r["time"] for r in stats if r.get("cycle")]
    summary["clock_wraps"] = sum(b < a - 20 for a, b in zip(clocks, clocks[1:]))
    summary["visits"] = [
        dict(at_s=r["time_s"], district=r["map"], load_s=round(r["load"], 4))
        for p, r in zip(stats, stats[1:])
        if p["map"] != r["map"]
    ]
    summary["measured_cycle_hours"] = (
        round((clocks[-1] - clocks[0]) + 24 * summary["clock_wraps"], 3)
        if clocks
        else 0
    )
    summary["physical_sensors"] = {}
    for limit in [30, 60]:
        samples = [row for row in logs if row["at_s"] > 3 and row["limit"] == limit]
        if not samples:
            continue
        sensors = {
            name: performance.dist([row[name] for row in samples])
            for name in (
                "cpu_pct",
                "rss_mib",
                "private_mib",
                "available_mib",
                "board_mib",
                "graphics_pct",
                "encoder_pct",
                "decoder_pct",
                "temperature_c",
                "board_watts",
            )
        }
        sensors["mean_watts"] = round(
            statistics.mean(row["board_watts"] for row in samples), 2
        )
        sensors["minimum_available_mib"] = min(row["available_mib"] for row in samples)
        summary["physical_sensors"][str(limit)] = sensors
    if args.hour:
        windows = []
        for start in range(0, 3600, 300):
            part = [r for r in logs if start < r["at_s"] < start + 300]
            if len(part) < 70:
                raise ValueError("Missing interval of second-screen telemetry")
            windows.append(
                dict(
                    start=start,
                    private_mib=round(
                        statistics.median(r["private_mib"] for r in part), 2
                    ),
                    resident_mib=round(
                        statistics.median(r["rss_mib"] for r in part), 2
                    ),
                    board_watts=round(
                        statistics.mean(r["board_watts"] for r in part), 2
                    ),
                    fps=round(
                        (part[-1]["frame"] - part[0]["frame"])
                        / (part[-1]["at_s"] - part[0]["at_s"]),
                        3,
                    ),
                )
            )
        summary["five_minutes"] = windows
        if (
            len(summary["visits"]) != 16
            or summary["measured_cycle_hours"] < 100
            or not any(row["at_s"] > 3560 and row["limit"] == 60 for row in logs)
        ):
            raise ValueError("Incomplete hour route or return to full refresh")
    with (args.out / "summary.json").open("x") as f:
        json.dump(summary, f, indent=2)
    if {r["map"] for r in stats} != {0, 1, 2, 3} or len(logs) < args.duration * 0.22:
        raise ValueError("Incomplete district or sensor coverage")
    if args.travel:
        if len(summary["visits"]) != 20:
            raise ValueError("Incomplete travel sequence")
    elif (
        summary["measured_cycle_hours"] < 24
        or not any(r.get("paused") for r in stats)
        or "30" not in summary["physical_sensors"]
    ):
        raise ValueError("Incomplete day, pause or eco observations")
    print(
        "Decoded frames",
        report["decoded_frames"],
        "fps",
        report["decoded_fps"],
        "visits",
        len(summary["visits"]),
        "day hours",
        summary["measured_cycle_hours"],
        flush=True,
    )


async def run(args):
    origin = f"http://127.0.0.1:{args.port}"
    if args.hour:
        check_live()
    await validate(args, origin)
    args.duration = 3600 if args.hour else 218 if args.travel else 830
    args.out.mkdir(exist_ok=False, parents=True)
    opts = capture.parse(
        [
            "--url",
            origin,
            "--out",
            str(args.out),
            "--duration",
            str(args.duration),
            "--decoder",
            "cuda",
            "--timeout",
            "160",
            "--stall-timeout",
            "40",
        ]
    )
    opts.commands = hour_route() if args.hour else commands(args.travel)
    opts.shot = [] if args.travel or args.hour else STILLS
    report = dict(
        schema=1,
        codec="H264",
        synthetic=True,
        decoded_frames=0,
        elapsed_s=0,
        duration_s=args.duration,
        shots=[],
        stats=[],
        commands_sent_s=[],
    )
    done = asyncio.Event()
    started = time.perf_counter()
    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(observe(args, report, done))
            try:
                await capture.capture(opts, report)
            finally:
                done.set()
    finally:
        with (args.out / "report.json").open("x", encoding="utf-8") as file:
            json.dump(report, file, indent=2)
    metrics(args, report)
    print("Total seconds", round(time.perf_counter() - started, 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--travel", action="store_true")
    mode.add_argument("--hour", action="store_true")
    args = parser.parse_args()
    if args.port == 7820 or not 1024 <= args.port <= 65535:
        parser.error("Use a private rehearsal port")
    try:
        asyncio.run(run(args))
    except Exception as exc:
        # Never copy a receiver URL, token or SDP to output.
        while isinstance(exc, BaseExceptionGroup):
            exc = exc.exceptions[0]
        print("Test stopped", type(exc).__name__, capture._failure(exc), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
