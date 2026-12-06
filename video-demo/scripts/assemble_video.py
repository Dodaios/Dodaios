"""Broadcast 1080p/60fps Master Compositor & Audio Mixer for the Dodaios Demo Video.

Composes all 24 scenes (scene_01 through scene_24) from live UI captures
(/tmp/dodaios-video-build/clips/ui/) and deterministic motion graphics / alpha
overlays (/tmp/dodaios-video-build/clips/motion/, /tmp/dodaios-video-build/overlays/)
in exact 60.000 fps frame sync with measured voiceover WAV durations in
``video-demo/audio-manifest.json``.

Audio mastering follows ``video-demo/storyboard.md`` §1.5:
- Continuous dark-electronic underscore bed with zero dead air
- FFmpeg ``sidechaincompress`` ducking (-9 to -15 dB under active narration)
- Smooth +7 to +8 dB music swells across chapter-boundary breathers
- Restrained sample-accurate UI SFX (-22 to -27 dBFS)
- Two-pass FFmpeg ``loudnorm=I=-14:TP=-1.0:LRA=7`` -> 48 kHz stereo AAC 192k

Final master renders to ``video-demo/output/dodaios-official-demo.mp4``
(gitignored by ``*.mp4``) with ``libx264 -profile:v high -pix_fmt yuv420p
-crf 17 -movflags +faststart``.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import subprocess
import sys
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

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

ALL_SCENE_IDS: tuple[str, ...] = tuple(f"scene_{i:02d}" for i in range(1, 25))

# TourCard left 65% transparent cutout coordinates (matches storyboard §1.4 & tour_card.html).
TOUR_WINDOW_X = 48
TOUR_WINDOW_Y = 140
TOUR_WINDOW_W = 1180
TOUR_WINDOW_H = 790

# Soft transitions allowed per storyboard §1.4 (85%+ cuts stay instant 0ms hard cuts).
TRANSITIONS_AFTER_SCENE: dict[str, tuple[str, float]] = {
    "scene_02": ("slideup", 0.22),
    "scene_04": ("fade", 0.22),
    "scene_17": ("slideup", 0.24),
    "scene_18": ("slideup", 0.22),
    "scene_19": ("slideup", 0.22),
}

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
    "xfade",
    "overlay",
    "scale",
    "setpts",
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
    speed_factor: float = 1.0
    fit_duration: bool = False
    xfade_in_s: float = 0.0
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
    """Index optional motion-manifest.json produced by render_motion_clips.py."""
    index: dict[str, str] = {}
    for mf_path in (
        motion_dir / "motion-manifest.json",
        overlay_dir / "motion-manifest.json",
        DEFAULT_BUILD_ROOT / "motion-manifest.json",
    ):
        data = load_json_optional(mf_path)
        for key in ("clips", "overlays", "outputs"):
            items = data.get(key)
            if isinstance(items, dict):
                for cid, val in items.items():
                    if isinstance(val, str):
                        index[f"motion:{cid}"] = val
                        index[f"overlay:{cid}"] = val
                    elif isinstance(val, dict) and isinstance(val.get("path"), str):
                        index[f"motion:{cid}"] = val["path"]
                        index[f"overlay:{cid}"] = val["path"]
            elif isinstance(items, list):
                for entry in items:
                    if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                        cid = entry.get("clip_id") or entry.get("id") or entry.get("name")
                        if isinstance(cid, str):
                            index[f"motion:{cid}"] = entry["path"]
                            index[f"overlay:{cid}"] = entry["path"]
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
        for frac in (0.27, 0.38, 0.49, 0.60):
            raw.append(("card_tick.wav", dur * frac, None))
        raw.append(("snap.wav", dur * 0.83, None))
    elif scene_id == "scene_02":
        for frac in (0.76, 0.84, 0.92):
            raw.append(("click.wav", dur * frac, None))
    elif scene_id == "scene_03":
        for idx in range(5):
            raw.append(("card_tick.wav", dur * (0.15 + idx * 0.17), None))
    elif scene_id == "scene_04":
        for idx in range(6):
            raw.append(("keytick.wav", dur * (0.12 + idx * 0.06), None))
    elif scene_id == "scene_06":
        for idx in range(8):
            raw.append(("keytick.wav", 3.2 + idx * 0.42, None))
        raw.append(("click.wav", dur * 0.82, None))
    elif scene_id == "scene_07":
        ramp_start = dur * 0.58
        ramp_dur = dur * 0.31
        raw.append(("speed_hum.wav", ramp_start, min(4.0, ramp_dur)))
        raw.append(("click.wav", ramp_start + ramp_dur, None))
    elif scene_id == "scene_08":
        raw.append(("click.wav", dur * 0.56, None))
        raw.append(("click.wav", dur * 0.78, None))
    elif scene_id == "scene_09":
        for idx in range(5):
            raw.append(("keytick.wav", dur * 0.42 + idx * 0.18, None))
    elif scene_id == "scene_10":
        for idx in range(4):
            raw.append(("keytick.wav", 3.3 + idx * 0.20, None))
        raw.append(("click.wav", dur * 0.46, None))
        raw.append(("click.wav", dur * 0.72, None))
    elif scene_id == "scene_11":
        raw.append(("snap.wav", dur * 0.24, None))
        for idx in range(5):
            raw.append(("keytick.wav", dur * 0.48 + idx * 0.18, None))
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
    elif scene_id in ("scene_18", "scene_19", "scene_20"):
        for idx in range(4):
            raw.append(("card_tick.wav", 1.2 + idx * (dur * 0.20), None))
    elif scene_id == "scene_21":
        for cut_frac in (0.04, 0.29, 0.52, 0.78):
            raw.append(("keytick.wav", dur * cut_frac, None))
            raw.append(("keytick.wav", dur * cut_frac + 0.18, None))
    elif scene_id == "scene_23":
        # Dry red-alert chime exactly when the C1 VIOLATION card slams in (~46%).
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
        trans_name, trans_s = TRANSITIONS_AFTER_SCENE.get(sid, ("cut", 0.0))
        # Compensate xfade overlap by keeping exact advance = slot_frames, while rendering
        # each outgoing scene slightly extended by trans_s when xfade overlaps next scene.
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
            transition_out=trans_name,
            transition_out_s=trans_s,
            sfx_events=_build_sfx_for_scene(sid, start_s, slot_dur),
        )

        # Populate per-scene video segments & overlays matching storyboard §2.
        _populate_scene_recipe(plan, factory_verdict=factory_verdict)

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
        "schema_version": "1.0",
        "fps": fps,
        "resolution": f"{CANVAS_W}x{CANVAS_H}",
        "factory_verdict": factory_verdict,
        "total_frames": frame_cursor,
        "total_duration_s": total_s,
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


def _populate_scene_recipe(plan: ScenePlan, *, factory_verdict: str) -> None:
    sid = plan.scene_id
    dur = plan.total_duration_s

    if sid == "scene_01":
        plan.mode = "concat"
        cold_s = max(1.5, round(dur * 0.12, 3))
        plan.segments = [
            VideoSegmentSpec("cold_open_ui", ["ui:scene_01_cold_open.mp4"], cold_s),
            VideoSegmentSpec(
                "pain_motion",
                ["motion:scene_01_pain", "motion:scene_01"],
                round(dur - cold_s, 3),
                fit_duration=True,
            ),
        ]
    elif sid == "scene_02":
        plan.mode = "concat"
        live_s = round(dur * 0.75, 3)
        plan.segments = [
            VideoSegmentSpec("workspace_ui", ["ui:scene_02_workspace.mp4"], live_s),
            VideoSegmentSpec(
                "kinetic_punches",
                ["motion:scene_02_no_markup", "motion:scene_02_punches"],
                round(dur - live_s, 3),
                fit_duration=True,
            ),
        ]
    elif sid == "scene_03":
        plan.mode = "concat"
        pan_s = round(dur * 0.14, 3)
        rem_s = round(dur - pan_s, 3)
        plan.segments = [
            VideoSegmentSpec("workspace_pan", ["ui:scene_03_pan.mp4"], pan_s),
            VideoSegmentSpec(
                "pillars_montage",
                ["motion:scene_02_03_pillars", "motion:scene_03_pillars"],
                rem_s,
                fit_duration=True,
            ),
        ]
    elif sid == "scene_04":
        plan.segments = [
            VideoSegmentSpec(
                "arch_diagram",
                ["motion:scene_04_arch", "motion:scene_04_05_arch"],
                dur,
                fit_duration=True,
            )
        ]
    elif sid == "scene_05":
        plan.segments = [
            VideoSegmentSpec(
                "constellation",
                ["motion:scene_05_constellation", "motion:scene_02_03_pillars"],
                dur,
                fit_duration=True,
            )
        ]
    elif sid == "scene_06":
        plan.segments = [VideoSegmentSpec("handoff_ui", ["ui:scene_06_handoff.mp4"], dur)]
        plan.overlays = [OverlaySpec("chapter_tag_01", ["overlay:overlay_chapter_01"], 0.0, 2.4)]
    elif sid == "scene_07":
        plan.mode = "concat"
        p1 = round(dur * 0.58, 3)
        p2 = round(dur * 0.31, 3)
        p3 = max(1.0, round(dur - p1 - p2, 3))
        plan.segments = [
            VideoSegmentSpec(
                "ide_intro",
                ["ui:scene_07_part1_intro.mp4", "ui:scene_07_ide_stream.mp4"],
                p1,
            ),
            VideoSegmentSpec(
                "ide_ramp_3x",
                ["ui:scene_07_part2_ramp_raw.mp4"],
                p2,
                speed_factor=3.0,
            ),
            VideoSegmentSpec("ide_green", ["ui:scene_07_part3_green.mp4"], p3),
        ]
        plan.overlays = [OverlaySpec("speed_badge_x3", ["overlay:overlay_speed_x3"], p1, p2 + 0.85)]
    elif sid == "scene_08":
        plan.segments = [VideoSegmentSpec("team_room_ui", ["ui:scene_08_team_room.mp4"], dur)]
    elif sid == "scene_09":
        plan.mode = "concat"
        rules_s = round(dur * 0.40, 3)
        term_s = round(dur - rules_s, 3)
        plan.segments = [
            VideoSegmentSpec(
                "verify_rules",
                ["motion:scene_09_verify_rules"],
                rules_s,
                fit_duration=True,
            ),
            VideoSegmentSpec(
                "rsi_report_terminal",
                ["motion:scene_09_rsi_report"],
                term_s,
                fit_duration=True,
            ),
        ]
    elif sid == "scene_10":
        plan.segments = [VideoSegmentSpec("memory_vault_ui", ["ui:scene_10_memory.mp4"], dur)]
        plan.overlays = [OverlaySpec("chapter_tag_02", ["overlay:overlay_chapter_02"], 0.0, 2.4)]
    elif sid == "scene_11":
        plan.mode = "concat"
        kernel_s = round(dur * 0.47, 3)
        bench_s = round(dur - kernel_s, 3)
        plan.segments = [
            VideoSegmentSpec(
                "rsi_kernel_diagram",
                ["motion:scene_11_rsi_kernel"],
                kernel_s,
                fit_duration=True,
            ),
            VideoSegmentSpec(
                "rsi_bench_terminal",
                ["motion:scene_11_rsi_bench"],
                bench_s,
                fit_duration=True,
            ),
        ]
    elif sid == "scene_12":
        plan.segments = [
            VideoSegmentSpec(
                "rsi_night_terminal",
                ["motion:scene_12_rsi_night"],
                dur,
                fit_duration=True,
            )
        ]
    elif sid == "scene_13":
        plan.mode = "concat"
        si_s = round(dur * 0.54, 3)
        build_s = round(dur - si_s, 3)
        plan.segments = [
            VideoSegmentSpec("si_ui", ["ui:scene_13_si.mp4"], si_s),
            VideoSegmentSpec(
                "self_build_ui",
                ["ui:scene_13_build.mp4"],
                build_s,
                xfade_in_s=0.24,
            ),
        ]
    elif sid == "scene_14":
        plan.segments = [
            VideoSegmentSpec("nodes_library_ui", ["ui:scene_14_nodes_library.mp4"], dur)
        ]
        plan.overlays = [
            OverlaySpec("chapter_tag_03", ["overlay:overlay_chapter_03"], 0.0, 2.4),
            OverlaySpec(
                "code_pill_sandbox",
                ["overlay:overlay_code_pill"],
                round(dur * 0.68, 3),
                min(4.5, round(dur * 0.30, 3)),
            ),
        ]
    elif sid == "scene_15":
        plan.segments = [VideoSegmentSpec("nodes_edit_ui", ["ui:scene_15_nodes_edit.mp4"], dur)]
    elif sid == "scene_16":
        plan.segments = [VideoSegmentSpec("nodes_visual_ui", ["ui:scene_16_nodes_visual.mp4"], dur)]
    elif sid == "scene_17":
        plan.segments = [VideoSegmentSpec("node_pins_ui", ["ui:scene_17_node_pins.mp4"], dur)]
    elif sid == "scene_18":
        # tour_card.html already bakes ChapterTag 04 · QUICK TOUR cleanly into scene_18_tour_card.
        plan.mode = "tour_card"
        plan.segments = [VideoSegmentSpec("tour_18_ui", ["ui:scene_18_tour_ui.mp4"], dur)]
        plan.tour_overlay_candidates = [
            "motion:scene_18_tour_card",
            "overlay:scene_18_tour_card",
        ]
    elif sid == "scene_19":
        plan.mode = "tour_card"
        plan.segments = [VideoSegmentSpec("tour_19_ui", ["ui:scene_19_tour_ui.mp4"], dur)]
        plan.tour_overlay_candidates = [
            "motion:scene_19_tour_card",
            "overlay:scene_19_tour_card",
        ]
    elif sid == "scene_20":
        plan.mode = "tour_card"
        if factory_verdict == "render-ok":
            plan.segments = [VideoSegmentSpec("tour_20_ui", ["ui:scene_20_tour_ui.mp4"], dur)]
        else:
            part1_s = round(dur * 0.60, 3)
            part2_s = round(dur - part1_s, 3)
            plan.segments = [
                VideoSegmentSpec(
                    "tour_20_plugins_mkt",
                    ["ui:scene_20_tour_ui_part1.mp4", "ui:scene_20_tour_ui.mp4"],
                    part1_s,
                ),
                VideoSegmentSpec(
                    "tour_20_factory_fallback",
                    ["motion:scene_20_factory_fallback"],
                    part2_s,
                    fit_duration=True,
                ),
            ]
        plan.tour_overlay_candidates = [
            "motion:scene_20_tour_card",
            "overlay:scene_20_tour_card",
        ]
    elif sid == "scene_21":
        # terminal_renderer.html already bakes ChapterTag 05 · GET STARTED into scene_21_install.
        plan.segments = [
            VideoSegmentSpec(
                "install_terminal",
                ["motion:scene_21_install"],
                dur,
                fit_duration=True,
            )
        ]
    elif sid == "scene_22":
        plan.segments = [
            VideoSegmentSpec(
                "cta_links",
                ["motion:scene_22_cta_links"],
                dur,
                fit_duration=True,
            )
        ]
    elif sid == "scene_23":
        plan.segments = [
            VideoSegmentSpec(
                "coda_c1",
                ["motion:scene_23_coda"],
                dur,
                fit_duration=True,
            )
        ]
    elif sid == "scene_24":
        plan.segments = [
            VideoSegmentSpec(
                "logo_sting",
                ["motion:scene_24_sting"],
                dur,
                fit_duration=True,
            )
        ]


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
                "x=(w-text_w)/2:y=(h-text_h)/2"
            ),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            str(out_path),
        ]
    )
    return out_path


def _normalize_segment(
    src_path: Path,
    out_path: Path,
    *,
    target_duration_s: float,
    speed_factor: float,
    fps: int,
    fit_duration: bool = False,
    width: int = CANVAS_W,
    height: int = CANVAS_H,
) -> Path:
    """Conform one video clip to exact WxH, 60fps, speed_factor, and target_duration_s."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    src_dur = max(0.05, _probe_duration(src_path))
    effective_speed = speed_factor
    if fit_duration and target_duration_s > 0.05:
        ratio = src_dur / target_duration_s
        if 0.65 <= ratio <= 1.60 and abs(ratio - 1.0) > 0.01:
            effective_speed = ratio
    eff_dur = src_dur / max(0.1, effective_speed)
    filters: list[str] = []
    if abs(effective_speed - 1.0) > 0.01:
        filters.append(f"setpts=PTS/{effective_speed:.4f}")
    filters.extend(
        [
            f"fps={fps}",
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos",
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=#0A0A0A",
            "setsar=1",
        ]
    )
    if eff_dur + 0.02 < target_duration_s:
        pad_s = target_duration_s - eff_dur + 0.1
        filters.append(f"tpad=stop_mode=clone:stop_duration={pad_s:.4f}")
    filters.append(f"trim=duration={target_duration_s:.6f}")
    filters.append("setpts=PTS-STARTPTS")

    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_path),
            "-an",
            "-vf",
            ",".join(filters),
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "15",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            str(out_path),
        ]
    )
    return out_path


def _concat_segments(
    seg_paths: list[tuple[Path, float, float]],
    out_path: Path,
    *,
    fps: int,
) -> Path:
    """Concatenate normalized scene segments cleanly (hard cuts or selective xfade)."""
    if len(seg_paths) == 1:
        if seg_paths[0][0] != out_path:
            out_path.write_bytes(seg_paths[0][0].read_bytes())
        return out_path

    has_xfade = any(xf > 0.0 for _, _, xf in seg_paths[1:])
    if not has_xfade:
        list_file = out_path.with_suffix(".concat.txt")
        lines = [f"file '{p.as_posix()}'" for p, _, _ in seg_paths]
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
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
                    str(list_file),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "fast",
                    "-crf",
                    "15",
                    "-pix_fmt",
                    "yuv420p",
                    "-r",
                    str(fps),
                    str(out_path),
                ]
            )
        finally:
            list_file.unlink(missing_ok=True)
        return out_path

    # Chain xfade between segments (e.g. scene_13 240ms cross-cut).
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    for p, _, _ in seg_paths:
        cmd.extend(["-i", str(p)])
    filter_parts: list[str] = []
    cur_label = "[0:v]"
    cur_dur = seg_paths[0][1]
    for idx in range(1, len(seg_paths)):
        _, seg_dur, xf_s = seg_paths[idx]
        fade_s = max(0.04, xf_s) if xf_s > 0 else 0.001
        offset = max(0.0, cur_dur - fade_s)
        next_label = f"[vxf{idx}]"
        filter_parts.append(
            f"{cur_label}[{idx}:v]xfade=transition=fade:duration={fade_s:.4f}:offset={offset:.4f}{next_label}"
        )
        cur_label = next_label
        cur_dur = offset + seg_dur
    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            cur_label,
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "15",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            str(out_path),
        ]
    )
    _run_ffmpeg(cmd)
    return out_path


def _scene_input_paths(scene_dict: dict[str, Any]) -> list[Path]:
    paths: list[Path] = []
    for seg in scene_dict.get("segments", []):
        resolved = seg.get("resolved_path")
        if resolved:
            paths.append(Path(resolved))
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


def _scene_fingerprint(
    scene_dict: dict[str, Any], *, fps: int, extra_tail_s: float
) -> dict[str, Any]:
    return {
        "scene_id": scene_dict["scene_id"],
        "mode": scene_dict["mode"],
        "fps": fps,
        "total_duration_s": float(scene_dict["total_duration_s"]),
        "extra_tail_s": round(float(extra_tail_s), 6),
        "segments": [
            {
                "role": seg.get("role"),
                "target_duration_s": float(seg.get("target_duration_s", 0.0)),
                "speed_factor": float(seg.get("speed_factor", 1.0)),
                "fit_duration": bool(seg.get("fit_duration", False)),
                "xfade_in_s": float(seg.get("xfade_in_s", 0.0)),
                "file": _stat_sig(seg.get("resolved_path")),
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
    extra_tail_s: float,
) -> bool:
    """Return True when final_scene_mp4 already reflects all current scene inputs."""
    if not final_scene_mp4.is_file() or final_scene_mp4.stat().st_size < 10_000:
        return False
    inputs = _scene_input_paths(scene_dict)
    if not inputs or any(not p.is_file() for p in inputs):
        return False

    meta_path = final_scene_mp4.with_suffix(".meta.json")
    expected_fp = _scene_fingerprint(scene_dict, fps=fps, extra_tail_s=extra_tail_s)
    if meta_path.is_file():
        return load_json_optional(meta_path) == expected_fp

    # Fallback for pre-existing intermediates produced before sidecar metadata existed:
    # require output mtime >= newest input mtime and duration within 3 frames (0.05s).
    out_mtime = final_scene_mp4.stat().st_mtime
    newest_input = max(p.stat().st_mtime for p in inputs)
    if out_mtime < newest_input:
        return False
    expected_dur = float(scene_dict["total_duration_s"]) + float(extra_tail_s)
    probed = _probe_duration(final_scene_mp4)
    return abs(probed - expected_dur) <= 0.05


def render_scene_video(
    scene_dict: dict[str, Any],
    *,
    work_dir: Path,
    fps: int,
    allow_placeholders: bool,
    extra_tail_s: float = 0.0,
) -> Path:
    """Composite one complete scene to 1920x1080/60fps H.264 intermediate."""
    sid = scene_dict["scene_id"]
    total_dur = float(scene_dict["total_duration_s"]) + extra_tail_s
    scene_dir = work_dir / "scenes" / sid
    scene_dir.mkdir(parents=True, exist_ok=True)
    final_scene_mp4 = work_dir / "scenes" / f"{sid}.mp4"
    meta_path = final_scene_mp4.with_suffix(".meta.json")

    mode = scene_dict["mode"]
    segments = scene_dict["segments"]
    is_tour = mode == "tour_card"
    seg_w = TOUR_WINDOW_W if is_tour else CANVAS_W
    seg_h = TOUR_WINDOW_H if is_tour else CANVAS_H

    norm_segments: list[tuple[Path, float, float]] = []
    for idx, seg in enumerate(segments):
        seg_dur = float(seg["target_duration_s"])
        if idx == len(segments) - 1 and extra_tail_s > 0:
            seg_dur += extra_tail_s
        xf_in = float(seg.get("xfade_in_s", 0.0))
        if idx > 0 and xf_in > 0:
            # Extend prior segment by half overlap so final scene duration stays exact.
            seg_dur += xf_in
        resolved = seg.get("resolved_path")
        seg_out = scene_dir / f"seg_{idx:02d}_{seg['role']}.mp4"
        if resolved and Path(resolved).is_file():
            _normalize_segment(
                Path(resolved),
                seg_out,
                target_duration_s=seg_dur,
                speed_factor=float(seg.get("speed_factor", 1.0)),
                fit_duration=bool(seg.get("fit_duration", False)),
                fps=fps,
                width=seg_w,
                height=seg_h,
            )
        elif allow_placeholders:
            _render_placeholder_clip(seg_out, seg_dur, f"{sid} · {seg['role']}", fps)
            if is_tour:
                resized = scene_dir / f"seg_{idx:02d}_tour_fit.mp4"
                _normalize_segment(
                    seg_out,
                    resized,
                    target_duration_s=seg_dur,
                    speed_factor=1.0,
                    fps=fps,
                    width=seg_w,
                    height=seg_h,
                )
                seg_out = resized
        else:
            raise FileNotFoundError(
                f"Missing video asset for {sid}/{seg['role']}. Searched: {seg['candidates']}"
            )
        norm_segments.append((seg_out, seg_dur, xf_in))

    base_clip = scene_dir / "base.mp4"
    _concat_segments(norm_segments, base_clip, fps=fps)

    # For TourCard scenes (scene_18, scene_19, scene_20), place the 1180x790 live clip at
    # (x=48, y=140) on #0A0A0A and composite the alpha tour_card overlay directly on top.
    if is_tour:
        tour_placed = scene_dir / "tour_composed.mp4"
        tour_ov = scene_dict.get("tour_overlay_path")
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x0A0A0A:s={CANVAS_W}x{CANVAS_H}:r={fps}:d={total_dur:.6f}",
            "-i",
            str(base_clip),
        ]
        if tour_ov and Path(tour_ov).is_file():
            cmd.extend(["-i", str(tour_ov)])
            fc = (
                f"[0:v][1:v]overlay=x={TOUR_WINDOW_X}:y={TOUR_WINDOW_Y}:shortest=1[bg_ui];"
                f"[2:v]fps={fps},format=rgba[tc];"
                "[bg_ui][tc]overlay=x=0:y=0:eof_action=repeat:shortest=1[vout]"
            )
        else:
            log.warning(
                "TourCard alpha overlay missing for %s; rendering left window on matte canvas.", sid
            )
            fc = f"[0:v][1:v]overlay=x={TOUR_WINDOW_X}:y={TOUR_WINDOW_Y}:shortest=1[vout]"
        cmd.extend(
            [
                "-filter_complex",
                fc,
                "-map",
                "[vout]",
                "-t",
                f"{total_dur:.6f}",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "15",
                "-pix_fmt",
                "yuv420p",
                "-r",
                str(fps),
                str(tour_placed),
            ]
        )
        _run_ffmpeg(cmd)
        base_clip = tour_placed

    # Stack any resolved transparent overlays (ChapterTag, SpeedBadge, HighlightBar, CodePill).
    active_overlays = [
        ov
        for ov in scene_dict.get("overlays", [])
        if ov.get("resolved_path") and Path(ov["resolved_path"]).is_file()
    ]
    if not active_overlays:
        # Enforce exact frame duration on final scene intermediate.
        _normalize_segment(
            base_clip,
            final_scene_mp4,
            target_duration_s=total_dur,
            speed_factor=1.0,
            fps=fps,
        )
        meta_path.write_text(
            json.dumps(_scene_fingerprint(scene_dict, fps=fps, extra_tail_s=extra_tail_s)) + "\n",
            encoding="utf-8",
        )
        return final_scene_mp4

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(base_clip)]
    for ov in active_overlays:
        ov_path = Path(ov["resolved_path"])
        if ov_path.suffix.lower() == ".png":
            cmd.extend(["-loop", "1", "-t", f"{float(ov['duration_s']):.4f}", "-i", str(ov_path)])
        else:
            cmd.extend(["-i", str(ov_path)])

    filter_lines: list[str] = ["[0:v]format=yuv420p[v0]"]
    cur = "[v0]"
    for idx, ov in enumerate(active_overlays, start=1):
        start_s = float(ov["start_s"])
        dur_s = float(ov["duration_s"])
        end_s = start_s + dur_s
        ov_lbl = f"[ov{idx}]"
        out_lbl = f"[v{idx}]"
        filter_lines.append(
            f"[{idx}:v]fps={fps},format=rgba,setpts=PTS-STARTPTS+{start_s:.4f}/TB{ov_lbl}"
        )
        filter_lines.append(
            f"{cur}{ov_lbl}overlay=x=0:y=0:eof_action=pass:enable='between(t,{start_s:.4f},{end_s:.4f})'{out_lbl}"
        )
        cur = out_lbl

    filter_lines.append(f"{cur}trim=duration={total_dur:.6f},setpts=PTS-STARTPTS[vfinal]")
    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_lines),
            "-map",
            "[vfinal]",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "15",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            str(final_scene_mp4),
        ]
    )
    _run_ffmpeg(cmd)
    meta_path.write_text(
        json.dumps(_scene_fingerprint(scene_dict, fps=fps, extra_tail_s=extra_tail_s)) + "\n",
        encoding="utf-8",
    )
    return final_scene_mp4


def stitch_master_video(
    scene_entries: list[tuple[dict[str, Any], Path]],
    out_video: Path,
    *,
    fps: int,
) -> Path:
    """Stitch all 24 scene intermediates with hard cuts + the 5 storyboard soft transitions."""
    if len(scene_entries) == 1:
        out_video.parent.mkdir(parents=True, exist_ok=True)
        out_video.write_bytes(scene_entries[0][1].read_bytes())
        return out_video

    # Group contiguous scenes connected by xfade into short chunks, then concat chunks cleanly.
    chunks: list[list[tuple[dict[str, Any], Path]]] = []
    cur_chunk: list[tuple[dict[str, Any], Path]] = [scene_entries[0]]
    for prev_pair, cur_pair in zip(scene_entries, scene_entries[1:], strict=False):
        prev_trans = prev_pair[0].get("transition_out", "cut")
        prev_trans_s = float(prev_pair[0].get("transition_out_s", 0.0))
        if prev_trans != "cut" and prev_trans_s > 0.0:
            cur_chunk.append(cur_pair)
        else:
            chunks.append(cur_chunk)
            cur_chunk = [cur_pair]
    chunks.append(cur_chunk)

    chunk_files: list[Path] = []
    chunk_dir = out_video.parent / "chunks"
    chunk_dir.mkdir(parents=True, exist_ok=True)

    for c_idx, chunk in enumerate(chunks):
        if len(chunk) == 1:
            chunk_files.append(chunk[0][1])
            continue
        c_out = chunk_dir / f"chunk_{c_idx:02d}.mp4"
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        for _, path in chunk:
            cmd.extend(["-i", str(path)])
        parts: list[str] = []
        cur_lbl = "[0:v]"
        acc_dur = float(chunk[0][0]["total_duration_s"])
        for j in range(1, len(chunk)):
            prev_sc = chunk[j - 1][0]
            trans_kind = str(prev_sc.get("transition_out", "fade"))
            trans_s = float(prev_sc.get("transition_out_s", 0.22))
            offset = acc_dur
            nxt_lbl = f"[cx{j}]"
            parts.append(
                f"{cur_lbl}[{j}:v]xfade=transition={trans_kind}:duration={trans_s:.4f}:offset={offset:.4f}{nxt_lbl}"
            )
            cur_lbl = nxt_lbl
            acc_dur += float(chunk[j][0]["total_duration_s"])
        cmd.extend(
            [
                "-filter_complex",
                ";".join(parts),
                "-map",
                cur_lbl,
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "15",
                "-pix_fmt",
                "yuv420p",
                "-r",
                str(fps),
                str(c_out),
            ]
        )
        _run_ffmpeg(cmd)
        chunk_files.append(c_out)

    concat_list = out_video.with_suffix(".master.concat.txt")
    concat_list.write_text(
        "\n".join(f"file '{p.as_posix()}'" for p in chunk_files) + "\n",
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
    """Encode final broadcast H.264 High Profile + copy mastered 48 kHz AAC with +faststart."""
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
        extra_tail = float(sc["transition_out_s"]) if sc["transition_out"] != "cut" else 0.0
        cached_mp4 = args.work_dir / "scenes" / f"{sc['scene_id']}.mp4"
        if reuse_enabled and _can_reuse_scene_video(
            sc, cached_mp4, fps=args.fps, extra_tail_s=extra_tail
        ):
            reused_count += 1
            log.info(
                "Reusing up-to-date %s (%.2fs, inputs unchanged)",
                sc["scene_id"],
                sc["total_duration_s"],
            )
            rendered_pairs.append((sc, cached_mp4))
            continue

        log.info(
            "Compositing %s (%.2fs, mode=%s, transition_out=%s)...",
            sc["scene_id"],
            sc["total_duration_s"],
            sc["mode"],
            sc["transition_out"],
        )
        sc_mp4 = render_scene_video(
            sc,
            work_dir=args.work_dir,
            fps=args.fps,
            allow_placeholders=args.allow_placeholders,
            extra_tail_s=extra_tail,
        )
        rendered_pairs.append((sc, sc_mp4))

    log.info(
        "Scene intermediates ready: %d reused, %d freshly rendered.",
        reused_count,
        len(rendered_pairs) - reused_count,
    )

    master_video_only = args.work_dir / "master_video_only.mp4"
    log.info("Stitching all %d scenes into master video stream...", len(rendered_pairs))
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
