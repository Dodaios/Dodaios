"""Broadcast 1080p/60fps Master Compositor & Audio Mixer for the Dodaios Demo Video.

Composes all 24 scenes (scene_01 through scene_24) from live UI captures
(/tmp/dodaios-video-build/clips/ui/) and deterministic 60fps motion graphics /
alpha overlays (/tmp/dodaios-video-build/clips/motion/,
/tmp/dodaios-video-build/overlays/) in exact 60.000 fps frame sync with
measured voiceover WAV durations in ``video-demo/audio-manifest.json``.

Key visual & technical invariants:
- Single-pass FFmpeg ``filter_complex`` compositing per scene in full RGB space
  converting once to ITU-R BT.709 TV-range ``yuv420p`` (zero multi-generation
  re-encodes and zero BT.601 color shift)
- Instant 0ms hard cuts across all 24 scenes (zero xfade/slideup wipes)
- Exact 16:9 cutouts with zero letterboxing:
  - ``scene_03`` pillars: 1696x954 at (112, 102) under static RGBA PNG masks
  - ``scene_18``–``scene_20`` TourCards: 1312x738 at (36, 172) under qtrle ARGB
- Broadcast audio mastering: continuous underscore bed, FFmpeg
  ``sidechaincompress`` ducking, chapter-boundary swells, sample-accurate SFX,
  and two-pass ``loudnorm=I=-14:TP=-1.5:LRA=7`` + true-peak ceiling limiter
- Reproducible 1080p/30fps preview MP4 (< 18.5 MB) and flat #0A0A0A ``poster.jpg``
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import math
import os
import re
import subprocess
import sys
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

WORKTREE_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = Path(__file__).resolve().parent
for _path in (str(WORKTREE_ROOT), str(SCRIPTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from capture_ui_clips import (  # noqa: E402
    CHAPTER_BREATHERS_S,
    DEFAULT_AUDIO_MANIFEST,
    DEFAULT_BUILD_ROOT,
    DEFAULT_FPS,
    DEFAULT_STORYBOARD,
    load_json_optional,
    parse_storyboard_durations,
    resolve_factory_verdict,
    resolve_route_report,
)
from render_motion_clips import TOUR_CARD_TIMING  # noqa: E402

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

logging.basicConfig(level=logging.INFO, format="[assemble] %(message)s")
log = logging.getLogger("assemble_video")

CANVAS_W = 1920
CANVAS_H = 1080
SAMPLE_RATE = 48000

DEFAULT_AUDIO_DIR = DEFAULT_BUILD_ROOT / "audio"
DEFAULT_UI_DIR = DEFAULT_BUILD_ROOT / "clips" / "ui"
DEFAULT_MOTION_DIR = DEFAULT_BUILD_ROOT / "clips" / "motion"
DEFAULT_OVERLAY_DIR = DEFAULT_BUILD_ROOT / "overlays"
DEFAULT_ASSEMBLY_DIR = DEFAULT_BUILD_ROOT / "assembly"
DEFAULT_PREVIEW_DIR = DEFAULT_BUILD_ROOT / "previews"
DEFAULT_TIMELINE_OUT = DEFAULT_BUILD_ROOT / "timeline-plan.json"
DEFAULT_OUTPUT_MP4 = WORKTREE_ROOT / "video-demo" / "output" / "dodaios-official-demo.mp4"
DEFAULT_PREVIEW_MP4 = WORKTREE_ROOT / "video-demo" / "output" / "dodaios-official-demo-preview.mp4"
DEFAULT_POSTER_JPG = WORKTREE_ROOT / "video-demo" / "output" / "poster.jpg"

PREVIEW_MAX_BYTES = 18_500_000
POSTER_STING_TIMESTAMP_S = 1.60
SCENE_CACHE_SCHEMA = "2.0-bt709-singlepass"

ALL_SCENE_IDS: tuple[str, ...] = tuple(f"scene_{i:02d}" for i in range(1, 25))

# Scene 03 pillar cutout geometry (exact 16:9, zero letterboxing; matches pillar_frame.html).
PILLAR_WINDOW_X = 112
PILLAR_WINDOW_Y = 102
PILLAR_WINDOW_W = 1696
PILLAR_WINDOW_H = 954

# TourCard left 68.3% transparent cutout (exact 16:9, zero letterboxing; matches tour_card.html).
TOUR_WINDOW_X = 36
TOUR_WINDOW_Y = 172
TOUR_WINDOW_W = 1312
TOUR_WINDOW_H = 738

# Explicit ITU-R BT.709 TV-range H.264 VUI tagging applied on every encode.
BT709_COLOR_ARGS: tuple[str, ...] = (
    "-color_range",
    "tv",
    "-colorspace",
    "bt709",
    "-color_primaries",
    "bt709",
    "-color_trc",
    "bt709",
)

# Target RMS / peak scaling for UI SFX relative to their normalized source WAVs.
SFX_TARGET_DBFS: dict[str, float] = {
    "click.wav": -24.0,
    "keytick.wav": -26.0,
    "snap.wav": -23.0,
    "speed_hum.wav": -27.0,
    "alert_c1.wav": -22.0,
    "card_tick.wav": -25.0,
}

REQUIRED_FFMPEG_FILTERS: tuple[str, ...] = (
    "sidechaincompress",
    "loudnorm",
    "alimiter",
    "overlay",
    "scale",
    "setpts",
    "concat",
    "amix",
)


@dataclass
class OverlaySpec:
    """Alpha overlay placed over a scene at a scene-relative timestamp."""

    overlay_id: str
    candidates: list[str]
    start_s: float
    duration_s: float
    resolved_path: str | None = None


@dataclass
class VideoSegmentSpec:
    """Single video segment contributing to a scene."""

    role: str
    candidates: list[str]
    target_duration_s: float
    target_frames: int = 0
    speed_factor: float = 1.0
    window_rect: tuple[int, int, int, int] | None = None
    frame_mask_candidates: list[str] = field(default_factory=list)
    frame_mask_path: str | None = None
    resolved_path: str | None = None


@dataclass
class SfxEvent:
    """Sample-accurate SFX trigger placed on the master timeline."""

    sfx_name: str
    scene_id: str
    scene_offset_s: float
    timeline_s: float
    target_dbfs: float
    duration_s: float | None = None


@dataclass
class ScenePlan:
    """Complete frame-accurate video, overlay, and audio plan for one scene."""

    scene_id: str
    chapter: str
    mode: str  # "standard" | "concat" | "tour_card" | "pillars"
    start_frame: int
    end_frame: int
    frames: int
    start_s: float
    end_s: float
    speech_duration_s: float
    breather_pad_s: float
    total_duration_s: float
    audio_file: str | None
    audio_path: str | None
    transition_out: str
    transition_out_s: float
    segments: list[VideoSegmentSpec] = field(default_factory=list)
    tour_overlay_candidates: list[str] = field(default_factory=list)
    tour_overlay_path: str | None = None
    overlays: list[OverlaySpec] = field(default_factory=list)
    sfx_events: list[SfxEvent] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Subprocess & Asset Resolution Helpers
# ---------------------------------------------------------------------------


def _run_ffmpeg(
    cmd: list[str], *, capture_stderr: bool = False
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise RuntimeError(
            f"FFmpeg command failed ({proc.returncode}): {' '.join(cmd[:8])}...\n{tail}"
        )
    if capture_stderr:
        return proc
    return proc


def _probe_duration(path: Path) -> float:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    if proc.returncode != 0:
        return 0.0
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return 0.0


def _check_ffmpeg_filters() -> dict[str, bool]:
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    if proc.returncode != 0:
        return {name: False for name in REQUIRED_FFMPEG_FILTERS}
    text = proc.stdout
    return {
        name: bool(re.search(rf"\b{re.escape(name)}\b", text)) for name in REQUIRED_FFMPEG_FILTERS
    }


def _resolve_candidate(
    candidates: list[str],
    *,
    ui_dir: Path,
    motion_dir: Path,
    overlay_dir: Path,
    motion_index: dict[str, str],
) -> Path | None:
    """Resolve logical candidate key (e.g. 'ui:foo.mp4', 'motion:bar', 'overlay:baz')."""
    for cand in candidates:
        if cand in motion_index:
            p = Path(motion_index[cand])
            if p.is_file():
                return p
        prefix, _, rel = cand.partition(":")
        if prefix == "ui":
            p = ui_dir / rel
            if p.is_file():
                return p
        elif prefix == "motion":
            for ext in ("", ".mp4", ".mov", ".webm"):
                p = motion_dir / f"{rel}{ext}"
                if p.is_file():
                    return p
        elif prefix == "overlay":
            for ext in ("", ".mov", ".webm", ".png", ".mp4"):
                for base in (overlay_dir, motion_dir):
                    p = base / f"{rel}{ext}"
                    if p.is_file():
                        return p
        else:
            p = Path(cand)
            if p.is_file():
                return p
    return None


def _load_motion_index(motion_dir: Path, overlay_dir: Path) -> dict[str, str]:
    """Index render-manifest.json (list) or optional dict manifests from render_motion_clips.py."""
    index: dict[str, str] = {}
    manifest_paths = (
        motion_dir / "render-manifest.json",
        motion_dir / "motion-manifest.json",
        overlay_dir / "motion-manifest.json",
        DEFAULT_BUILD_ROOT / "motion-manifest.json",
    )
    for mf_path in manifest_paths:
        if not mf_path.is_file():
            continue
        try:
            data = json.loads(mf_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("Ignoring unreadable motion manifest %s: %s", mf_path, exc)
            continue

        if isinstance(data, list):
            for entry in data:
                if not isinstance(entry, dict):
                    continue
                cid = entry.get("clip_id") or entry.get("id") or entry.get("name")
                out = entry.get("output") or entry.get("path")
                if isinstance(cid, str) and isinstance(out, str):
                    index[f"motion:{cid}"] = out
                    index[f"overlay:{cid}"] = out
            continue

        if not isinstance(data, dict):
            continue
        for key in ("clips", "overlays", "outputs"):
            items = data.get(key)
            if isinstance(items, dict):
                for cid, val in items.items():
                    if isinstance(val, str):
                        index[f"motion:{cid}"] = val
                        index[f"overlay:{cid}"] = val
                    elif isinstance(val, dict):
                        out = val.get("output") or val.get("path")
                        if isinstance(out, str):
                            index[f"motion:{cid}"] = out
                            index[f"overlay:{cid}"] = out
            elif isinstance(items, list):
                for entry in items:
                    if not isinstance(entry, dict):
                        continue
                    cid = entry.get("clip_id") or entry.get("id") or entry.get("name")
                    out = entry.get("output") or entry.get("path")
                    if isinstance(cid, str) and isinstance(out, str):
                        index[f"motion:{cid}"] = out
                        index[f"overlay:{cid}"] = out
    return index


def _resolve_scene_wav(audio_dir: Path, filename: str | None) -> Path | None:
    if not filename:
        return None
    for cand in (audio_dir / filename, audio_dir / "processed" / filename):
        if cand.is_file() and cand.stat().st_size > 44:
            return cand
    return None


# ---------------------------------------------------------------------------
# Timeline Plan Builder (All 24 Scenes, Exact 60fps Frame Boundaries)
# ---------------------------------------------------------------------------


def _chapter_for_scene(scene_id: str) -> str:
    idx = int(scene_id.split("_")[1])
    if idx <= 5:
        return "Chapter 1"
    if idx <= 9:
        return "Chapter 2"
    if idx <= 13:
        return "Chapter 3"
    if idx <= 17:
        return "Chapter 4"
    if idx <= 20:
        return "Chapter 5"
    return "Chapter 6"


def _build_sfx_for_scene(scene_id: str, start_s: float, dur: float) -> list[SfxEvent]:
    """Generate storyboard-synced restrained UI SFX timestamps for each scene."""
    raw: list[tuple[str, float, float | None]] = []
    if scene_id == "scene_01":
        for offset_s in (4.10, 5.75, 7.45, 9.10):
            raw.append(("card_tick.wav", offset_s, None))
        raw.append(("snap.wav", 12.20, None))
    elif scene_id == "scene_02":
        for frac in (0.76, 0.84, 0.92):
            raw.append(("click.wav", dur * frac, None))
    elif scene_id == "scene_03":
        for offset_s in (3.30, 8.60, 13.10, 17.60, 22.00):
            raw.append(("card_tick.wav", offset_s, None))
    elif scene_id == "scene_04":
        for idx in range(6):
            raw.append(("keytick.wav", dur * (0.12 + idx * 0.06), None))
    elif scene_id == "scene_06":
        for idx in range(8):
            raw.append(("keytick.wav", 3.2 + idx * 0.42, None))
        raw.append(("click.wav", dur * 0.82, None))
    elif scene_id == "scene_07":
        ramp_start = 10.717
        ramp_dur = 5.733
        raw.append(("speed_hum.wav", ramp_start, min(4.0, ramp_dur)))
        raw.append(("click.wav", ramp_start + ramp_dur, None))
    elif scene_id == "scene_08":
        raw.append(("click.wav", dur * 0.56, None))
        raw.append(("click.wav", dur * 0.78, None))
    elif scene_id == "scene_09":
        for idx in range(5):
            raw.append(("keytick.wav", 9.667 + 0.35 + idx * 0.18, None))
    elif scene_id == "scene_10":
        for idx in range(4):
            raw.append(("keytick.wav", 3.3 + idx * 0.20, None))
        raw.append(("click.wav", dur * 0.46, None))
        raw.append(("click.wav", dur * 0.72, None))
    elif scene_id == "scene_11":
        raw.append(("snap.wav", dur * 0.24, None))
        for idx in range(5):
            raw.append(("keytick.wav", 11.200 + 0.35 + idx * 0.18, None))
    elif scene_id == "scene_12":
        for idx in range(6):
            raw.append(("keytick.wav", 0.6 + idx * 0.25, None))
        raw.append(("speed_hum.wav", dur * 0.26, min(4.0, dur * 0.35)))
        raw.append(("click.wav", dur * 0.61, None))
    elif scene_id == "scene_13":
        raw.append(("click.wav", dur * 0.26, None))
    elif scene_id == "scene_14":
        for idx in range(6):
            raw.append(("card_tick.wav", 2.7 + idx * 1.15, None))
    elif scene_id == "scene_15":
        for idx in range(4):
            raw.append(("keytick.wav", dur * 0.66 + idx * 0.18, None))
        raw.append(("click.wav", dur * 0.76, None))
    elif scene_id == "scene_16":
        raw.append(("click.wav", dur * 0.42, None))
        raw.append(("card_tick.wav", dur * 0.74, None))
    elif scene_id == "scene_17":
        raw.append(("click.wav", dur * 0.22, None))
        raw.append(("click.wav", dur * 0.45, None))
        raw.append(("click.wav", dur * 0.68, None))
    elif scene_id in TOUR_CARD_TIMING:
        for win_start, _win_end in TOUR_CARD_TIMING[scene_id]["bullets"]:
            raw.append(("card_tick.wav", float(win_start), None))
    elif scene_id == "scene_21":
        for cut_frac in (0.04, 0.29, 0.52, 0.78):
            raw.append(("keytick.wav", dur * cut_frac, None))
            raw.append(("keytick.wav", dur * cut_frac + 0.18, None))
    elif scene_id == "scene_23":
        # Dry alert chime when the C1 verification verdict prints in the terminal.
        raw.append(("alert_c1.wav", dur * 0.46, None))

    events: list[SfxEvent] = []
    for name, rel_s, clip_dur in raw:
        clamped_rel = max(0.0, min(dur - 0.05, rel_s))
        events.append(
            SfxEvent(
                sfx_name=name,
                scene_id=scene_id,
                scene_offset_s=round(clamped_rel, 3),
                timeline_s=round(start_s + clamped_rel, 3),
                target_dbfs=SFX_TARGET_DBFS.get(name, -25.0),
                duration_s=clip_dur,
            )
        )
    return events


def _assign_segment_frames(plan: ScenePlan, fps: int) -> None:
    """Assign exact integer frame counts to each segment summing precisely to plan.frames."""
    segs = plan.segments
    if not segs:
        return
    if len(segs) == 1:
        segs[0].target_frames = plan.frames
        segs[0].target_duration_s = round(plan.frames / float(fps), 6)
        return

    assigned = 0
    for seg in segs[:-1]:
        n_frames = max(1, round(seg.target_duration_s * fps))
        seg.target_frames = n_frames
        seg.target_duration_s = round(n_frames / float(fps), 6)
        assigned += n_frames

    rem_frames = max(1, plan.frames - assigned)
    segs[-1].target_frames = rem_frames
    segs[-1].target_duration_s = round(rem_frames / float(fps), 6)


def build_timeline_plan(
    *,
    audio_manifest_path: Path,
    storyboard_path: Path,
    audio_dir: Path,
    ui_dir: Path,
    motion_dir: Path,
    overlay_dir: Path,
    factory_verdict: str,
    fps: int = DEFAULT_FPS,
) -> dict[str, Any]:
    """Build exact 60fps frame-accurate composition plan for all 24 scenes."""
    planned = parse_storyboard_durations(storyboard_path)
    audio_manifest = load_json_optional(audio_manifest_path)
    motion_index = _load_motion_index(motion_dir, overlay_dir)

    manifest_scenes: dict[str, dict[str, Any]] = {}
    for entry in audio_manifest.get("scenes", []):
        if isinstance(entry, dict) and isinstance(entry.get("scene_id"), str):
            manifest_scenes[entry["scene_id"]] = entry

    sting_info = audio_manifest.get("music_and_sfx", {}).get("sting_outro", {})
    sting_dur = float(sting_info.get("duration_s", 2.0)) if isinstance(sting_info, dict) else 2.0

    scenes: list[ScenePlan] = []
    frame_cursor = 0

    for sid in ALL_SCENE_IDS:
        m_entry = manifest_scenes.get(sid, {})
        if sid == "scene_24":
            speech_dur = sting_dur
            audio_file: str | None = "sting_outro.wav"
            audio_path_obj = _resolve_scene_wav(audio_dir, "sting_outro.wav")
        else:
            raw_dur = m_entry.get("duration_s")
            speech_dur = (
                float(raw_dur)
                if isinstance(raw_dur, (int, float)) and raw_dur > 0
                else planned[sid]
            )
            audio_file = str(m_entry.get("audio_file") or f"{sid}.wav")
            audio_path_obj = _resolve_scene_wav(audio_dir, audio_file)

        breather = CHAPTER_BREATHERS_S.get(sid, 0.0)
        slot_frames = max(1, round((speech_dur + breather) * fps))
        slot_dur = round(slot_frames / float(fps), 6)
        start_frame = frame_cursor
        end_frame = frame_cursor + slot_frames
        start_s = round(start_frame / float(fps), 6)
        end_s = round(end_frame / float(fps), 6)
        frame_cursor = end_frame

        plan = ScenePlan(
            scene_id=sid,
            chapter=str(m_entry.get("chapter") or _chapter_for_scene(sid)),
            mode="standard",
            start_frame=start_frame,
            end_frame=end_frame,
            frames=slot_frames,
            start_s=start_s,
            end_s=end_s,
            speech_duration_s=round(speech_dur, 4),
            breather_pad_s=round(breather, 4),
            total_duration_s=slot_dur,
            audio_file=audio_file,
            audio_path=str(audio_path_obj) if audio_path_obj else None,
            transition_out="cut",
            transition_out_s=0.0,
            sfx_events=_build_sfx_for_scene(sid, start_s, slot_dur),
        )

        # Populate exact per-scene segments & overlays matching PROJECT.md contracts.
        _populate_scene_recipe(plan, factory_verdict=factory_verdict, fps=fps)
        _assign_segment_frames(plan, fps)

        # Resolve concrete files on disk where present.
        for seg in plan.segments:
            found = _resolve_candidate(
                seg.candidates,
                ui_dir=ui_dir,
                motion_dir=motion_dir,
                overlay_dir=overlay_dir,
                motion_index=motion_index,
            )
            seg.resolved_path = str(found) if found else None

            if seg.frame_mask_candidates:
                found_mask = _resolve_candidate(
                    seg.frame_mask_candidates,
                    ui_dir=ui_dir,
                    motion_dir=motion_dir,
                    overlay_dir=overlay_dir,
                    motion_index=motion_index,
                )
                seg.frame_mask_path = str(found_mask) if found_mask else None

        if plan.tour_overlay_candidates:
            found_tour = _resolve_candidate(
                plan.tour_overlay_candidates,
                ui_dir=ui_dir,
                motion_dir=motion_dir,
                overlay_dir=overlay_dir,
                motion_index=motion_index,
            )
            plan.tour_overlay_path = str(found_tour) if found_tour else None

        for ov in plan.overlays:
            found_ov = _resolve_candidate(
                ov.candidates,
                ui_dir=ui_dir,
                motion_dir=motion_dir,
                overlay_dir=overlay_dir,
                motion_index=motion_index,
            )
            ov.resolved_path = str(found_ov) if found_ov else None

        scenes.append(plan)

    total_s = round(frame_cursor / float(fps), 6)
    chapter_swells = [
        {
            "after_scene": sc.scene_id,
            "start_s": round(sc.end_s - sc.breather_pad_s, 4),
            "end_s": sc.end_s,
            "boost_db": 8.0 if sc.scene_id == "scene_20" else 7.0,
        }
        for sc in scenes
        if sc.breather_pad_s > 0
    ]

    return {
        "schema_version": "2.0",
        "fps": fps,
        "resolution": f"{CANVAS_W}x{CANVAS_H}",
        "color_space": "bt709",
        "factory_verdict": factory_verdict,
        "total_frames": frame_cursor,
        "total_duration_s": total_s,
        "pillar_window": {
            "x": PILLAR_WINDOW_X,
            "y": PILLAR_WINDOW_Y,
            "w": PILLAR_WINDOW_W,
            "h": PILLAR_WINDOW_H,
        },
        "tour_window": {
            "x": TOUR_WINDOW_X,
            "y": TOUR_WINDOW_Y,
            "w": TOUR_WINDOW_W,
            "h": TOUR_WINDOW_H,
        },
        "chapter_swells": chapter_swells,
        "audio": {
            "underscore_bed": str(audio_dir / "underscore_bed.wav"),
            "sting_outro": str(audio_dir / "sting_outro.wav"),
            "sfx_dir": str(audio_dir / "sfx"),
            "loudnorm": {"I": -14.0, "TP": -1.5, "LRA": 7.0},
            "sidechain": {"threshold": 0.03, "ratio": 5, "attack_ms": 80, "release_ms": 420},
        },
        "scenes": [asdict(sc) for sc in scenes],
    }


def _populate_scene_recipe(plan: ScenePlan, *, factory_verdict: str, fps: int) -> None:
    sid = plan.scene_id
    dur = plan.total_duration_s
    pillar_rect = (PILLAR_WINDOW_X, PILLAR_WINDOW_Y, PILLAR_WINDOW_W, PILLAR_WINDOW_H)

    if sid == "scene_01":
        plan.mode = "concat"
        plan.segments = [
            VideoSegmentSpec("cold_open_ui", ["ui:scene_01_cold_open.mp4"], 3.500),
            VideoSegmentSpec("pain_motion", ["motion:scene_01_pain"], 8.700),
            VideoSegmentSpec("real_reveal_ui", ["ui:scene_01_real_reveal.mp4"], 3.033),
        ]
    elif sid == "scene_02":
        plan.mode = "concat"
        plan.segments = [
            VideoSegmentSpec("workspace_part1_ui", ["ui:scene_02_workspace_part1.mp4"], 4.800),
            VideoSegmentSpec("os_parity_motion", ["motion:scene_02_os_parity"], 3.500),
            VideoSegmentSpec("apikeys_ui", ["ui:scene_02_apikeys.mp4"], 5.900),
            VideoSegmentSpec("no_markup_motion", ["motion:scene_02_no_markup"], 4.733),
        ]
    elif sid == "scene_03":
        plan.mode = "pillars"
        plan.segments = [
            VideoSegmentSpec("workspace_pan", ["ui:scene_03_pan.mp4"], 3.300),
            VideoSegmentSpec(
                "pillar_01_ide",
                ["ui:scene_03_p1_ide.mp4"],
                5.300,
                window_rect=pillar_rect,
                frame_mask_candidates=["overlay:pillar_01"],
            ),
            VideoSegmentSpec(
                "pillar_02_verify",
                ["motion:scene_03_p2_verify"],
                4.500,
                window_rect=pillar_rect,
                frame_mask_candidates=["overlay:pillar_02"],
            ),
            VideoSegmentSpec(
                "pillar_03_memory",
                ["ui:scene_03_p3_memory.mp4"],
                4.500,
                window_rect=pillar_rect,
                frame_mask_candidates=["overlay:pillar_03"],
            ),
            VideoSegmentSpec(
                "pillar_04_si",
                ["ui:scene_03_p4_si.mp4"],
                4.400,
                window_rect=pillar_rect,
                frame_mask_candidates=["overlay:pillar_04"],
            ),
            VideoSegmentSpec(
                "pillar_05_nodes",
                ["ui:scene_03_p5_nodes.mp4"],
                4.783,
                window_rect=pillar_rect,
                frame_mask_candidates=["overlay:pillar_05"],
            ),
        ]
    elif sid == "scene_04":
        plan.segments = [VideoSegmentSpec("arch_diagram", ["motion:scene_04_arch"], dur)]
    elif sid == "scene_05":
        plan.segments = [VideoSegmentSpec("constellation", ["motion:scene_05_constellation"], dur)]
    elif sid == "scene_06":
        plan.segments = [VideoSegmentSpec("handoff_ui", ["ui:scene_06_handoff.mp4"], dur)]
    elif sid == "scene_07":
        plan.mode = "concat"
        p1_frames = round(10.720 * fps)
        p1_s = round(p1_frames / float(fps), 6)
        plan.segments = [
            VideoSegmentSpec("ide_intro", ["ui:scene_07_part1_intro.mp4"], 10.720),
            VideoSegmentSpec(
                "ide_ramp_3x",
                ["ui:scene_07_part2_ramp_raw.mp4"],
                5.730,
                speed_factor=3.0,
            ),
            VideoSegmentSpec("ide_green", ["ui:scene_07_part3_green.mp4"], 2.033),
        ]
        # overlay_speed_x3.mov (6.580s, flipT=5.73) starts cleanly on the first 3x ramp frame.
        plan.overlays = [
            OverlaySpec("speed_badge_x3", ["overlay:overlay_speed_x3"], p1_s, 6.583)
        ]
    elif sid == "scene_08":
        plan.segments = [VideoSegmentSpec("team_room_ui", ["ui:scene_08_team_room.mp4"], dur)]
    elif sid == "scene_09":
        plan.mode = "concat"
        plan.segments = [
            VideoSegmentSpec("verify_rules", ["motion:scene_09_verify_rules"], 9.673),
            VideoSegmentSpec("rsi_report_terminal", ["motion:scene_09_rsi_report"], 14.510),
        ]
    elif sid == "scene_10":
        plan.segments = [VideoSegmentSpec("memory_vault_ui", ["ui:scene_10_memory.mp4"], dur)]
    elif sid == "scene_11":
        plan.mode = "concat"
        plan.segments = [
            VideoSegmentSpec("rsi_kernel_diagram", ["motion:scene_11_rsi_kernel"], 11.202),
            VideoSegmentSpec("rsi_bench_terminal", ["motion:scene_11_rsi_bench"], 12.631),
        ]
    elif sid == "scene_12":
        # SpeedBadge x8 is baked directly inside terminal_renderer.html (no external overlay).
        plan.segments = [VideoSegmentSpec("rsi_night_terminal", ["motion:scene_12_rsi_night"], dur)]
    elif sid == "scene_13":
        plan.mode = "concat"
        plan.segments = [
            VideoSegmentSpec("si_ui", ["ui:scene_13_si.mp4"], 10.800),
            VideoSegmentSpec("self_build_ui", ["ui:scene_13_build.mp4"], 9.200),
        ]
    elif sid == "scene_14":
        plan.segments = [
            VideoSegmentSpec("nodes_library_ui", ["ui:scene_14_nodes_library.mp4"], dur)
        ]
    elif sid == "scene_15":
        plan.segments = [VideoSegmentSpec("nodes_edit_ui", ["ui:scene_15_nodes_edit.mp4"], dur)]
    elif sid == "scene_16":
        plan.segments = [VideoSegmentSpec("nodes_visual_ui", ["ui:scene_16_nodes_visual.mp4"], dur)]
    elif sid == "scene_17":
        plan.segments = [VideoSegmentSpec("node_pins_ui", ["ui:scene_17_node_pins.mp4"], dur)]
    elif sid == "scene_18":
        plan.mode = "tour_card"
        plan.segments = [VideoSegmentSpec("tour_18_ui", ["ui:scene_18_tour_ui.mp4"], dur)]
        plan.tour_overlay_candidates = ["motion:scene_18_tour_card"]
    elif sid == "scene_19":
        plan.mode = "tour_card"
        plan.segments = [VideoSegmentSpec("tour_19_ui", ["ui:scene_19_tour_ui.mp4"], dur)]
        plan.tour_overlay_candidates = ["motion:scene_19_tour_card"]
    elif sid == "scene_20":
        plan.mode = "tour_card"
        factory_candidates = (
            ["ui:scene_20_factory_live.mp4", "motion:scene_20_factory_fallback"]
            if factory_verdict != "use-fallback"
            else ["motion:scene_20_factory_fallback"]
        )
        s20_cfg = TOUR_CARD_TIMING["scene_20"]
        plan.segments = [
            VideoSegmentSpec(
                "tour_20_plugins_mkt",
                ["ui:scene_20_tour_ui_part1.mp4"],
                float(s20_cfg["part1_s"]),
            ),
            VideoSegmentSpec(
                "tour_20_factory",
                factory_candidates,
                float(s20_cfg["factory_s"]),
            ),
        ]
        plan.tour_overlay_candidates = ["motion:scene_20_tour_card"]
    elif sid == "scene_21":
        plan.segments = [VideoSegmentSpec("install_terminal", ["motion:scene_21_install"], dur)]
    elif sid == "scene_22":
        plan.segments = [VideoSegmentSpec("cta_links", ["motion:scene_22_cta_links"], dur)]
    elif sid == "scene_23":
        plan.segments = [VideoSegmentSpec("coda_c1", ["motion:scene_23_coda"], dur)]
    elif sid == "scene_24":
        plan.segments = [VideoSegmentSpec("logo_sting", ["motion:scene_24_sting"], dur)]


# ---------------------------------------------------------------------------
# Video Scene Compositing (Exact 1080p/60fps Per-Scene Intermediates)
# ---------------------------------------------------------------------------


def _render_placeholder_clip(out_path: Path, duration_s: float, label: str, fps: int) -> Path:
    """Create a clean matte-black placeholder slate only when --allow-placeholders is set."""
    safe_label = re.sub(r"[^A-Za-z0-9 _.:-]", "", label)[:64]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x0A0A0A:s={CANVAS_W}x{CANVAS_H}:r={fps}:d={duration_s:.4f}",
            "-vf",
            (
                f"drawtext=text='{safe_label}':fontcolor=0xFFD60A:fontsize=40:"
                "x=(w-text_w)/2:y=(h-text_h)/2,"
                "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1"
            ),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            *BT709_COLOR_ARGS,
            str(out_path),
        ]
    )
    return out_path


def _scene_input_paths(scene_dict: dict[str, Any]) -> list[Path]:
    paths: list[Path] = []
    for seg in scene_dict.get("segments", []):
        resolved = seg.get("resolved_path")
        if resolved:
            paths.append(Path(resolved))
        mask = seg.get("frame_mask_path")
        if mask:
            paths.append(Path(mask))
    tour_ov = scene_dict.get("tour_overlay_path")
    if tour_ov:
        paths.append(Path(tour_ov))
    for ov in scene_dict.get("overlays", []):
        resolved = ov.get("resolved_path")
        if resolved:
            paths.append(Path(resolved))
    return paths


def _stat_sig(path_str: str | None) -> dict[str, Any] | None:
    if not path_str:
        return None
    p = Path(path_str)
    if not p.is_file():
        return {"path": str(p), "missing": True}
    st = p.stat()
    return {"path": str(p), "mtime_ns": st.st_mtime_ns, "size": st.st_size}


def _scene_fingerprint(scene_dict: dict[str, Any], *, fps: int) -> dict[str, Any]:
    return {
        "pipeline_schema": SCENE_CACHE_SCHEMA,
        "scene_id": scene_dict["scene_id"],
        "mode": scene_dict["mode"],
        "fps": fps,
        "frames": int(scene_dict["frames"]),
        "total_duration_s": float(scene_dict["total_duration_s"]),
        "tour_window": [TOUR_WINDOW_X, TOUR_WINDOW_Y, TOUR_WINDOW_W, TOUR_WINDOW_H],
        "pillar_window": [PILLAR_WINDOW_X, PILLAR_WINDOW_Y, PILLAR_WINDOW_W, PILLAR_WINDOW_H],
        "segments": [
            {
                "role": seg.get("role"),
                "target_frames": int(seg.get("target_frames", 0)),
                "target_duration_s": float(seg.get("target_duration_s", 0.0)),
                "speed_factor": float(seg.get("speed_factor", 1.0)),
                "window_rect": list(seg["window_rect"]) if seg.get("window_rect") else None,
                "file": _stat_sig(seg.get("resolved_path")),
                "frame_mask": _stat_sig(seg.get("frame_mask_path")),
            }
            for seg in scene_dict.get("segments", [])
        ],
        "tour_overlay": _stat_sig(scene_dict.get("tour_overlay_path")),
        "overlays": [
            {
                "overlay_id": ov.get("overlay_id"),
                "start_s": float(ov.get("start_s", 0.0)),
                "duration_s": float(ov.get("duration_s", 0.0)),
                "file": _stat_sig(ov.get("resolved_path")),
            }
            for ov in scene_dict.get("overlays", [])
            if ov.get("resolved_path") and Path(ov["resolved_path"]).is_file()
        ],
    }


def _can_reuse_scene_video(
    scene_dict: dict[str, Any],
    final_scene_mp4: Path,
    *,
    fps: int,
) -> bool:
    """Return True only when final_scene_mp4 has a matching v2 BT.709 sidecar fingerprint."""
    if not final_scene_mp4.is_file() or final_scene_mp4.stat().st_size < 10_000:
        return False
    inputs = _scene_input_paths(scene_dict)
    if not inputs or any(not p.is_file() for p in inputs):
        return False

    meta_path = final_scene_mp4.with_suffix(".meta.json")
    if not meta_path.is_file():
        return False
    expected_fp = _scene_fingerprint(scene_dict, fps=fps)
    return load_json_optional(meta_path) == expected_fp


def render_scene_video(
    scene_dict: dict[str, Any],
    *,
    work_dir: Path,
    fps: int,
    allow_placeholders: bool,
) -> Path:
    """Composite one complete scene in a single BT.709 FFmpeg pass to 1920x1080/60fps H.264."""
    sid = scene_dict["scene_id"]
    total_frames = int(scene_dict["frames"])
    mode = str(scene_dict["mode"])
    segments: list[dict[str, Any]] = scene_dict["segments"]
    is_tour = mode == "tour_card"

    scene_dir = work_dir / "scenes" / sid
    scene_dir.mkdir(parents=True, exist_ok=True)
    final_scene_mp4 = work_dir / "scenes" / f"{sid}.mp4"
    meta_path = final_scene_mp4.with_suffix(".meta.json")

    cmd: list[str] = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    input_idx = 0

    def _add_input(path: Path) -> int:
        nonlocal input_idx
        idx = input_idx
        cmd.extend(["-i", str(path)])
        input_idx += 1
        return idx

    # Resolve and register all segment video inputs (and optional per-segment RGBA PNG masks).
    seg_bindings: list[tuple[int, int | None, dict[str, Any], int]] = []
    for idx, seg in enumerate(segments):
        n_frames = int(
            seg.get("target_frames") or max(1, round(float(seg["target_duration_s"]) * fps))
        )
        resolved = seg.get("resolved_path")
        if resolved and Path(resolved).is_file():
            src_path = Path(resolved)
        elif allow_placeholders:
            src_path = _render_placeholder_clip(
                scene_dir / f"placeholder_{idx:02d}_{seg['role']}.mp4",
                n_frames / float(fps),
                f"{sid} · {seg['role']}",
                fps,
            )
        else:
            raise FileNotFoundError(
                f"Missing video asset for {sid}/{seg['role']}. Searched: {seg['candidates']}"
            )
        seg_in = _add_input(src_path)

        mask_in: int | None = None
        if seg.get("frame_mask_candidates"):
            mask_path = seg.get("frame_mask_path")
            if mask_path and Path(mask_path).is_file():
                mask_in = _add_input(Path(mask_path))
            elif not allow_placeholders:
                raise FileNotFoundError(
                    f"Missing frame mask for {sid}/{seg['role']}. "
                    f"Searched: {seg['frame_mask_candidates']}"
                )
        seg_bindings.append((seg_in, mask_in, seg, n_frames))

    tour_ov_in: int | None = None
    if is_tour:
        tour_ov = scene_dict.get("tour_overlay_path")
        if tour_ov and Path(tour_ov).is_file():
            tour_ov_in = _add_input(Path(tour_ov))
        elif not allow_placeholders:
            raise FileNotFoundError(
                f"Missing TourCard alpha overlay for {sid}. "
                f"Searched: {scene_dict.get('tour_overlay_candidates')}"
            )

    active_overlays: list[tuple[int, dict[str, Any]]] = []
    for ov in scene_dict.get("overlays", []):
        ov_path = ov.get("resolved_path")
        if ov_path and Path(ov_path).is_file():
            active_overlays.append((_add_input(Path(ov_path)), ov))
        elif not allow_placeholders:
            raise FileNotFoundError(
                f"Missing overlay asset for {sid}/{ov.get('overlay_id')}. "
                f"Searched: {ov.get('candidates')}"
            )

    filter_parts: list[str] = []

    if is_tour:
        # Scale each live/fallback clip cleanly to exact 16:9 1312x738 in RGB space,
        # place at (36, 172) on matte #0A0A0A, and composite qtrle ARGB TourCard on top.
        tour_seg_labels: list[str] = []
        for idx, (seg_in, _, seg, n_frames) in enumerate(seg_bindings):
            speed = float(seg.get("speed_factor", 1.0))
            speed_prefix = f"setpts=PTS/{speed:.6f}," if abs(speed - 1.0) > 0.01 else ""
            lbl = f"[tseg{idx}]"
            filter_parts.append(
                f"[{seg_in}:v]{speed_prefix}fps={fps},"
                f"tpad=stop_mode=clone:stop_duration=0.5,"
                f"trim=end_frame={n_frames},setpts=PTS-STARTPTS,"
                f"scale={TOUR_WINDOW_W}:{TOUR_WINDOW_H}:flags=lanczos:"
                "in_color_matrix=bt709:in_range=tv,format=rgba,setsar=1"
                f"{lbl}"
            )
            tour_seg_labels.append(lbl)

        if len(tour_seg_labels) > 1:
            filter_parts.append(
                "".join(tour_seg_labels)
                + f"concat=n={len(tour_seg_labels)}:v=1:a=0[tour_win]"
            )
            tour_win_lbl = "[tour_win]"
        else:
            tour_win_lbl = tour_seg_labels[0]

        bg_dur = (total_frames + 10) / float(fps)
        filter_parts.append(
            f"color=c=0x0A0A0A:s={CANVAS_W}x{CANVAS_H}:r={fps}:d={bg_dur:.4f},"
            f"format=rgba,trim=end_frame={total_frames},setpts=PTS-STARTPTS[tour_bg]"
        )
        filter_parts.append(
            f"[tour_bg]{tour_win_lbl}"
            f"overlay=x={TOUR_WINDOW_X}:y={TOUR_WINDOW_Y}:format=rgb:shortest=1[tour_placed]"
        )
        if tour_ov_in is not None:
            filter_parts.append(
                f"[{tour_ov_in}:v]fps={fps},format=rgba,"
                f"tpad=stop_mode=clone:stop_duration=0.5,"
                f"trim=end_frame={total_frames},setpts=PTS-STARTPTS[tc_ov]"
            )
            filter_parts.append(
                "[tour_placed][tc_ov]"
                "overlay=x=0:y=0:format=rgb:eof_action=repeat:shortest=1[base_rgb]"
            )
            base_is_rgb = True
            cur_lbl = "[base_rgb]"
        else:
            base_is_rgb = True
            cur_lbl = "[tour_placed]"
    else:
        seg_labels: list[str] = []
        for idx, (seg_in, mask_in, seg, n_frames) in enumerate(seg_bindings):
            speed = float(seg.get("speed_factor", 1.0))
            speed_prefix = f"setpts=PTS/{speed:.6f}," if abs(speed - 1.0) > 0.01 else ""
            win = seg.get("window_rect")
            out_lbl = f"[seg{idx}]"

            if win and len(win) == 4:
                wx, wy, ww, wh = (int(win[0]), int(win[1]), int(win[2]), int(win[3]))
                bg_dur = (n_frames + 10) / float(fps)
                filter_parts.append(
                    f"color=c=0x0A0A0A:s={CANVAS_W}x{CANVAS_H}:r={fps}:d={bg_dur:.4f},"
                    f"format=rgba,trim=end_frame={n_frames},setpts=PTS-STARTPTS[pbg{idx}]"
                )
                filter_parts.append(
                    f"[{seg_in}:v]{speed_prefix}fps={fps},"
                    f"tpad=stop_mode=clone:stop_duration=0.5,"
                    f"trim=end_frame={n_frames},setpts=PTS-STARTPTS,"
                    f"scale={ww}:{wh}:flags=lanczos:in_color_matrix=bt709:in_range=tv,"
                    f"format=rgba,setsar=1[pfg{idx}]"
                )
                filter_parts.append(
                    f"[pbg{idx}][pfg{idx}]"
                    f"overlay=x={wx}:y={wy}:format=rgb:shortest=1[pplaced{idx}]"
                )
                if mask_in is not None:
                    filter_parts.append(f"[{mask_in}:v]format=rgba[pmsk{idx}]")
                    filter_parts.append(
                        f"[pplaced{idx}][pmsk{idx}]"
                        "overlay=x=0:y=0:format=rgb:eof_action=repeat:shortest=0,"
                        f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1{out_lbl}"
                    )
                else:
                    filter_parts.append(
                        f"[pplaced{idx}]"
                        f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1{out_lbl}"
                    )
            else:
                filter_parts.append(
                    f"[{seg_in}:v]{speed_prefix}fps={fps},"
                    f"tpad=stop_mode=clone:stop_duration=0.5,"
                    f"trim=end_frame={n_frames},setpts=PTS-STARTPTS,"
                    f"scale={CANVAS_W}:{CANVAS_H}:flags=lanczos:"
                    "in_color_matrix=bt709:out_color_matrix=bt709:in_range=tv:out_range=tv,"
                    f"format=yuv420p,setsar=1{out_lbl}"
                )
            seg_labels.append(out_lbl)

        if len(seg_labels) > 1:
            filter_parts.append(
                "".join(seg_labels) + f"concat=n={len(seg_labels)}:v=1:a=0[base_yuv]"
            )
            cur_lbl = "[base_yuv]"
        else:
            cur_lbl = seg_labels[0]
        base_is_rgb = False

    if active_overlays:
        if not base_is_rgb:
            filter_parts.append(
                f"{cur_lbl}scale=in_color_matrix=bt709:in_range=tv,format=rgba[ov_base0]"
            )
            cur_lbl = "[ov_base0]"
            base_is_rgb = True
        for k, (ov_in, ov) in enumerate(active_overlays, start=1):
            start_s = float(ov["start_s"])
            dur_s = float(ov["duration_s"])
            end_s = start_s + dur_s
            ov_lbl = f"[ov_src{k}]"
            nxt_lbl = f"[ov_base{k}]"
            filter_parts.append(
                f"[{ov_in}:v]fps={fps},format=rgba,setpts=PTS-STARTPTS+{start_s:.6f}/TB{ov_lbl}"
            )
            filter_parts.append(
                f"{cur_lbl}{ov_lbl}"
                "overlay=x=0:y=0:format=rgb:eof_action=pass:shortest=0:"
                f"enable='between(t,{start_s - 0.001:.6f},{end_s - 0.002:.6f})'{nxt_lbl}"
            )
            cur_lbl = nxt_lbl

    if base_is_rgb:
        filter_parts.append(
            f"{cur_lbl}trim=end_frame={total_frames},setpts=PTS-STARTPTS,"
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1[vfinal]"
        )
    else:
        filter_parts.append(
            f"{cur_lbl}trim=end_frame={total_frames},setpts=PTS-STARTPTS,format=yuv420p,setsar=1[vfinal]"
        )

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vfinal]",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "12",
            "-profile:v",
            "high",
            "-level",
            "4.2",
            "-pix_fmt",
            "yuv420p",
            *BT709_COLOR_ARGS,
            "-r",
            str(fps),
            "-video_track_timescale",
            str(fps * 1000),
            str(final_scene_mp4),
        ]
    )
    _run_ffmpeg(cmd)
    meta_path.write_text(
        json.dumps(_scene_fingerprint(scene_dict, fps=fps)) + "\n",
        encoding="utf-8",
    )
    return final_scene_mp4


def stitch_master_video(
    scene_entries: list[tuple[dict[str, Any], Path]],
    out_video: Path,
    *,
    fps: int,
) -> Path:
    """Losslessly concatenate all 24 scene intermediates with 0ms hard cuts via -c copy."""
    _ = fps
    out_video.parent.mkdir(parents=True, exist_ok=True)
    if len(scene_entries) == 1:
        out_video.write_bytes(scene_entries[0][1].read_bytes())
        return out_video

    concat_list = out_video.with_suffix(".master.concat.txt")
    concat_list.write_text(
        "\n".join(f"file '{path.as_posix()}'" for _, path in scene_entries) + "\n",
        encoding="utf-8",
    )
    try:
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                str(out_video),
            ]
        )
    finally:
        concat_list.unlink(missing_ok=True)
    return out_video


# ---------------------------------------------------------------------------
# Sample-Accurate Broadcast Audio Mixer (Sidechain Ducking + Two-Pass Loudnorm)
# ---------------------------------------------------------------------------


def _read_wav_stereo_f64(path: Path) -> np.ndarray:
    """Read 16-bit PCM WAV (mono or stereo) as float64 array shaped (N, 2) at 48 kHz."""
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw != 2:
        raise ValueError(f"Expected 16-bit PCM WAV for {path}, got sample width {sw}")
    data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    if ch == 1:
        stereo = np.stack([data, data], axis=1)
    elif ch == 2:
        stereo = data.reshape(-1, 2)
    else:
        raise ValueError(f"Unsupported channel count {ch} in {path}")
    if sr != SAMPLE_RATE:
        # Linear resample fallback if an input stem is not yet 48 kHz.
        n_out = max(1, round(len(stereo) * (SAMPLE_RATE / float(sr))))
        x_old = np.linspace(0.0, 1.0, len(stereo), endpoint=False)
        x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
        left = np.interp(x_new, x_old, stereo[:, 0])
        right = np.interp(x_new, x_old, stereo[:, 1])
        stereo = np.stack([left, right], axis=1)
    return stereo


def _write_wav_stereo_s16(stereo: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(stereo, -0.999969, 0.999969)
    pcm = np.round(clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())


def _mix_into(dst: np.ndarray, src: np.ndarray, offset_samples: int, gain: float = 1.0) -> None:
    if offset_samples >= len(dst) or len(src) == 0:
        return
    start_src = max(0, -offset_samples)
    start_dst = max(0, offset_samples)
    avail = min(len(dst) - start_dst, len(src) - start_src)
    if avail > 0:
        dst[start_dst : start_dst + avail] += src[start_src : start_src + avail] * gain


def build_audio_ducking_filtergraph() -> str:
    """Return the exact FFmpeg sidechain-ducking & 4-stem premix filter_complex."""
    return (
        "[0:a]asplit=2[vo_mix][vo_sc];"
        "[1:a][vo_sc]sidechaincompress="
        "threshold=0.03:ratio=5:attack=80:release=420:makeup=1[bed_ducked];"
        "[vo_mix][bed_ducked][2:a][3:a]"
        "amix=inputs=4:duration=first:dropout_transition=0:normalize=0[premix]"
    )


def build_broadcast_audio_master(
    timeline: dict[str, Any],
    *,
    work_dir: Path,
    audio_dir: Path,
    allow_missing_vo: bool = False,
    scene_subset: list[dict[str, Any]] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Build 48 kHz broadcast audio mix (VO, ducked bed, SFX, sting, 2-pass loudnorm)."""
    scenes = scene_subset if scene_subset is not None else timeline["scenes"]
    if not scenes:
        raise ValueError("No scenes provided to audio mixer")

    origin_s = float(scenes[0]["start_s"])
    total_s = sum(float(sc["total_duration_s"]) for sc in scenes)
    total_samples = max(1, round(total_s * SAMPLE_RATE))

    vo_buf = np.zeros((total_samples, 2), dtype=np.float64)
    sfx_buf = np.zeros((total_samples, 2), dtype=np.float64)
    sting_buf = np.zeros((total_samples, 2), dtype=np.float64)

    # 1. Place spoken WAVs (scene_01..23) and sting_outro (scene_24) at exact sample offsets.
    for sc in scenes:
        rel_start_s = float(sc["start_s"]) - origin_s
        offset = round(rel_start_s * SAMPLE_RATE)
        ap = sc.get("audio_path")
        if sc["scene_id"] == "scene_24":
            sting_path = Path(ap) if ap else (audio_dir / "sting_outro.wav")
            if sting_path.is_file():
                _mix_into(sting_buf, _read_wav_stereo_f64(sting_path), offset, gain=1.0)
            continue
        if ap and Path(ap).is_file():
            _mix_into(vo_buf, _read_wav_stereo_f64(Path(ap)), offset, gain=1.0)
        elif not allow_missing_vo:
            raise FileNotFoundError(
                f"Missing spoken WAV for {sc['scene_id']}: "
                f"expected {sc.get('audio_file')} in {audio_dir}"
            )

    # 2. Place restrained UI SFX at exact storyboard target levels (-22 to -27 dBFS).
    sfx_dir = audio_dir / "sfx"
    sfx_cache: dict[str, np.ndarray] = {}
    for sc in scenes:
        for evt in sc.get("sfx_events", []):
            name = evt["sfx_name"]
            sfx_path = sfx_dir / name
            if not sfx_path.is_file():
                continue
            if name not in sfx_cache:
                sfx_cache[name] = _read_wav_stereo_f64(sfx_path)
            clip = sfx_cache[name]
            max_dur = evt.get("duration_s")
            if isinstance(max_dur, (int, float)) and max_dur > 0:
                max_n = min(len(clip), round(float(max_dur) * SAMPLE_RATE))
                clip = clip[:max_n].copy()
                fade_n = min(int(0.15 * SAMPLE_RATE), len(clip) // 4)
                if fade_n > 1:
                    ramp = np.linspace(1.0, 0.0, fade_n)[:, None]
                    clip[-fade_n:] *= ramp
            rms = float(np.sqrt(np.mean(clip * clip) + 1e-18))
            target_rms = 10.0 ** (float(evt["target_dbfs"]) / 20.0)
            gain = min(1.0, target_rms / rms)
            rel_t = float(evt["timeline_s"]) - origin_s
            _mix_into(sfx_buf, clip, round(rel_t * SAMPLE_RATE), gain=gain)

    # 3. Build continuous underscore bed with chapter swells & coda/sting automation.
    bed_path = audio_dir / "underscore_bed.wav"
    if not bed_path.is_file():
        raise FileNotFoundError(f"Missing underscore bed: {bed_path}; run generate_music.py first.")
    raw_bed = _read_wav_stereo_f64(bed_path)
    # Loop cleanly if master ever exceeds bed length (430s default covers 385s easily).
    if len(raw_bed) < total_samples:
        reps = math.ceil(total_samples / float(len(raw_bed)))
        raw_bed = np.tile(raw_bed, (reps, 1))
    bed_start = round(origin_s * SAMPLE_RATE) % len(raw_bed)
    if bed_start + total_samples <= len(raw_bed):
        bed = raw_bed[bed_start : bed_start + total_samples].copy()
    else:
        part_a = raw_bed[bed_start:]
        part_b = raw_bed[: total_samples - len(part_a)]
        bed = np.concatenate([part_a, part_b], axis=0)

    # Baseline -7 dB on -18 dBFS bed -> ~-25 dBFS pre-ducking (~-30 dBFS under active VO).
    env_db = np.full(total_samples, -7.0, dtype=np.float64)

    def _apply_envelope_delta(
        t0_s: float, t1_s: float, delta_db: float, ramp_s: float = 0.22
    ) -> None:
        s0 = max(0, round((t0_s - origin_s) * SAMPLE_RATE))
        s1 = min(total_samples, round((t1_s - origin_s) * SAMPLE_RATE))
        if s1 <= s0:
            return
        n = s1 - s0
        r = min(round(ramp_s * SAMPLE_RATE), n // 2)
        curve = np.full(n, delta_db, dtype=np.float64)
        if r > 1:
            up = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, r)))
            curve[:r] = delta_db * up
            curve[-r:] = delta_db * up[::-1]
        env_db[s0:s1] += curve

    for swell in timeline.get("chapter_swells", []):
        _apply_envelope_delta(
            float(swell["start_s"]) - 0.15,
            float(swell["end_s"]) + 0.10,
            float(swell["boost_db"]),
            ramp_s=0.20,
        )

    for sc in scenes:
        if sc["scene_id"] == "scene_22":
            # 0.5s musical drop-out at tail of scene_22 to set up the dry-humor coda.
            _apply_envelope_delta(float(sc["end_s"]) - 0.55, float(sc["end_s"]), -12.0, ramp_s=0.14)
        elif sc["scene_id"] == "scene_23":
            # Pull underscore back slightly (-4 dB) for dry comedic timing on coda.
            _apply_envelope_delta(float(sc["start_s"]), float(sc["end_s"]), -4.0, ramp_s=0.25)
        elif sc["scene_id"] == "scene_24":
            # Fade underscore smoothly out into sting_outro.wav over 350ms.
            s_out = max(0, round((float(sc["start_s"]) - origin_s) * SAMPLE_RATE))
            fade_len = min(round(0.35 * SAMPLE_RATE), max(1, total_samples - s_out))
            if s_out < total_samples:
                bed[s_out : s_out + fade_len] *= np.linspace(1.0, 0.0, fade_len)[:, None]
                bed[s_out + fade_len :] = 0.0

    bed *= np.power(10.0, env_db / 20.0)[:, None]

    # Write intermediate stems for FFmpeg sidechain compression & two-pass loudnorm.
    audio_work = work_dir / "audio"
    vo_wav = audio_work / "vo_master.wav"
    bed_wav = audio_work / "bed_automated.wav"
    sfx_wav = audio_work / "sfx_master.wav"
    sting_wav = audio_work / "sting_placed.wav"
    premix_wav = audio_work / "premix.wav"
    master_m4a = audio_work / "master_audio.m4a"

    _write_wav_stereo_s16(vo_buf, vo_wav)
    _write_wav_stereo_s16(bed, bed_wav)
    _write_wav_stereo_s16(sfx_buf, sfx_wav)
    _write_wav_stereo_s16(sting_buf, sting_wav)

    # Sidechain-duck underscore bed against voiceover and mix all 4 stems.
    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(vo_wav),
            "-i",
            str(bed_wav),
            "-i",
            str(sfx_wav),
            "-i",
            str(sting_wav),
            "-filter_complex",
            build_audio_ducking_filtergraph(),
            "-map",
            "[premix]",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(premix_wav),
        ]
    )

    # Two-pass EBU R128 broadcast loudnorm (I=-14 LUFS, TP=-1.5 dBTP, LRA=7 LU)
    # plus lookahead true-peak ceiling limiter so AAC inter-sample peaks stay <= -1.2 dBTP.
    pass1 = _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(premix_wav),
            "-af",
            "loudnorm=I=-14:TP=-1.5:LRA=7:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_stderr=True,
    )
    ln_match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", pass1.stderr, re.DOTALL)
    ln_stats: dict[str, Any] = {}
    limiter_chain = ",alimiter=limit=0.871:attack=1:release=50:level=false"
    if ln_match:
        ln_stats = json.loads(ln_match.group(0))
        use_linear = str(ln_stats.get("normalization_type", "")).lower() == "linear"
        linear_flag = "true" if use_linear else "false"
        ln_filter = (
            "loudnorm=I=-14:TP=-1.5:LRA=7:"
            f"measured_I={ln_stats['input_i']}:"
            f"measured_TP={ln_stats['input_tp']}:"
            f"measured_LRA={ln_stats['input_lra']}:"
            f"measured_thresh={ln_stats['input_thresh']}:"
            f"offset={ln_stats['target_offset']}:"
            f"linear={linear_flag}:print_format=summary"
            f"{limiter_chain}"
        )
    else:
        log.warning("Could not parse loudnorm pass-1 JSON; falling back to single-pass loudnorm.")
        ln_filter = f"loudnorm=I=-14:TP=-1.5:LRA=7{limiter_chain}"

    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(premix_wav),
            "-af",
            ln_filter,
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "2",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(master_m4a),
        ]
    )
    return master_m4a, ln_stats


def mux_broadcast_mp4(video_in: Path, audio_in: Path, out_mp4: Path, *, fps: int) -> None:
    """Encode final broadcast H.264 High Profile (BT.709) + copy 48 kHz AAC with +faststart."""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_in),
            "-i",
            str(audio_in),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-profile:v",
            "high",
            "-level",
            "4.2",
            "-pix_fmt",
            "yuv420p",
            *BT709_COLOR_ARGS,
            "-crf",
            "17",
            "-preset",
            "medium",
            "-r",
            str(fps),
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            "-shortest",
            str(out_mp4),
        ]
    )


def render_preview_mp4(
    master_mp4: Path,
    out_preview: Path,
    *,
    work_dir: Path,
    max_bytes: int = PREVIEW_MAX_BYTES,
) -> dict[str, Any]:
    """Encode crisp 1080p/30fps BT.709 2-pass preview MP4 strictly under max_bytes (< 18.5 MB)."""
    if not master_mp4.is_file():
        raise FileNotFoundError(f"Master MP4 not found for preview encode: {master_mp4}")

    out_preview.parent.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    dur_s = max(1.0, _probe_duration(master_mp4))

    audio_kbps = 96
    overhead_bps = 6_000
    target_bytes = min(max_bytes - 600_000, int(max_bytes * 0.965))
    video_kbps = max(
        140,
        int(((target_bytes * 8.0) / dur_s - (audio_kbps * 1000) - overhead_bps) / 1000.0),
    )

    passlog = work_dir / "preview_2pass"
    size_bytes = 0
    try:
        for attempt in range(2):
            common_v = [
                "-c:v",
                "libx264",
                "-preset",
                "slow",
                "-profile:v",
                "high",
                "-level",
                "4.1",
                "-pix_fmt",
                "yuv420p",
                *BT709_COLOR_ARGS,
                "-vf",
                "fps=30",
                "-g",
                "120",
                "-bf",
                "3",
                "-b:v",
                f"{video_kbps}k",
                "-maxrate",
                f"{video_kbps * 2}k",
                "-bufsize",
                f"{video_kbps * 4}k",
                "-passlogfile",
                str(passlog),
            ]
            log.info(
                "Encoding 1080p30 preview (pass 1/2, attempt %d, v=%dk, a=%dk)...",
                attempt + 1,
                video_kbps,
                audio_kbps,
            )
            _run_ffmpeg(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(master_mp4),
                    "-an",
                    *common_v,
                    "-pass",
                    "1",
                    "-f",
                    "null",
                    os.devnull,
                ]
            )
            log.info("Encoding 1080p30 preview (pass 2/2) -> %s", out_preview)
            _run_ffmpeg(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(master_mp4),
                    *common_v,
                    "-pass",
                    "2",
                    "-af",
                    "alimiter=limit=0.70:attack=5:release=50:level=false",
                    "-c:a",
                    "aac",
                    "-b:a",
                    f"{audio_kbps}k",
                    "-ar",
                    str(SAMPLE_RATE),
                    "-ac",
                    "2",
                    "-movflags",
                    "+faststart",
                    "-shortest",
                    str(out_preview),
                ]
            )
            size_bytes = out_preview.stat().st_size
            if size_bytes < max_bytes:
                break
            video_kbps = max(120, int(video_kbps * ((max_bytes - 700_000) / float(size_bytes))))
            log.warning(
                "Preview size %d bytes exceeded %d bytes; retrying at %dkbps.",
                size_bytes,
                max_bytes,
                video_kbps,
            )
    finally:
        for leftover in work_dir.glob("preview_2pass*"):
            leftover.unlink(missing_ok=True)

    if size_bytes >= max_bytes:
        raise RuntimeError(
            f"Preview MP4 {out_preview} is {size_bytes:,} bytes (>= {max_bytes:,} byte limit)."
        )

    return {
        "path": str(out_preview),
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
        "video_kbps": video_kbps,
        "audio_kbps": audio_kbps,
    }


def render_poster_jpg(
    out_poster: Path,
    *,
    sting_mp4: Path | None,
    master_mp4: Path | None,
    timestamp_s: float = POSTER_STING_TIMESTAMP_S,
) -> dict[str, Any]:
    """Extract clean flat #0A0A0A 1920x1080 poster.jpg from scene_24_sting.mp4 (zero glow)."""
    src_path: Path | None = None
    seek_s = timestamp_s
    if sting_mp4 and sting_mp4.is_file():
        src_path = sting_mp4
    elif master_mp4 and master_mp4.is_file():
        src_path = master_mp4
        seek_s = max(0.0, _probe_duration(master_mp4) - 0.40)
    else:
        raise FileNotFoundError(
            "Cannot extract poster.jpg: neither scene_24_sting.mp4 nor master MP4 exists."
        )

    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{seek_s:.3f}",
            "-i",
            str(src_path),
            "-frames:v",
            "1",
            "-vf",
            "scale=in_color_matrix=bt709:in_range=tv:out_range=full,format=rgb24",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ],
        capture_output=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Failed extracting poster frame from {src_path}: {err}")

    out_poster.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(proc.stdout)) as img:
        rgb = img.convert("RGB")
        arr = np.asarray(rgb, dtype=np.float32)
        rgb.save(out_poster, format="JPEG", quality=95, subsampling=0, optimize=True)

    # Measure matte outer border flatness (top & bottom 120px strips) to catch glow bloom.
    border = np.concatenate(
        [arr[:120, :, :].reshape(-1, 3), arr[-120:, :, :].reshape(-1, 3)], axis=0
    )
    bg_mean = [round(float(v), 2) for v in border.mean(axis=0)]
    bg_std = [round(float(v), 3) for v in border.std(axis=0)]
    return {
        "path": str(out_poster),
        "source": str(src_path),
        "seek_s": round(seek_s, 3),
        "size_bytes": out_poster.stat().st_size,
        "bg_mean_rgb": bg_mean,
        "bg_std_rgb": bg_std,
    }


# ---------------------------------------------------------------------------
# Dry-Run Validation & CLI Entrypoint
# ---------------------------------------------------------------------------


def run_dry_run(timeline: dict[str, Any], timeline_out: Path, audio_dir: Path) -> int:
    """Validate timeline graph, FFmpeg filters, and asset availability without rendering."""
    timeline_out.parent.mkdir(parents=True, exist_ok=True)
    timeline_out.write_text(json.dumps(timeline, indent=2) + "\n", encoding="utf-8")

    filters = _check_ffmpeg_filters()
    missing_filters = [k for k, ok in filters.items() if not ok]

    bed_ok = (audio_dir / "underscore_bed.wav").is_file()
    sting_ok = (audio_dir / "sting_outro.wav").is_file()
    sfx_present = (
        sorted(p.name for p in (audio_dir / "sfx").glob("*.wav"))
        if (audio_dir / "sfx").is_dir()
        else []
    )

    vo_present = sum(
        1 for sc in timeline["scenes"] if sc["scene_id"] != "scene_24" and sc["audio_path"]
    )
    seg_total = sum(len(sc["segments"]) for sc in timeline["scenes"])
    seg_present = sum(
        1 for sc in timeline["scenes"] for seg in sc["segments"] if seg.get("resolved_path")
    )
    mask_total = sum(
        1 for sc in timeline["scenes"] for seg in sc["segments"] if seg.get("frame_mask_candidates")
    )
    mask_present = sum(
        1
        for sc in timeline["scenes"]
        for seg in sc["segments"]
        if seg.get("frame_mask_candidates") and seg.get("frame_mask_path")
    )
    tour_total = sum(1 for sc in timeline["scenes"] if sc.get("tour_overlay_candidates"))
    tour_present = sum(
        1
        for sc in timeline["scenes"]
        if sc.get("tour_overlay_candidates") and sc.get("tour_overlay_path")
    )
    ov_total = sum(len(sc["overlays"]) for sc in timeline["scenes"])
    ov_present = sum(
        1 for sc in timeline["scenes"] for ov in sc["overlays"] if ov.get("resolved_path")
    )

    report = {
        "mode": "dry-run",
        "timeline_plan": str(timeline_out),
        "total_scenes": len(timeline["scenes"]),
        "total_frames": timeline["total_frames"],
        "total_duration_s": timeline["total_duration_s"],
        "factory_verdict": timeline["factory_verdict"],
        "ffmpeg_filters": filters,
        "ducking_filtergraph": build_audio_ducking_filtergraph(),
        "assets": {
            "underscore_bed_ready": bed_ok,
            "sting_outro_ready": sting_ok,
            "sfx_files": sfx_present,
            "spoken_wavs_ready": f"{vo_present}/23",
            "video_segments_ready": f"{seg_present}/{seg_total}",
            "frame_masks_ready": f"{mask_present}/{mask_total}",
            "tour_overlays_ready": f"{tour_present}/{tour_total}",
            "overlays_ready": f"{ov_present}/{ov_total}",
        },
        "chapter_swells": timeline["chapter_swells"],
    }
    print(json.dumps(report, indent=2))
    if missing_filters:
        log.error("Missing required FFmpeg filters: %s", missing_filters)
        return 1
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Assemble the 1080p/60fps broadcast master Dodaios official demo video."
    )
    parser.add_argument("--manifest", type=Path, default=DEFAULT_AUDIO_MANIFEST)
    parser.add_argument("--storyboard", type=Path, default=DEFAULT_STORYBOARD)
    parser.add_argument("--audio-dir", type=Path, default=DEFAULT_AUDIO_DIR)
    parser.add_argument("--ui-dir", type=Path, default=DEFAULT_UI_DIR)
    parser.add_argument("--motion-dir", type=Path, default=DEFAULT_MOTION_DIR)
    parser.add_argument("--overlay-dir", type=Path, default=DEFAULT_OVERLAY_DIR)
    parser.add_argument("--route-report", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT_MP4)
    parser.add_argument("--preview-out", type=Path, default=DEFAULT_PREVIEW_MP4)
    parser.add_argument("--poster-out", type=Path, default=DEFAULT_POSTER_JPG)
    parser.add_argument("--timeline-out", type=Path, default=DEFAULT_TIMELINE_OUT)
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_ASSEMBLY_DIR)
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS)
    parser.add_argument(
        "--scene",
        default=None,
        help="Render a single-scene preview MP4 (e.g. --scene scene_15) into previews/.",
    )
    parser.add_argument(
        "--factory-verdict",
        choices=("auto", "render-ok", "use-fallback"),
        default="auto",
    )
    parser.add_argument(
        "--reuse-scenes",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "Reuse up-to-date intermediate scene_XX.mp4 files when source clips/overlays "
            "are unchanged (default: enabled; disable with --no-reuse-scenes or --force)."
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force re-encoding all 24 intermediate scene videos even when up to date.",
    )
    parser.add_argument(
        "--with-preview",
        action="store_true",
        help="Also generate the <18.5 MB 1080p30 preview MP4 and flat poster.jpg after master mux.",
    )
    parser.add_argument(
        "--preview-only",
        action="store_true",
        help="Generate only <18.5 MB 1080p30 preview MP4 and flat poster.jpg from master.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Write timeline-plan.json and validate FFmpeg filters/assets without rendering.",
    )
    parser.add_argument(
        "--allow-placeholders",
        action="store_true",
        help="Allow matte-black placeholder slates & silent VO for pipeline smoke tests.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.preview_only:
        if args.dry_run:
            payload = {
                "mode": "dry-run-preview",
                "master_mp4": str(args.out),
                "master_exists": args.out.is_file(),
                "preview_out": str(args.preview_out),
                "poster_out": str(args.poster_out),
                "sting_mp4": str(args.motion_dir / "scene_24_sting.mp4"),
                "max_preview_bytes": PREVIEW_MAX_BYTES,
            }
            print(json.dumps(payload, indent=2))
            return 0
        prev_info = render_preview_mp4(args.out, args.preview_out, work_dir=args.work_dir)
        poster_info = render_poster_jpg(
            args.poster_out,
            sting_mp4=args.motion_dir / "scene_24_sting.mp4",
            master_mp4=args.out,
        )
        log.info("Preview MP4 ready: %s", json.dumps(prev_info))
        log.info("Poster JPG ready: %s", json.dumps(poster_info))
        return 0

    _, route_report = resolve_route_report(args.route_report)
    factory_verdict = resolve_factory_verdict(args.factory_verdict, route_report)

    timeline = build_timeline_plan(
        audio_manifest_path=args.manifest,
        storyboard_path=args.storyboard,
        audio_dir=args.audio_dir,
        ui_dir=args.ui_dir,
        motion_dir=args.motion_dir,
        overlay_dir=args.overlay_dir,
        factory_verdict=factory_verdict,
        fps=args.fps,
    )

    if args.dry_run:
        return run_dry_run(timeline, args.timeline_out, args.audio_dir)

    args.timeline_out.parent.mkdir(parents=True, exist_ok=True)
    args.timeline_out.write_text(json.dumps(timeline, indent=2) + "\n", encoding="utf-8")

    if args.scene:
        matches = [sc for sc in timeline["scenes"] if sc["scene_id"] == args.scene]
        if not matches:
            raise ValueError(f"Unknown scene ID {args.scene!r}; expected one of {ALL_SCENE_IDS}")
        sc = matches[0]
        preview_work = args.work_dir / f"preview_{args.scene}"
        preview_work.mkdir(parents=True, exist_ok=True)
        vid = render_scene_video(
            sc,
            work_dir=preview_work,
            fps=args.fps,
            allow_placeholders=args.allow_placeholders,
        )
        aud, ln_stats = build_broadcast_audio_master(
            timeline,
            work_dir=preview_work,
            audio_dir=args.audio_dir,
            allow_missing_vo=args.allow_placeholders,
            scene_subset=[sc],
        )
        preview_out = DEFAULT_PREVIEW_DIR / f"{args.scene}.mp4"
        mux_broadcast_mp4(vid, aud, preview_out, fps=args.fps)
        log.info("Single-scene preview rendered: %s (loudnorm=%s)", preview_out, ln_stats)
        return 0

    # Full 24-scene master assembly
    args.work_dir.mkdir(parents=True, exist_ok=True)
    reuse_enabled = bool(args.reuse_scenes) and not bool(args.force)
    rendered_pairs: list[tuple[dict[str, Any], Path]] = []
    reused_count = 0
    for sc in timeline["scenes"]:
        cached_mp4 = args.work_dir / "scenes" / f"{sc['scene_id']}.mp4"
        if reuse_enabled and _can_reuse_scene_video(sc, cached_mp4, fps=args.fps):
            reused_count += 1
            log.info(
                "Reusing up-to-date %s (%.2fs, inputs unchanged)",
                sc["scene_id"],
                sc["total_duration_s"],
            )
            rendered_pairs.append((sc, cached_mp4))
            continue

        log.info(
            "Compositing %s (%.2fs, %d frames, mode=%s)...",
            sc["scene_id"],
            sc["total_duration_s"],
            sc["frames"],
            sc["mode"],
        )
        sc_mp4 = render_scene_video(
            sc,
            work_dir=args.work_dir,
            fps=args.fps,
            allow_placeholders=args.allow_placeholders,
        )
        rendered_pairs.append((sc, sc_mp4))

    log.info(
        "Scene intermediates ready: %d reused, %d freshly rendered.",
        reused_count,
        len(rendered_pairs) - reused_count,
    )

    master_video_only = args.work_dir / "master_video_only.mp4"
    log.info(
        "Stitching all %d scenes into master video stream (lossless -c copy)...",
        len(rendered_pairs),
    )
    stitch_master_video(rendered_pairs, master_video_only, fps=args.fps)

    log.info("Mastering broadcast audio (sidechain ducking + two-pass loudnorm + limiter)...")
    master_audio, ln_stats = build_broadcast_audio_master(
        timeline,
        work_dir=args.work_dir,
        audio_dir=args.audio_dir,
        allow_missing_vo=args.allow_placeholders,
    )

    log.info("Muxing final broadcast master -> %s", args.out)
    mux_broadcast_mp4(master_video_only, master_audio, args.out, fps=args.fps)
    dur_out = _probe_duration(args.out)
    log.info(
        "DONE: %s (%.2fs, %.2f MB, loudnorm_in=%s)",
        args.out,
        dur_out,
        args.out.stat().st_size / (1024 * 1024),
        ln_stats.get("input_i", "n/a"),
    )

    if args.with_preview:
        prev_info = render_preview_mp4(args.out, args.preview_out, work_dir=args.work_dir)
        poster_info = render_poster_jpg(
            args.poster_out,
            sting_mp4=args.motion_dir / "scene_24_sting.mp4",
            master_mp4=args.out,
        )
        log.info("Preview MP4 ready: %s", json.dumps(prev_info))
        log.info("Poster JPG ready: %s", json.dumps(poster_info))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
