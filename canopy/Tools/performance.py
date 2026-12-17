"""Summarize numeric QA evidence from a Canopy Pixel Streaming receiver.

Example:
    python -B Tools/performance.py report.json --out run-summary.json

The elapsed time starts at the first decoded video frame. Only aggregate
metrics are emitted. Startup, renderer timings, network losses and receiver
clock evolution are separate measurements. Renderer samples are smoothed
Unreal values received every ~110 ms, so they cannot measure per-frame lows.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import statistics

VIEWS = frozenset(
    """
    home map ride walk studio atrium print line gallery garden library model
    review history edition plotter proofing nozzle seat face code hands free team
    trio files tools bay0 bay1 bay2 output tram ferry neighbors grove
""".split()
)
NUMBERS = ("fps", "ms", "game_ms", "render_ms", "gpu_ms", "load")


def finite(x):
    return type(x) in (float, int) and math.isfinite(x) and abs(x) < 1e15


def dist(rows):
    if not rows:
        return None
    samples = sorted(rows)

    def pct(fraction):
        return round(samples[math.ceil(len(samples) * fraction) - 1], 3)

    return {
        "n": len(rows),
        "p05": pct(0.05),
        "median": round(statistics.median(samples), 3),
        "p95": pct(0.95),
        "max": round(samples[-1], 3),
    }


def measurements(rows):
    return {
        k: dist([r[k] for r in rows if finite(r.get(k)) and r[k] > 0])
        for k in NUMBERS
        if any(finite(r.get(k)) and r[k] > 0 for r in rows)
    }


def subset(source, fields):
    source = source if isinstance(source, dict) else {}
    return {k: source[k] for k in fields if finite(source.get(k))}


def summarize(data):
    if data.get("error"):
        raise ValueError("A failed test cannot be published as a performance result")
    if (
        data.get("codec") != "H264"
        or not data.get("webrtc", {}).get("state") == "connected"
        or not finite(data.get("elapsed_s"))
        or data["elapsed_s"] <= 0
        or not finite(data.get("decoded_frames"))
        or data["decoded_frames"] < 2
    ):
        raise ValueError("Expected a complete video receiver report")
    if data.get("recorded_frames", 0) not in (0, data["decoded_frames"]):
        raise ValueError("Incomplete recording")
    if data.get("decoder") == "cuda" and not data.get("decoder_engaged"):
        raise ValueError("Requested hardware decoding was not engaged")
    dim = data["frame_size"]
    if (
        not isinstance(dim, list)
        or len(dim) != 2
        or not all(type(d) is int and 0 < d <= 8192 for d in dim)
    ):
        raise ValueError("Invalid image size")
    views = defaultdict(list)
    targets = defaultdict(list)
    for row in data["stats"]:
        if (
            row.get("ready") is not True
            or not finite(row.get("time_s"))
            or row["time_s"] < 1
            or row.get("view") not in VIEWS
            or type(row.get("map")) is not int
            or row["map"] not in range(4)
        ):
            continue
        limit = row.get("target", 0)
        if type(limit) is not int or limit not in (0, 12, 30, 60):
            continue
        targets[limit].append(row)
        views[(row["map"], row["view"], limit)].append(row)
    if not views:
        raise ValueError("Missing world telemetry")
    return {
        "schema": 1,
        "size": dim,
        "codec": "H264",
        "receiver": data["decoder"]
        if data.get("decoder") in ("cuda", "default")
        else "default",
        "delivery": subset(
            data,
            (
                "first_frame_s",
                "elapsed_s",
                "decoded_frames",
                "received_units",
                "output_pictures",
                "empty_decodes",
                "recorded_frames",
                "decoded_fps",
                "media_fps",
            ),
        ),
        "interval_ms": subset(data.get("interval_ms"), ("median", "p95", "max")),
        "clock_difference_ms": subset(data.get("receiver_clock_ms"), ("end", "max")),
        "inbound_rtp": subset(
            data.get("inbound_rtp"), ("lost", "packets", "jitter_ms")
        ),
        "transport": subset(data.get("transport"), ("mbit_s", "bytes_received")),
        "samples_by_limit": {
            str(limit or "unspecified"): measurements(rows)
            for limit, rows in sorted(targets.items())
        },
        "views": [
            dict(map=k[0], view=k[1], limit=k[2], **measurements(rows))
            for k, rows in sorted(views.items())
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    summary = summarize(json.loads(args.report.read_bytes()))
    text = json.dumps(summary, indent=2, allow_nan=False)
    if args.out:
        with args.out.open("x", encoding="utf-8") as file:
            file.write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
