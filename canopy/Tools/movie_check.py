"""Compare an original Canopy H.264 recording and its scored 4K distribution.

MP4 muxing can rescale the clock. Compare the exact presentation and decode
times as rational numbers, including every random-access marker and payload.
Only an aggregate report is written. Audio is the offline Canopy score.
"""

from __future__ import annotations

import argparse
from fractions import Fraction
import hashlib
from itertools import zip_longest
import json
from pathlib import Path
import statistics

import av


def extract_stills(movie: Path, targets: list[float]):
    """Seek the review points after recording to avoid competing with decoding."""
    with av.open(str(movie)) as clip:
        video = clip.streams.video[0]
        video.codec_context.thread_count = 2
        for i, target in enumerate(targets, 1):
            clip.seek(int(target / video.time_base), stream=video, backward=True)
            for frame in clip.decode(video=0):
                if frame.time >= target:
                    with (movie.parent / f"shot-{i:03d}.png").open("xb") as file:
                        frame.to_image().save(file, format="PNG", compress_level=2)
                    break
            else:
                raise ValueError(f"No recorded image at {target} seconds")


def pictures(stream):
    for packet in stream.container.demux(stream):
        if not packet.size:
            continue
        if packet.pts is None or packet.dts is None or packet.time_base is None:
            raise ValueError("Missing video timestamp")
        yield (
            packet.pts * packet.time_base,
            packet.dts * packet.time_base,
            packet.is_keyframe,
            hashlib.sha256(bytes(packet)).digest(),
        )


def compare(received, published, expected: int) -> dict:
    if type(expected) is not int or expected < 2:
        raise ValueError("Expected a complete video")
    last = None
    gaps = []
    access = 0
    count = 0
    for original, copy in zip_longest(received, published):
        if original != copy:
            raise ValueError(f"Video packet or clock mismatch at frame {count}")
        pts, dts, key, _ = original
        if pts != dts or (last is not None and pts <= last):
            raise ValueError(f"Invalid presentation order at frame {count}")
        if last is None:
            if pts != 0 or not key:
                raise ValueError("The opening frame must be a keyframe at zero")
        else:
            gaps.append(float((pts - last) * 1000))
        access += int(key)
        count += 1
        last = pts
    if count != expected:
        raise ValueError("Recording does not match the receiver's frame count")
    return dict(
        video_frames=count,
        timestamp_inversions=0,
        source_packets_equal=True,
        minimum_gap_ms=min(gaps),
        maximum_gap_ms=max(gaps),
        median_gap_ms=statistics.median(gaps),
        random_access_points=access,
    )


def verify(original: Path, movie: Path) -> dict:
    report = json.loads((original.parent / "report.json").read_bytes())
    if report.get("error") or report["recorded_frames"] != report["decoded_frames"]:
        raise ValueError("Incomplete receiver run")
    with av.open(str(original)) as src, av.open(str(movie)) as dst:
        if len(src.streams.video) != 1 or len(dst.streams.video) != 1:
            raise ValueError("Expected one video stream per file")
        before, after = src.streams.video[0], dst.streams.video[0]
        if any(
            t.codec_context.name != "h264" or (t.width, t.height) != (3840, 2160)
            for t in (before, after)
        ):
            raise ValueError("Expected two UHD H.264 recordings")
        if len(dst.streams.audio) != 1:
            raise ValueError("Missing score")
        sound = dst.streams.audio[0]
        if (
            sound.codec_context.name != "aac"
            or sound.rate != 48000
            or sound.channels != 2
            or sound.duration is None
            or after.duration is None
        ):
            raise ValueError("Expected a 48 kHz stereo score")
        gap = sound.duration * sound.time_base - after.duration * after.time_base
        if abs(gap) > Fraction(1, 10):
            raise ValueError("Audio and video durations differ by over 100 ms")
        info = compare(pictures(before), pictures(after), report["decoded_frames"])
        info["sound_duration_offset_ms"] = round(float(gap * 1000), 4)
    with movie.open("rb") as data:
        info["sha256"] = hashlib.file_digest(data, "sha256").hexdigest()
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("movie", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    output = json.dumps(verify(args.original, args.movie), indent=2)
    if args.out:
        with args.out.open("x", encoding="utf-8") as file:
            file.write(output + "\n")
    print(output)
