"""Measure paused scene variation before H.264 compression on a QA viewport.

Use an isolated temporary staging instance with its own rehearsal profile.
The live station cannot participate. A sample is accepted only while the
renderer reports the expected camera, time, map and a constant scene clock.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import re
import statistics
import sys
import time

import aiohttp
import numpy as np
from PIL import Image

ROOT = Path(__file__).absolute().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools import capture, soak, stability  # noqa: E402
from station.photos import _COOLDOWN  # noqa: E402

VIEWS = [
    ("redwood", 0, "home", 16.21),
    ("estuary", 0, "grove", 16.21),
    ("rail", 0, "tram", 15.9),
    ("river", 0, "ferry", 16.37),
    ("platform", 0, "walk", 16.51),
    ("glass", 0, "model", 16.21),
    ("paper", 0, "proofing", 16.21),
    ("brickwork", 2, "atrium", 17.1),
    ("cabin", 3, "ride", 16.19),
    ("track", 1, "ride", 21.35),
]
COUNT = 7
UHD = (3840, 2160)


def spatial_outliers(counts, strongest, threshold):
    """Localize repeat changes separately from isolated edge samples."""
    h, w = counts.shape
    step = 24
    if h % step or w % step:
        raise ValueError("The tile size must divide the viewport")
    repeated = counts >= 3
    cells = repeated.reshape(h // step, step, w // step, step).sum(axis=(1, 3))
    row, col = np.unravel_index(cells.argmax(), cells.shape)
    y, x = np.unravel_index(strongest.argmax(), strongest.shape)
    return {
        "threshold": threshold,
        "min_occurrences": 3,
        "repeated_pixels": int(repeated.sum()),
        "repeated_above_32": int((repeated & (strongest >= 32)).sum()),
        "tile": step,
        "densest_xy": [int(col * step), int(row * step)],
        "densest_count": int(cells.max()),
        "peak_xy": [int(x), int(y)],
        "peak_value": int(strongest.max()),
    }


def analyze(paths):
    if len(paths) != COUNT:
        raise ValueError("Incomplete series")
    clocked, previous = None, None
    samples = []
    pixels = UHD[0] * UHD[1]
    threshold = 8
    counts = np.zeros(UHD[::-1], dtype=np.uint8)
    strongest = np.zeros_like(counts)
    for number, path in enumerate(paths):
        with Image.open(path) as file:
            if file.format != "PNG" or file.size != UHD:
                raise ValueError("Expected a UHD viewport PNG")
            picture = np.asarray(file.convert("RGB"))
        info = {"frame": number}
        if clocked is not None:
            info["step"] = stability._sample(
                stability._change(clocked, picture), None, pixels, threshold
            )
        if previous is not None:
            variation = stability._change(previous, clocked, picture)
            counts += variation >= threshold
            np.maximum(strongest, variation, out=strongest)
            # Label this centered measurement with the center frame index.
            samples[-1]["outlier"] = stability._sample(
                variation, None, pixels, threshold
            )
        samples.append(info)
        previous, clocked = clocked, picture
    report = {
        label: stability._summary(samples, label, threshold, pixels)
        for label in ("step", "outlier")
    }
    report["spatial"] = spatial_outliers(counts, strongest, threshold)
    return report


def matches(row, zone, view, hour):
    return (
        row.get("ready")
        and row.get("paused")
        and not row.get("cycle")
        and not row.get("drift")
        and row.get("map") == zone
        and row.get("view") == view
        and abs(row.get("time", -1) - hour) < 0.001
        and row.get("frame") is not None
        and row.get("scene") is not None
    )


async def validate(client, origin, profile):
    marker = (profile / "studio-qa").read_text(encoding="ascii")
    if not re.fullmatch("[a-f0-9]{32}", marker):
        raise ValueError("Missing validation marker")
    async with client.get(origin + "/session", allow_redirects=False) as response:
        state = await response.json()
    required = ("staging", "installed", "nativePhoto")
    if (
        state.get("app") != "dodaios-canopy"
        or state.get("quality") != "4k"
        or not all(state.get(key) for key in required)
        or state.get("phase_game") != "idle"
    ):
        raise ValueError("Use an idle 4K staging station")
    expected = {
        hashlib.sha256(("canopy/thread/" + marker + str(n)).encode()).hexdigest()
        for n in range(24)
    }
    async with client.ws_connect(
        origin + "/control", origin=origin, params={"token": state["token"]}
    ) as ws:
        async with asyncio.timeout(16):
            while True:
                data = await ws.receive_json()
                if data.get("type") == "frame":
                    if {a.get("thread") for a in data["agents"] if a} != expected:
                        raise ValueError("Expected the rehearsal roster")
                    return {"Origin": origin, "X-Canopy-Session": state["token"]}


async def run(args):
    base = soak.temporary(args.base)
    profile = soak.temporary(args.profile)
    origin = f"http://127.0.0.1:{args.port}"
    views = [view for view in VIEWS if not args.views or view[0] in args.views]
    soak.check_live()
    args.out.mkdir(exist_ok=False, parents=True)
    records = []
    opts = capture.parse(
        [
            "--url",
            origin,
            "--out",
            str(args.out),
            "--decoder",
            "cuda",
            "--duration",
            "620",
            "--timeout",
            "180",
            "--stall-timeout",
            "40",
        ]
    )

    async with aiohttp.ClientSession(
        trust_env=False,
        cookie_jar=aiohttp.DummyCookieJar(),
        timeout=aiohttp.ClientTimeout(total=25),
    ) as client:
        headers = await validate(client, origin, profile)

        async def sample(socket, commands, report, first):
            await asyncio.shield(first)

            async def command(kind, value):
                await socket.send_json({"type": kind, "value": value, "cut": True})
                report["commands_sent_s"].append(report["elapsed_s"])

            await command("drift", False)
            await command("pause", True)
            for title, zone, view, hour in views:
                soak.check_live()
                marker = len(report["stats"])
                await command("map", zone)
                async with asyncio.timeout(50):
                    while not any(
                        r.get("map") == zone and r.get("ready")
                        for r in report["stats"][marker:]
                    ):
                        await asyncio.sleep(0.075)
                mark = len(report["stats"])
                await command("time", hour)
                await command("view", view)
                await command("pause", True)
                async with asyncio.timeout(20):
                    while True:
                        rows = report["stats"][mark:][-3:]
                        if len(rows) == 3 and all(
                            matches(r, zone, view, hour) for r in rows
                        ):
                            break
                        await asyncio.sleep(0.055)
                await asyncio.sleep(3.0)
                offset = len(report["stats"]) - 1
                names, waits = [], []
                start = 0.0
                for _ in range(COUNT):
                    # The station starts its cooldown when it handles the
                    # request. A delayed packet can arrive just inside it.
                    # Never retry accepted or ambiguous camera exposures.
                    for attempt in range(2):
                        await asyncio.sleep(
                            max(0, start + _COOLDOWN + 0.25 - time.monotonic())
                        )
                        soak.check_live()
                        start = time.monotonic()
                        async with client.post(
                            origin + "/photo", headers=headers, allow_redirects=False
                        ) as response:
                            if response.status == 429 and attempt == 0:
                                start = time.monotonic()
                                continue
                            if response.status != 200:
                                raise ValueError(
                                    f"Native export HTTP {response.status}"
                                )
                            payload = await response.json()
                            break
                    waits.append(round(time.monotonic() - start, 4))
                    name = payload["name"]
                    if (
                        not re.fullmatch(r"Canopy-[0-9-]+(?: \([0-9]+\))?\.png", name)
                        or name in names
                    ):
                        raise ValueError("Unexpected export identifier")
                    names.append(name)
                rows = report["stats"][offset:]
                if (
                    len(rows) < 14
                    or any(not matches(r, zone, view, hour) for r in rows)
                    or len({r["scene"] for r in rows}) != 1
                    or rows[-1]["frame"] <= rows[0]["frame"]
                ):
                    raise ValueError(
                        "Camera or simulation moved during exposure sequence"
                    )
                records.append(
                    dict(
                        name=title,
                        district=zone,
                        camera=view,
                        hour=hour,
                        elapsed_frames=rows[-1]["frame"] - rows[0]["frame"],
                        requests_s=waits,
                        photos=names,
                    )
                )
                print(
                    "Captured",
                    title,
                    "median seconds",
                    statistics.median(waits),
                    flush=True,
                )
            await command("pause", False)
            opts.duration = report["elapsed_s"] + 1
            report["duration_s"] = opts.duration

        opts.director = sample
        result = await capture.run(opts)
    if result.get("error") or len(records) != len(views):
        raise ValueError("Incomplete camera run")
    with (args.out / "series.json").open("x", encoding="utf-8") as file:
        json.dump(records, file, indent=2)
    for record in records:
        paths = [base / "Proofs" / name for name in record.pop("photos")]
        metrics = analyze(paths)
        record.update(metrics)
        print(
            "Measured",
            record["name"],
            metrics["outlier"]["spike_frames"],
            "peak affected %",
            round(metrics["outlier"]["peak_coverage"] * 100, 5),
            flush=True,
        )
    summary = dict(
        schema=1,
        synthetic=True,
        frame_size=UHD,
        frames_per_view=COUNT,
        full_route=views == VIEWS,
        threshold=8,
        native=True,
        views=records,
    )
    with (args.out / "summary.json").open("x", encoding="utf-8") as file:
        json.dump(summary, file, indent=2, allow_nan=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--views", nargs="+", choices=[view[0] for view in VIEWS])
    parser.add_argument("--port", required=True, type=int)
    for path in ("base", "out", "profile"):
        parser.add_argument("--" + path, required=True, type=Path)
    cfg = parser.parse_args()
    if not 1024 <= cfg.port <= 65535 or cfg.port == 7820:
        parser.error("Use a separate test port")
    try:
        asyncio.run(run(cfg))
    except Exception as exc:
        print(
            "Native check stopped",
            type(exc).__name__,
            capture._failure(exc),
            flush=True,
        )
        raise SystemExit(1) from None
