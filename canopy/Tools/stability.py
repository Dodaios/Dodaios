"""Measure temporal changes in a still-camera recording using PyAV, NumPy and Pillow.

Example:
    python Tools/stability.py clip.mkv --out check --roi 64,80,900,520 --exclude motion.png

Capture at native resolution after warm-up, lock exposure, and exclude animated
regions. Use identical rendering and encoding settings for comparisons. For a
portion of the clip use --start-frame and --frames. Frame indices start at zero.

Each step measures the largest absolute RGB channel change since the preceding
frame. The outlier metric measures how far a center frame's channel lies outside
the closed interval between its neighbors, then takes the maximum over channels.
A one-frame flash registers on both metrics. A steady ramp registers only on
step. The first and last frame have no centered outlier measurement. RGB values
are 8-bit decoded code values, not linear luminance or HDR measurements.

The JSON report includes spatial p95 values, the temporal p95 of frame means,
threshold coverage and unusual frame indices. Two grayscale PNG maps show the
mean and peak outlier per included pixel in the ROI at the specified gain. Both
maps use zero for excluded pixels. Masks are full-frame grayscale images. White
includes a pixel for --mask and excludes it for --exclude (cutoff 128).

The measurements can locate flicker in a controlled shot. They cannot separate
camera motion, intentional animation, lighting changes, compression artifacts
and rendering defects. They do not measure render time, input latency, motion
ghosting or perceptual quality. A successful run only means the analysis ran
and any user-specified limits were met. No default visual quality gate applies.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import av
import numpy as np
from PIL import Image

_LEVELS = np.arange(256, dtype=np.int64)


def _roi(value: str) -> tuple[int, int, int, int]:
    try:
        x, y, width, height = (int(s) for s in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected x,y,width,height") from exc
    if min(x, y) < 0 or min(width, height) <= 0:
        raise argparse.ArgumentTypeError("invalid ROI origin or dimensions")
    return x, y, width, height


def _selection(size, roi, includes, excludes):
    width, height = size
    x, y, w, h = roi or (0, 0, width, height)
    if x + w > width or y + h > height:
        raise ValueError("ROI extends beyond the source frame")
    area = np.s_[y : y + h, x : x + w]
    mask = np.ones((h, w), dtype=bool)
    for paths, keep_white in ((includes, True), (excludes, False)):
        for path in paths:
            with Image.open(path) as image:
                if image.size != size:
                    raise ValueError("mask dimensions must match the full source frame")
                white = np.asarray(image.convert("L"))[area] >= 128
                mask &= white if keep_white else ~white
    count = int(mask.sum())
    if not count:
        raise ValueError("the selection excludes every pixel")
    return area, mask if count != w * h else None, (x, y, w, h), count


def _change(previous, current, following=None):
    """Stream through the channels. Keep only the largest deviation per pixel."""
    result = np.zeros(current.shape[:2], dtype=np.uint8)
    for channel in range(3):
        a = previous[..., channel]
        b = current[..., channel]
        if following is None:
            compare = a
        else:
            c = following[..., channel]
            compare = np.clip(b, np.minimum(a, c), np.maximum(a, c))
        delta = np.subtract(b, compare, dtype=np.int16)
        np.abs(delta, out=delta)
        np.maximum(result, delta, out=result, casting="unsafe")  # Always in 0..255.
    return result


def _sample(values, mask, count, threshold):
    if mask is not None:
        values[~mask] = 0
    hist = np.bincount(values.ravel(), minlength=256)
    hist[0] -= values.size - count
    rank = (count * 95 + 99) // 100
    return {
        "mean": float(hist @ _LEVELS) / count,
        "spatial_p95": int(np.searchsorted(hist.cumsum(), rank)),
        "peak": int(np.flatnonzero(hist)[-1]),
        "coverage": int(hist[threshold:].sum()) / count,
    }


def _summary(samples, name, threshold, pixels):
    rows = [(s["frame"], s[name]) for s in samples if name in s]
    means = np.array([s["mean"] for _, s in rows])
    median = float(np.median(means))
    mad = float(np.median(np.abs(means - median)))
    limit = median + max(1.0 / pixels, 6 * 1.4826 * mad)
    # A robust baseline needs more than a handful of samples. A single high
    # pixel on an otherwise perfectly still shot must remain detectable.
    spikes = (
        None
        if len(rows) < 5
        else [
            frame
            for frame, values in rows
            if values["mean"] > limit and values["peak"] >= threshold
        ]
    )
    peak_index = int(np.argmax(means))
    return {
        "samples": len(rows),
        "mean": float(means.mean()),
        "median_mean": median,
        "p95_mean": float(np.percentile(means, 95, method="inverted_cdf")),
        "p95_spatial_p95": int(
            np.percentile(
                [s["spatial_p95"] for _, s in rows], 95, method="inverted_cdf"
            )
        ),
        "peak_mean": float(means[peak_index]),
        "peak_mean_frame": rows[peak_index][0],
        "peak_pixel": max(s["peak"] for _, s in rows),
        "peak_coverage": max(s["coverage"] for _, s in rows),
        "spike_mean_limit": limit,
        "spike_frames": spikes,
    }


def _measure(container, args):
    if not container.streams.video:
        raise ValueError("recording has no video stream")
    previous = current = None
    samples = []
    for index, frame in enumerate(container.decode(video=0)):
        if index < args.start_frame:
            continue
        if not samples:
            size = frame.width, frame.height
            area, mask, roi, count = _selection(size, args.roi, args.mask, args.exclude)
            shape = (roi[3], roi[2])
            total = np.zeros(shape, dtype=np.float64)
            peak = np.zeros(shape, dtype=np.uint8)
        if (frame.width, frame.height) != size:
            raise ValueError("frame dimensions changed during the recording")
        following = frame.to_ndarray(format="rgb24")[area]
        sample = {"frame": index, "time_s": frame.time}
        if current is not None:
            step = _change(current, following)
            sample["step"] = _sample(step, mask, count, args.pixel_threshold)
        if previous is not None:
            outlier = _change(previous, current, following)
            samples[-1]["outlier"] = _sample(outlier, mask, count, args.pixel_threshold)
            total += outlier
            np.maximum(peak, outlier, out=peak)
        samples.append(sample)
        previous, current = current, following
        if args.frames is not None and len(samples) >= args.frames:
            break

    if len(samples) < 3:
        raise ValueError(
            "at least three decoded frames are required in the selected range"
        )
    report = {
        "schema": 1,
        "frame_size": size,
        "frames": len(samples),
        "roi": roi,
        "included_pixels": count,
        "pixel_threshold": args.pixel_threshold,
        "map_gain": args.map_gain,
        "units": "Decoded 8-bit RGB levels. Coverage is the fraction at or above pixel_threshold.",
        "percentiles": "Nearest rank. p95_mean is temporal, spatial_p95 is per frame.",
        "spike_rule": (
            "Frame mean > median + max(1/pixels, 6 * 1.4826 * MAD) and peak >= pixel_threshold. "
            "Null if fewer than five samples."
        ),
        "step": _summary(samples, "step", args.pixel_threshold, count),
        "outlier": _summary(samples, "outlier", args.pixel_threshold, count),
        "samples": samples,
    }
    return report, total / (len(samples) - 2), peak


def _save_map(path, values, gain):
    image = np.rint(np.clip(values.astype(np.float64) * gain, 0, 255)).astype(np.uint8)
    Image.fromarray(image).save(path)


def _parse(argv):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("video", type=Path, help="Local recording to decode")
    parser.add_argument(
        "--out", type=Path, help="Output directory (default: VIDEO.stability)"
    )
    parser.add_argument(
        "--roi", type=_roi, metavar="X,Y,W,H", help="Rectangle in source pixels"
    )
    parser.add_argument(
        "--mask",
        type=Path,
        action="append",
        default=[],
        help="Keep white pixels (repeatable)",
    )
    parser.add_argument(
        "--exclude",
        type=Path,
        action="append",
        default=[],
        help="Exclude white pixels (repeatable)",
    )
    parser.add_argument(
        "--start-frame",
        type=int,
        default=0,
        help="First frame after warm-up (zero-based)",
    )
    parser.add_argument(
        "--frames", type=int, help="Maximum number of frames to measure"
    )
    parser.add_argument(
        "--pixel-threshold",
        type=int,
        default=8,
        help="Coverage and spike threshold (default 8)",
    )
    parser.add_argument(
        "--map-gain",
        type=float,
        default=1.0,
        help="Display gain for PNGs only (default 1)",
    )
    parser.add_argument(
        "--max-p95",
        type=float,
        help="Fail if the outlier temporal p95 of means exceeds this level",
    )
    parser.add_argument(
        "--max-coverage",
        type=float,
        help="Fail if peak outlier coverage exceeds this fraction",
    )
    args = parser.parse_args(argv)
    if args.start_frame < 0 or (args.frames is not None and args.frames < 3):
        parser.error("--start-frame must be nonnegative and --frames at least 3")
    if not 1 <= args.pixel_threshold <= 255 or not 0 < args.map_gain <= 65535:
        parser.error("--pixel-threshold must be in 1..255 and --map-gain in (0,65535]")
    if args.max_p95 is not None and not 0 <= args.max_p95 <= 255:
        parser.error("--max-p95 must be in 0..255")
    if args.max_coverage is not None and not 0 <= args.max_coverage <= 1:
        parser.error("--max-coverage must be a fraction in 0..1")
    return args


def main(argv=None):
    args = _parse(argv)
    out = args.out or args.video.with_name(args.video.name + ".stability")
    try:
        if not args.video.is_file():
            raise ValueError("a local video file is required")
        with (
            args.video.open("rb") as source,
            av.open(source, options={"protocol_whitelist": "file,pipe"}) as container,
        ):
            report, mean, peak = _measure(container, args)
        limits = {"p95_mean": args.max_p95, "peak_coverage": args.max_coverage}
        report["limits"] = {
            name: value for name, value in limits.items() if value is not None
        }
        report["exceeded"] = [
            name
            for name, limit in report["limits"].items()
            if report["outlier"][name] > limit
        ]
        out.mkdir(exist_ok=True, parents=True)
        _save_map(out / "outlier-mean.png", mean, args.map_gain)
        _save_map(out / "outlier-peak.png", peak, args.map_gain)
        (out / "report.json").write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        print(
            json.dumps(
                {key: value for key, value in report.items() if key != "samples"},
                indent=2,
            )
        )
        return 1 if report["exceeded"] else 0
    except (av.error.FFmpegError, OSError, ValueError) as exc:
        print(f"Analysis unavailable: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
