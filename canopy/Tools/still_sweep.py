"""Acquire and measure four fixed 4K views on an isolated local test station."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

NO_WINDOW_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TOOLS = Path(__file__).absolute().parent


def run_job(tool, arguments, log):
    with log.open("x", encoding="utf-8") as output:
        subprocess.run(
            [sys.executable, "-B", str(TOOLS / (tool + ".py")), *map(str, arguments)],
            cwd=TOOLS.parent,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            timeout=300,
            check=True,
        )


def events(steps):
    data = []
    for t, key, value in steps:
        data.extend(
            ["--send", f"{t}:" + json.dumps(dict(type=key, value=value, cut=True))]
        )
    return data


def available(parent, label, *, existing=False):
    for i in range(1, 100):
        name = label if i == 1 else f"{label}-{i}"
        folder = parent / name
        if not folder.exists() and not (parent / (name + ".log")).exists():
            return folder
        if (
            existing
            and (folder / "report.json").is_file()
            and (folder / "steady.mkv").is_file()
        ):
            try:
                info = json.loads((folder / "report.json").read_bytes())
            except ValueError:
                continue  # Incomplete run, retain it for diagnostics.
            if (
                "error" not in info
                and info["decoded_frames"] == info["recorded_frames"]
                and info["elapsed_s"] >= 12.5
            ):
                return folder
    raise FileExistsError("Use a fresh sweep directory")


def series(port, parent, detail, resume=False, only=None):
    url = f"http://127.0.0.1:{port}"
    result = []
    gallery = [
        ("redwood", 0, "home", 16.21),
        ("circuit", 1, "home", 15.86),
        ("harbor", 2, "home", 16.37),
        ("mesa", 3, "home", 16.19),
    ]
    if detail:
        gallery += [
            ("cabin", 3, "ride", 16.19),
            ("brickwork", 2, "atrium", 17.1),
            ("track", 1, "ride", 21.35),
            ("platform", 0, "walk", 16.51),
            ("glass", 0, "model", 16.21),
            ("paper", 0, "proofing", 16.21),
        ]
    if only:
        names = {name for name, *_ in gallery}
        if not set(only) <= names:
            raise ValueError("Check the requested view names or include --detail")
        gallery = [row for row in gallery if row[0] in only]
    try:
        # Capture first, then run CPU-heavy pixel analysis after the last viewer.
        for name, zone, camera, hour in gallery:
            folder = available(parent, name, existing=resume)
            print(
                "Rechecking" if folder.exists() else "Acquiring",
                folder.name,
                flush=True,
            )
            seq = [
                (0, "pause", True),
                (0.08, "drift", False),
                (0.15, "time", hour),
                (0.25, "map", zone),
                (6.1, "view", camera),
                (6.25, "pause", True),
            ]
            if not folder.exists():
                run_job(
                    "capture",
                    [
                        "--url",
                        url,
                        "--out",
                        folder,
                        "--duration",
                        "12.5",
                        "--timeout",
                        "150",
                        "--stall-timeout",
                        "40",
                        "--record",
                        "steady.mkv",
                        "--shot",
                        "8.7",
                        *events(seq),
                    ],
                    parent / (folder.name + ".log"),
                )
            sample = json.loads((folder / "report.json").read_bytes())
            stats = [r for r in sample["stats"] if (r.get("time_s") or 0.0) > 8.6]
            assert len(stats) > 14
            assert all(
                row["map"] == zone
                and abs(row["time"] - hour) < 0.001
                and row["ready"]
                and row["view"] == camera
                and row["paused"]
                and not row["drift"]
                and not row["cycle"]
                for row in stats
            )
            assert sample["frame_size"] == [3840, 2160]
            assert sample["decoded_frames"] == sample["recorded_frames"]
            assert (
                sample["recorded_frames"] >= 140 and sample["shots"][0]["frame"] >= 120
            )
            result.append(
                dict(
                    name=name,
                    folder=folder.name,
                    zone=zone,
                    camera=camera,
                    hour=hour,
                    renderer_median=round(
                        statistics.median(r["fps"] for r in stats), 3
                    ),
                    received=sample["recorded_frames"],
                    loss=sample["inbound_rtp"]["lost"],
                )
            )
    finally:
        restored = available(parent, "resume")
        run_job(
            "capture",
            [
                "--url",
                url,
                "--out",
                restored,
                "--duration",
                "7",
                "--timeout",
                "150",
                "--stall-timeout",
                "40",
                *events(
                    [
                        (0, "pause", False),
                        (0.02, "time", 16.21),
                        (0.13, "map", 0),
                        (5.8, "view", "home"),
                    ]
                ),
            ],
            parent / (restored.name + ".log"),
        )
    for row in result:
        folder = parent / row["folder"]
        print("Measuring", row["name"], flush=True)
        if not (folder / "temporal" / "report.json").is_file():
            run_job(
                "stability",
                [
                    folder / "steady.mkv",
                    "--out",
                    folder / "temporal",
                    "--start-frame",
                    row["received"] - 132,
                    "--frames",
                    "120",
                ],
                folder / f"stability-{time.time_ns()}.log",
            )
        temporal = json.loads((folder / "temporal" / "report.json").read_bytes())
        assert temporal["frames"] == 120 and temporal["included_pixels"] == 3840 * 2160
        row.update(
            analysed=temporal["frames"],
            step=temporal["step"],
            outlier=temporal["outlier"],
        )
        print(
            row["name"],
            row["outlier"]["spike_frames"],
            round(row["outlier"]["p95_mean"], 5),
            flush=True,
        )
        (parent / "index.json").write_text(
            json.dumps(result, indent=2), encoding="utf-8"
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--detail", action="store_true")
    parser.add_argument("--only", nargs="+", help="Repeat one or more named views")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Revalidate complete recordings in the same QA run",
    )
    args = parser.parse_args()
    if args.port == 7820 or not 1024 <= args.port <= 65535:
        parser.error("Use a separate test port with synthetic data.")
    before = time.monotonic()
    args.out.mkdir(exist_ok=args.resume, parents=True)
    checks = series(args.port, args.out.absolute(), args.detail, args.resume, args.only)
    print(
        "Completed",
        len(checks),
        "shots in",
        round(time.monotonic() - before, 1),
        "seconds",
    )


if __name__ == "__main__":
    main()
