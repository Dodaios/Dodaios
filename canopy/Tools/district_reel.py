"""Record a continuous, HUD-free camera run on an isolated QA station.

This drives the native scene through the same validated local controls as
the player. All changes in light, weather, camera and geometry happen in
Unreal. The optional score is rendered separately with Tools/score.mjs.
"""

from __future__ import annotations

import argparse
import asyncio
from builtins import BaseExceptionGroup
import json
from pathlib import Path
import sys

ROOT = Path(__file__).absolute().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools import capture, soak  # noqa: E402
from Tools.movie_check import extract_stills  # noqa: E402
from station.control import parse_command  # noqa: E402

DURATION = 113.5
SHOTS = [
    (0, "time", 16.29),
    (0.01, "view", "home"),
    (0.54, "drift", True),
    (5.9, "drift", False),
    (6, "view", "atrium", False),
    (11.4, "view", "walk"),
    (17.6, "view", "model"),
    (23.5, "view", "plotter"),
    (28.6, "view", "proofing"),
    (33.4, "map", 1),
    (33.8, "time", 16.45),
    (34.12, "view", "map", False),
    (39.0, "view", "ride"),
    (52.4, "view", "home"),
    (56.3, "map", 2),
    (59.2, "view", "ride"),
    (66.6, "view", "map"),
    (73.5, "view", "home"),
    (78.6, "map", 3),
    (79.85, "view", "map", False),
    (84.6, "view", "ride"),
    (96.8, "view", "home"),
    (101.0, "map", 0),
    (102.05, "view", "atrium"),
    (107.2, "view", "home", False),
]
PEEKS = [
    3,
    8.5,
    12.7,
    16.9,
    19.5,
    22.9,
    27.5,
    32.2,
    36.8,
    40.5,
    43.8,
    47,
    50.9,
    54.7,
    57.8,
    60.9,
    64.8,
    68.6,
    72.3,
    77,
    82.7,
    85.8,
    88.4,
    91.8,
    95.2,
    99.6,
    104.9,
    109.8,
    112.3,
]


def schedule():
    events = []
    for stamp, kind, value, *cut in SHOTS:
        events.append(
            (stamp, dict(type=kind, value=value, cut=cut[0] if cut else True))
        )
    for start, length, a, b in [
        (43.0, 6.2, 16.45, 19.76),
        (66.6, 6.75, 5.13, 8.52),
        (87.6, 8.32, 8.52, 16.83),
        (96.8, 4.1, 16.83, 19.53),
    ]:
        for i in range(1, 151):
            q = i / 150
            events.append(
                (
                    start + q * length,
                    dict(type="time", value=a + (b - a) * q * q * (3 - 2 * q)),
                )
            )
    events.sort(key=lambda e: e[0])
    if not all(parse_command(cmd) for _, cmd in events):
        raise ValueError("Invalid camera schedule")
    return events


async def prime(origin, directory):
    """Visit each map in the same game before starting a repeat-visit take."""
    opts = capture.parse(
        [
            "--url",
            origin,
            "--out",
            str(directory),
            "--duration",
            "110",
            "--decoder",
            "cuda",
            "--timeout",
            "180",
            "--stall-timeout",
            "40",
        ]
    )

    async def tour(socket, commands, report, first):
        await asyncio.shield(first)
        async with asyncio.timeout(95):
            for district in (1, 2, 3, 0):
                mark = len(report["stats"])
                count = report["decoded_frames"]
                await socket.send_json(dict(type="map", value=district, cut=True))
                report["commands_sent_s"].append(report["elapsed_s"])
                # Never supersede a slow first load with the next command.
                while True:
                    rows = report["stats"][mark:][-3:]
                    if (
                        len(rows) == 3
                        and all(
                            r.get("ready") and r.get("map") == district for r in rows
                        )
                        and report["decoded_frames"] >= count + 12
                    ):
                        break
                    await asyncio.sleep(0.06)
                await asyncio.sleep(1.25)
        opts.duration = report["elapsed_s"] + 1
        report["duration_s"] = opts.duration

    opts.director = tour
    result = await capture.run(opts)
    with (directory / "prime.json").open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2)
    visits = [row["map"] for row in result["stats"] if row.get("ready")]
    if result.get("error") or set(visits) != {0, 1, 2, 3} or visits[-1] != 0:
        raise ValueError("Incomplete warm-up route")


async def run(args):
    origin = f"http://127.0.0.1:{args.port}"
    await soak.validate(args, origin)
    args.out.mkdir(exist_ok=False, parents=True)
    if args.prime:
        await prime(origin, args.out)
    job = capture.parse(
        [
            "--url",
            origin,
            "--out",
            str(args.out),
            "--duration",
            str(DURATION),
            "--decoder",
            "cuda",
            "--timeout",
            "180",
            "--stall-timeout",
            "40",
            "--copy-stream",
            "--record",
            "districts.mkv",
        ]
    )
    job.commands = schedule()
    # Give local players frequent seek targets without re-encoding the stream.
    job.reel_seek_points = True
    result = await capture.run(job)
    result["synthetic"] = True
    result["repeat_visit"] = args.prime
    with (args.out / "report.json").open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2)
    if result.get("error"):
        raise ValueError(result["error"])
    if result["recorded_frames"] != result["decoded_frames"] or result[
        "frame_size"
    ] != [3840, 2160]:
        raise ValueError("Incomplete recording")
    stats = [r for r in result["stats"] if r.get("ready")]
    if {r["map"] for r in stats if r.get("view") == "ride"} != {1, 2, 3} or stats[-1][
        "map"
    ] != 0:
        raise ValueError("No complete transport sequence")
    if result["inbound_rtp"]["lost"]:
        raise ValueError("The receiver reported missing packets")
    extract_stills(args.out / "districts.mkv", PEEKS)
    print(
        "Recorded",
        result["decoded_frames"],
        "pictures in",
        result["elapsed_s"],
        "seconds",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--prime", action="store_true", help="Record a repeat visit")
    args = parser.parse_args()
    if args.port == 7820 or not 1024 <= args.port <= 65535:
        parser.error("Use a private rehearsal port")
    try:
        asyncio.run(run(args))
    except Exception as exc:
        while isinstance(exc, BaseExceptionGroup):
            exc = exc.exceptions[0]
        print("Reel failed", type(exc).__name__, capture._failure(exc), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
