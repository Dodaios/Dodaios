"""Exercise the camera, frame export, and handoff views on an isolated local test station."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import hashlib
import json
import logging
from pathlib import Path
import sys
import tempfile
import time

import aiohttp
from PIL import Image, ImageStat

ROOT = Path(__file__).absolute().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools import capture  # noqa: E402

STOPS = [
    (0.0, "view", "home"),
    (3.4, "seat", 0),
    (6.2, "code", 0),
    (8.0, "seat", 0),
    (9.15, "code", 0),
    (10.3, "zoom", 0.25),
    (11.65, "zoom", -0.25),
    (12.8, "seat", 22),
    (16.6, "seat", 2),
    (19.9, "view", "atrium"),
    (22.5, "view", "proofing"),
    (25.3, "view", "plotter"),
    (28.6, "view", "model"),
    (32.6, "view", "walk"),
    (37.1, "view", "home"),
    (41.8, "view", "map"),
    (44.0, "map", 2),
    (49.1, "time", 22.6),
    (49.6, "view", "ride"),
    (58.8, "map", 3),
    (60.1, "view", "ride"),
    (67.2, "map", 1),
    (71.0, "view", "ride"),
    (78.4, "map", 0),
    (81.7, "time", 16.21),
    (83.1, "view", "home"),
]
PEEKS = [
    2.8,
    3.8,
    4.2,
    4.6,
    5.3,
    6.38,
    6.49,
    6.6,
    6.71,
    6.82,
    6.93,
    7.8,
    8.19,
    8.38,
    8.55,
    8.68,
    9.91,
    11.12,
    12.4,
    13.2,
    13.5,
    13.8,
    14.4,
    15.2,
    17.1,
    17.35,
    17.6,
    18.3,
    20.7,
    21.8,
    23.1,
    24.6,
    26.6,
    27.8,
    29.3,
    31.0,
    32.65,
    32.8,
    32.95,
    33.1,
    33.2,
    33.35,
    33.5,
    33.65,
    33.8,
    34.0,
    36.3,
    37.9,
    39.0,
    40.1,
    43.3,
    48.0,
    52.8,
    56.9,
    63.4,
    66.1,
    75.2,
    85.6,
]


def validate(path, expected):
    with Image.open(path) as image:
        if image.format != "PNG" or image.size != expected:
            raise ValueError("Unexpected photo resolution")
        grey = image.convert("L")
        light = ImageStat.Stat(grey)
        if light.stddev[0] < 8:
            raise ValueError("No visible subject in export")
        return {
            "name": path.name,
            "size": list(image.size),
            "luma": round(light.mean[0], 2),
            "contrast": round(light.stddev[0], 2),
            "bytes": path.stat().st_size,
        }


async def run(port, profile, base, out):
    origin = f"http://127.0.0.1:{port}"
    marker = (profile / "studio-qa").read_text(encoding="ascii")
    assert len(marker) == 32
    chosen = hashlib.sha256(("canopy/thread/" + marker + "0").encode()).hexdigest()
    async with aiohttp.ClientSession(
        trust_env=False, cookie_jar=aiohttp.DummyCookieJar()
    ) as client:
        config = await (
            await client.get(origin + "/session", allow_redirects=False)
        ).json()
        if not (
            config.get("staging")
            and config.get("installed")
            and config.get("nativePhoto")
        ):
            raise ValueError(
                "Only a local staging renderer with native photo support may run this test"
            )
        async with client.ws_connect(
            origin + "/control", origin=origin, params={"token": config["token"]}
        ) as ws:
            async with asyncio.timeout(12):
                initial = await ws.receive_json()
                while initial.get("type") != "frame":
                    initial = await ws.receive_json()
            if (initial["agents"][0] or {}).get("thread") != chosen:
                raise ValueError("Use the designated rehearsal database")
            await ws.send_json({"type": "lang", "value": "de"})
        args = capture.parse(
            [
                "--url",
                origin,
                "--out",
                str(out),
                "--duration",
                "87",
                "--timeout",
                "150",
                "--stall-timeout",
                "40",
                "--shot",
                *map(str, PEEKS),
            ]
        )
        args.commands = [
            (at, dict(type=op, value=value, cut=False)) for at, op, value in STOPS
        ]
        out.mkdir(exist_ok=False, parents=True)
        report = {
            "schema": 1,
            "codec": "H264",
            "decoded_frames": 0,
            "elapsed_s": 0.0,
            "duration_s": args.duration,
            "shots": [],
            "stats": [],
            "commands_sent_s": [],
            "photos": [],
        }

        # Keep the scene running. Only the test camera's itinerary waits for
        # native exports. The real arrival times and frame intervals are intact.
        hold = None
        offset = 0.0

        def timeline(elapsed):
            return hold if hold is not None else elapsed - offset

        async def pictures(socket, commands, report, first):
            nonlocal hold, offset
            start = await asyncio.shield(first)
            requests = [
                (2.0, 0, "home"),
                (7.35, 0, "code"),
                (15.9, 0, "seat"),
                (24.2, 0, "proofing"),
                (27.35, 0, "plotter"),
                (31.5, 0, "model"),
                (47.6, 2, "home"),
                (54.2, 2, "ride"),
                (64.7, 3, "ride"),
                (75.8, 1, "ride"),
                (85.1, 0, "home"),
            ]
            schedule = commands + [(t, (zone, camera)) for t, zone, camera in requests]
            for t, event in sorted(schedule, key=lambda step: step[0]):
                await asyncio.sleep(max(0.0, start + t + offset - time.perf_counter()))
                if isinstance(event, dict):
                    await socket.send_json(event)
                    report["commands_sent_s"].append(
                        round(time.perf_counter() - start, 4)
                    )
                    continue
                hold = t
                zone, camera = event
                async with asyncio.timeout(12):
                    while True:
                        frame = report["stats"][-1] if report["stats"] else {}
                        if (
                            frame.get("ready")
                            and (frame.get("time_s") or 0) >= t + offset - 0.25
                            and frame.get("map") == zone
                            and frame.get("view") == camera
                        ):
                            break
                        await asyncio.sleep(0.035)
                headers = {"Origin": origin, "X-Canopy-Session": config["token"]}
                before = time.perf_counter()
                async with client.post(
                    origin + "/photo", headers=headers, allow_redirects=False
                ) as response:
                    packet = await response.json()
                    if response.status != 200:
                        print(
                            "Photo response",
                            response.status,
                            packet.get("error", "unavailable"),
                            flush=True,
                        )
                        raise ValueError("The native export could not be saved")
                name = packet["name"]
                assert (
                    Path(name).name == name
                    and name.startswith("Canopy-")
                    and name.endswith(".png")
                )
                completed = time.perf_counter()
                result = dict(
                    name=name,
                    at=t,
                    requested_s=round(before - start, 4),
                    camera=camera,
                    district=zone,
                    latency=round(completed - before, 3),
                )
                report["photos"].append(result)
                offset = completed - start - t
                hold = None
                print("Photo", t, name, result["latency"], flush=True)

        args.timeline = timeline
        args.director = pictures
        try:
            async with asyncio.timeout(420):
                await capture.capture(args, report)
            for photo in report["photos"]:
                dest = base / "Proofs" / photo["name"]
                photo.update(
                    await asyncio.to_thread(validate, dest, tuple(report["frame_size"]))
                )
            report["camera_hold_s"] = round(offset, 3)
        finally:
            (out / "report.json").write_text(
                json.dumps(report, indent=2), encoding="utf-8"
            )
        assert len(report["photos"]) == 11 and len(report["shots"]) == len(PEEKS)
        seen = Counter(r.get("map") for r in report["stats"] if r.get("ready"))
        assert set(seen) == {0, 1, 2, 3}
        print(
            "Verified",
            report["decoded_frames"],
            "frames",
            report.get("decoded_fps"),
            "fps over",
            len(seen),
            "districts",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    for option in ("base", "out", "profile"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    scratch = Path(tempfile.gettempdir()).resolve()
    for path in (args.base, args.out, args.profile):
        if not path.resolve().is_relative_to(scratch) or path.resolve() == scratch:
            parser.error("Use a subdirectory of the temporary directory")
    if args.port == 7820 or not 1024 <= args.port <= 65535:
        parser.error("Use a private test port")
    for name in ("aioice", "aiortc"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    try:
        asyncio.run(run(args.port, args.profile, args.base, args.out))
    except Exception as exc:
        print("Gallery test failed", type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
