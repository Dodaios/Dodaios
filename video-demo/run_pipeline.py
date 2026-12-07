"""Single reproducible CLI orchestrator for the Dodaios Official Demo Video pipeline.

Executes any individual stage or an end-to-end 1080p/60fps BT.709 build
sequentially (avoiding concurrent Chromium/FFmpeg memory spikes on 2-vCPU VMs):

    python video-demo/run_pipeline.py --stage visual-all
    python video-demo/run_pipeline.py --stage preview
    python video-demo/run_pipeline.py --stage ui --scene scene_15
    python video-demo/run_pipeline.py --stage assemble --scene scene_15
    python video-demo/run_pipeline.py --dry-run

Stages:
    music          Synthesize underscore bed, outro sting, and UI SFX WAVs
    tts            Synthesize & master scene_01..scene_23 narration WAVs
    seed           Seed zero-spend local Dodaios demo state under /tmp/dodaios-video-demo
    verify-routes  Capture and verify every storyboard UI route via Playwright
    motion         Render deterministic 60fps BT.709 motion graphics, terminals & alpha overlays
    ui             Capture deterministic 60fps BT.709 live UI clips from the local demo server
    assemble       Single-pass BT.709 video compositing, duck/loudnorm audio & broadcast MP4 mux
    preview        Encode <18.5 MB 1080p/30fps preview MP4 & extract flat #0A0A0A poster.jpg
    verify         Probe master, preview & poster specs (1080p60 BT.709, loudness, zero dead air)
    visual-all     Run motion -> ui -> assemble -> preview -> verify WITHOUT touching audio/
    all            Run full pipeline (music -> tts -> seed -> verify-routes -> visual-all)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

WORKTREE_ROOT = Path(__file__).resolve().parents[1]
VIDEO_DEMO_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = VIDEO_DEMO_DIR / "scripts"

for _p in (str(WORKTREE_ROOT), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from demo_server import DEFAULT_PORT, PLAYWRIGHT_BROWSERS_PATH, demo_python  # noqa: E402

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

BUILD_ROOT = Path(tempfile.gettempdir()) / "dodaios-video-build"
SACRED_AUDIO_DIR = BUILD_ROOT / "audio"
FINAL_OUTPUT_MP4 = VIDEO_DEMO_DIR / "output" / "dodaios-official-demo.mp4"
FINAL_PREVIEW_MP4 = VIDEO_DEMO_DIR / "output" / "dodaios-official-demo-preview.mp4"
FINAL_POSTER_JPG = VIDEO_DEMO_DIR / "output" / "poster.jpg"
PREVIEW_MAX_BYTES = 18_500_000

ALL_STAGE_ORDER: tuple[str, ...] = (
    "music",
    "tts",
    "seed",
    "verify-routes",
    "motion",
    "ui",
    "assemble",
    "preview",
    "verify",
)
VISUAL_STAGE_ORDER: tuple[str, ...] = (
    "motion",
    "ui",
    "assemble",
    "preview",
    "verify",
)
VALID_STAGES: tuple[str, ...] = ("all", "visual-all", *ALL_STAGE_ORDER)

# Map each storyboard scene to its exact redesigned render_motion_clips.py CLIP_REGISTRY IDs.
MOTION_TARGETS_BY_SCENE: dict[str, list[str]] = {
    "scene_01": ["scene_01_pain"],
    "scene_02": ["scene_02_os_parity", "scene_02_no_markup"],
    "scene_03": [
        "scene_03_p2_verify",
        "pillar_01",
        "pillar_02",
        "pillar_03",
        "pillar_04",
        "pillar_05",
    ],
    "scene_04": ["scene_04_arch"],
    "scene_05": ["scene_05_constellation"],
    "scene_07": ["overlay_speed_x3"],
    "scene_09": ["scene_09_verify_rules", "scene_09_rsi_report"],
    "scene_11": ["scene_11_rsi_kernel", "scene_11_rsi_bench"],
    "scene_12": ["scene_12_rsi_night"],
    "scene_18": ["scene_18_tour_card"],
    "scene_19": ["scene_19_tour_card"],
    "scene_20": ["scene_20_tour_card", "scene_20_factory_fallback"],
    "scene_21": ["scene_21_install"],
    "scene_22": ["scene_22_cta_links"],
    "scene_23": ["scene_23_coda"],
    "scene_24": ["scene_24_sting"],
}

UI_SCENES: frozenset[str] = frozenset(
    {
        "scene_01",
        "scene_02",
        "scene_03",
        "scene_06",
        "scene_07",
        "scene_08",
        "scene_10",
        "scene_13",
        "scene_14",
        "scene_15",
        "scene_16",
        "scene_17",
        "scene_18",
        "scene_19",
        "scene_20",
    }
)

EXPECTED_AUDIO_FILES: tuple[str, ...] = (
    *(f"scene_{i:02d}.wav" for i in range(1, 24)),
    "sting_outro.wav",
    "underscore_bed.wav",
    "sfx/alert_c1.wav",
    "sfx/card_tick.wav",
    "sfx/click.wav",
    "sfx/keytick.wav",
    "sfx/snap.wav",
    "sfx/speed_hum.wav",
)


def _stage_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(WORKTREE_ROOT)
    env["PLAYWRIGHT_BROWSERS_PATH"] = PLAYWRIGHT_BROWSERS_PATH
    env["PYTHONUTF8"] = "1"
    return env


def _run_step(label: str, cmd: list[str], *, dry_note: str | None = None) -> int:
    print(f"\n=== [{label}] ===", flush=True)
    if dry_note:
        print(f"  (dry-run) {dry_note}", flush=True)
        print(f"  cmd: {' '.join(cmd)}", flush=True)
        return 0

    print(f"  $ {' '.join(cmd)}", flush=True)
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(WORKTREE_ROOT),
        env=_stage_env(),
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    elapsed = time.perf_counter() - t0
    if proc.returncode != 0:
        print(
            f"  [FAILED] {label} exited with code {proc.returncode} after {elapsed:.1f}s",
            flush=True,
        )
        return proc.returncode
    print(f"  [OK] {label} finished in {elapsed:.1f}s", flush=True)
    return 0


def _verify_sacred_audio_intact(audio_dir: Path = SACRED_AUDIO_DIR) -> list[str]:
    """Read-only check confirming all 31 expected 48 kHz PCM audio WAVs exist and are intact."""
    issues: list[str] = []
    for rel in EXPECTED_AUDIO_FILES:
        wav_path = audio_dir / rel
        if not wav_path.is_file() or wav_path.stat().st_size <= 44:
            issues.append(f"Missing or empty audio file: {wav_path}")
            continue
        try:
            with wave.open(str(wav_path), "rb") as wf:
                if wf.getframerate() != 48000 or wf.getnframes() == 0:
                    issues.append(
                        f"Invalid audio stream in {wav_path}: "
                        f"sr={wf.getframerate()}, frames={wf.getnframes()}"
                    )
        except (OSError, wave.Error) as exc:
            issues.append(f"Corrupt WAV {wav_path}: {exc}")
    return issues


def _ffprobe_media(path: Path) -> dict[str, Any]:
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            (
                "format=duration,size:"
                "stream=codec_type,codec_name,duration,width,height,r_frame_rate,nb_frames,"
                "pix_fmt,color_space,color_primaries,color_transfer,color_range,"
                "sample_rate,channels"
            ),
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    if probe.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {probe.stderr.strip()}")
    return json.loads(probe.stdout)


def _measure_loudnorm(media_path: Path) -> dict[str, Any]:
    """Run FFmpeg EBU R128 loudnorm measurement pass and parse its JSON block."""
    ln = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(media_path),
            "-vn",
            "-af",
            "loudnorm=I=-14:TP=-1.0:LRA=7:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    ln_match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", ln.stderr, re.DOTALL)
    return json.loads(ln_match.group(0)) if ln_match else {}


def _verify_final_mp4(
    mp4_path: Path,
    *,
    dry_run: bool,
    preview_path: Path | None = None,
    poster_path: Path | None = None,
) -> int:
    print("\n=== [verify] ===", flush=True)
    if dry_run:
        tools = {tool: bool(shutil.which(tool)) for tool in ("ffmpeg", "ffprobe", "sox")}
        scripts = {
            name: (SCRIPTS_DIR / name).is_file()
            for name in (
                "generate_music.py",
                "generate_voiceover.py",
                "seed_demo_instance.py",
                "demo_server.py",
                "verify_demo_routes.py",
                "render_motion_clips.py",
                "capture_ui_clips.py",
                "assemble_video.py",
            )
        }
        payload = {
            "mode": "dry-run",
            "python": demo_python(),
            "worktree": str(WORKTREE_ROOT),
            "target_mp4": str(mp4_path),
            "mp4_exists": mp4_path.is_file(),
            "preview_mp4": str(preview_path) if preview_path else None,
            "preview_exists": bool(preview_path and preview_path.is_file()),
            "poster_jpg": str(poster_path) if poster_path else None,
            "poster_exists": bool(poster_path and poster_path.is_file()),
            "toolchain": tools,
            "scripts_present": scripts,
        }
        print(json.dumps(payload, indent=2), flush=True)
        missing_tools = [t for t, ok in tools.items() if not ok]
        if missing_tools:
            print(f"  [ERROR] Missing required system tools: {missing_tools}", flush=True)
            return 1
        return 0

    if not mp4_path.is_file():
        print(
            f"  [ERROR] Final MP4 not found at {mp4_path}. Run --stage assemble first.", flush=True
        )
        return 1

    try:
        info = _ffprobe_media(mp4_path)
    except RuntimeError as exc:
        print(f"  [ERROR] {exc}", flush=True)
        return 1

    streams = info.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})
    dur_s = float(info.get("format", {}).get("duration", 0.0))
    size_bytes = int(info.get("format", {}).get("size", 0))
    size_mb = size_bytes / (1024 * 1024)
    m_v_raw = v_stream.get("duration")
    m_a_raw = a_stream.get("duration")
    m_v_dur = float(m_v_raw) if m_v_raw is not None else dur_s
    m_a_dur = float(m_a_raw) if m_a_raw is not None else dur_s
    m_av_diff = abs(m_v_dur - m_a_dur)

    # Check for dead air (silence longer than 0.35s below -55 dBFS, excluding final 0.5s fade-out).
    sil = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(mp4_path),
            "-vn",
            "-af",
            "silencedetect=noise=-55dB:d=0.35",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    sil_starts = [float(m) for m in re.findall(r"silence_start:\s*([0-9.]+)", sil.stderr)]
    internal_silences = [t for t in sil_starts if t < max(0.0, dur_s - 0.5)]

    # Measure integrated broadcast loudness via loudnorm analysis pass.
    loudness = _measure_loudnorm(mp4_path)

    summary: dict[str, Any] = {
        "file": str(mp4_path),
        "duration_s": round(dur_s, 3),
        "av_duration_diff_s": round(m_av_diff, 4),
        "size_bytes": size_bytes,
        "size_mb": round(size_mb, 2),
        "video": {
            "codec": v_stream.get("codec_name"),
            "width": v_stream.get("width"),
            "height": v_stream.get("height"),
            "fps": v_stream.get("r_frame_rate"),
            "nb_frames": v_stream.get("nb_frames"),
            "pix_fmt": v_stream.get("pix_fmt"),
            "color_space": v_stream.get("color_space"),
            "color_primaries": v_stream.get("color_primaries"),
            "color_transfer": v_stream.get("color_transfer"),
            "color_range": v_stream.get("color_range"),
        },
        "audio": {
            "codec": a_stream.get("codec_name"),
            "sample_rate": a_stream.get("sample_rate"),
            "channels": a_stream.get("channels"),
            "integrated_lufs": loudness.get("input_i"),
            "true_peak_dbtp": loudness.get("input_tp"),
            "lra_lu": loudness.get("input_lra"),
            "internal_dead_air_events": internal_silences,
        },
    }

    checks_failed: list[str] = []
    if v_stream.get("width") != 1920 or v_stream.get("height") != 1080:
        checks_failed.append(
            f"Expected 1920x1080 video, got {v_stream.get('width')}x{v_stream.get('height')}"
        )
    if v_stream.get("r_frame_rate") != "60/1":
        checks_failed.append(f"Expected 60/1 fps master, got {v_stream.get('r_frame_rate')}")
    if v_stream.get("codec_name") != "h264" or v_stream.get("pix_fmt") != "yuv420p":
        checks_failed.append(
            f"Expected h264/yuv420p, got {v_stream.get('codec_name')}/{v_stream.get('pix_fmt')}"
        )
    for cs_key in ("color_space", "color_primaries", "color_transfer"):
        if v_stream.get(cs_key) != "bt709":
            checks_failed.append(f"Expected {cs_key}=bt709, got {v_stream.get(cs_key)!r}")
    if a_stream.get("codec_name") != "aac" or str(a_stream.get("sample_rate")) != "48000":
        checks_failed.append(
            f"Expected aac 48000Hz, got {a_stream.get('codec_name')} {a_stream.get('sample_rate')}"
        )
    if m_v_raw is None or m_a_raw is None:
        checks_failed.append("Could not read per-stream video/audio duration on Master MP4.")
    elif m_av_diff > 0.05:
        checks_failed.append(
            f"Master A/V stream duration mismatch {m_av_diff:.4f}s exceeds 0.05s limit."
        )

    raw_i = loudness.get("input_i")
    if raw_i is None:
        checks_failed.append("Could not measure integrated_lufs via loudnorm.")
    else:
        try:
            i_val = float(raw_i)
        except (TypeError, ValueError):
            checks_failed.append(f"Invalid integrated_lufs value: {raw_i!r}")
        else:
            if not (-14.5 <= i_val <= -13.5):
                checks_failed.append(
                    f"Integrated loudness {i_val:.2f} LUFS outside -14.0 +/- 0.5 LUFS target."
                )

    raw_tp = loudness.get("input_tp")
    if raw_tp is None:
        checks_failed.append("Could not measure audio true_peak_dbtp via loudnorm.")
    else:
        try:
            tp_val = float(raw_tp)
        except (TypeError, ValueError):
            checks_failed.append(f"Invalid audio true_peak_dbtp value: {raw_tp!r}")
        else:
            if tp_val > -1.0:
                checks_failed.append(
                    f"Audio true peak {tp_val:+.2f} dBTP exceeds -1.0 dBTP broadcast ceiling."
                )
    if internal_silences:
        checks_failed.append(f"Detected internal dead-air silences at: {internal_silences}")

    # Verify compact preview MP4 if provided and present.
    if preview_path is not None:
        if not preview_path.is_file():
            checks_failed.append(f"Preview MP4 missing at {preview_path}. Run --stage preview.")
        else:
            p_info = _ffprobe_media(preview_path)
            p_streams = p_info.get("streams", [])
            pv = next((s for s in p_streams if s.get("codec_type") == "video"), {})
            pa = next((s for s in p_streams if s.get("codec_type") == "audio"), {})
            p_bytes = int(p_info.get("format", {}).get("size", 0))
            p_v_raw = pv.get("duration")
            p_a_raw = pa.get("duration")
            p_v_dur = float(p_v_raw) if p_v_raw is not None else 0.0
            p_a_dur = float(p_a_raw) if p_a_raw is not None else 0.0
            p_av_diff = abs(p_v_dur - p_a_dur)
            p_loudness = _measure_loudnorm(preview_path)
            summary["preview"] = {
                "file": str(preview_path),
                "size_bytes": p_bytes,
                "size_mb": round(p_bytes / (1024 * 1024), 2),
                "width": pv.get("width"),
                "height": pv.get("height"),
                "fps": pv.get("r_frame_rate"),
                "nb_frames": pv.get("nb_frames"),
                "pix_fmt": pv.get("pix_fmt"),
                "color_space": pv.get("color_space"),
                "audio_codec": pa.get("codec_name"),
                "audio_sample_rate": pa.get("sample_rate"),
                "av_duration_diff_s": round(p_av_diff, 4),
                "integrated_lufs": p_loudness.get("input_i"),
                "true_peak_dbtp": p_loudness.get("input_tp"),
                "lra_lu": p_loudness.get("input_lra"),
            }
            if p_bytes >= PREVIEW_MAX_BYTES:
                checks_failed.append(
                    f"Preview MP4 size {p_bytes:,} bytes exceeds {PREVIEW_MAX_BYTES:,} byte limit."
                )
            if (
                pv.get("width") != 1920
                or pv.get("height") != 1080
                or pv.get("r_frame_rate") != "30/1"
            ):
                checks_failed.append(
                    f"Expected 1920x1080 30/1 preview, got "
                    f"{pv.get('width')}x{pv.get('height')} {pv.get('r_frame_rate')}"
                )
            if pv.get("color_space") != "bt709" or pv.get("pix_fmt") != "yuv420p":
                checks_failed.append(
                    f"Expected bt709/yuv420p preview, got "
                    f"{pv.get('color_space')}/{pv.get('pix_fmt')}"
                )
            if pa.get("codec_name") != "aac" or str(pa.get("sample_rate")) != "48000":
                checks_failed.append(
                    f"Expected aac 48000Hz preview audio, got "
                    f"{pa.get('codec_name')} {pa.get('sample_rate')}"
                )
            if p_v_raw is None or p_a_raw is None:
                checks_failed.append(
                    "Could not read per-stream video/audio duration on Preview MP4."
                )
            elif p_av_diff > 0.05:
                checks_failed.append(
                    f"Preview A/V stream duration mismatch {p_av_diff:.4f}s exceeds 0.05s limit."
                )
            p_raw_i = p_loudness.get("input_i")
            if p_raw_i is None:
                checks_failed.append("Could not measure preview integrated_lufs via loudnorm.")
            else:
                try:
                    p_i_val = float(p_raw_i)
                except (TypeError, ValueError):
                    checks_failed.append(f"Invalid preview integrated_lufs value: {p_raw_i!r}")
                else:
                    if not (-14.5 <= p_i_val <= -13.5):
                        checks_failed.append(
                            f"Preview integrated loudness {p_i_val:.2f} LUFS "
                            "outside -14.0 +/- 0.5 LUFS target."
                        )
            p_raw_tp = p_loudness.get("input_tp")
            if p_raw_tp is None:
                checks_failed.append("Could not measure preview true_peak_dbtp via loudnorm.")
            else:
                try:
                    p_tp_val = float(p_raw_tp)
                except (TypeError, ValueError):
                    checks_failed.append(f"Invalid preview true_peak_dbtp value: {p_raw_tp!r}")
                else:
                    if p_tp_val > -1.0:
                        checks_failed.append(
                            f"Preview true peak {p_tp_val:+.2f} dBTP "
                            "exceeds -1.0 dBTP broadcast ceiling."
                        )

    # Verify flat matte #0A0A0A poster.jpg if provided and present.
    if poster_path is not None:
        if not poster_path.is_file():
            checks_failed.append(f"Poster JPG missing at {poster_path}. Run --stage preview.")
        else:
            with Image.open(poster_path) as img:
                rgb = img.convert("RGB")
                pw, ph = rgb.size
                arr = np.asarray(rgb, dtype=np.float32)
            border = np.concatenate(
                [arr[:120, :, :].reshape(-1, 3), arr[-120:, :, :].reshape(-1, 3)], axis=0
            )
            bg_mean = [round(float(v), 2) for v in border.mean(axis=0)]
            bg_std = [round(float(v), 3) for v in border.std(axis=0)]
            summary["poster"] = {
                "file": str(poster_path),
                "size_bytes": poster_path.stat().st_size,
                "width": pw,
                "height": ph,
                "bg_mean_rgb": bg_mean,
                "bg_std_rgb": bg_std,
            }
            if (pw, ph) != (1920, 1080):
                checks_failed.append(f"Expected 1920x1080 poster.jpg, got {pw}x{ph}")
            if max(bg_std) > 1.5 or any(not (6.0 <= m <= 15.0) for m in bg_mean):
                checks_failed.append(
                    f"Poster outer background is not flat #0A0A0A (mean={bg_mean}, std={bg_std})"
                )

    print(json.dumps(summary, indent=2), flush=True)

    if checks_failed:
        for msg in checks_failed:
            print(f"  [FAIL] {msg}", flush=True)
        return 1
    print("  [OK] Broadcast master, preview, and poster checks passed.", flush=True)
    return 0


def run_stage(stage: str, args: argparse.Namespace) -> int:
    py = demo_python()
    scene: str | None = args.scene

    if stage == "music":
        cmd = [py, str(SCRIPTS_DIR / "generate_music.py")]
        return _run_step(
            "music",
            cmd,
            dry_note="Would synthesize underscore_bed.wav, sting_outro.wav, and UI SFX."
            if args.dry_run
            else None,
        )

    if stage == "tts":
        cmd = [py, str(SCRIPTS_DIR / "generate_voiceover.py")]
        if scene and scene != "scene_24":
            cmd.extend(["--only", scene])
        if args.force:
            cmd.append("--force")
        if args.dry_run:
            cmd.append("--dry-run")
        return _run_step("tts", cmd)

    if stage == "seed":
        cmd = [py, str(SCRIPTS_DIR / "seed_demo_instance.py")]
        return _run_step(
            "seed",
            cmd,
            dry_note="Would recreate zero-spend local demo state under /tmp/dodaios-video-demo."
            if args.dry_run
            else None,
        )

    if stage == "verify-routes":
        cmd = [
            py,
            str(SCRIPTS_DIR / "verify_demo_routes.py"),
            "--start-server",
            "--port",
            str(args.port),
        ]
        return _run_step(
            "verify-routes",
            cmd,
            dry_note="Would start DemoServer and verify all storyboard UI routes."
            if args.dry_run
            else None,
        )

    if stage == "motion":
        motion_script = SCRIPTS_DIR / "render_motion_clips.py"
        if not motion_script.is_file():
            msg = f"Motion renderer script not found at {motion_script}"
            if args.dry_run:
                print(f"\n=== [motion] ===\n  (dry-run warning) {msg}", flush=True)
                return 0
            print(f"  [ERROR] {msg}", flush=True)
            return 1
        if args.dry_run:
            return _run_step("motion", [py, str(motion_script), "--list"])
        cmd = [py, str(motion_script)]
        if scene:
            targets = MOTION_TARGETS_BY_SCENE.get(scene, [])
            if not targets:
                print(
                    f"\n=== [motion] ===\n  Skipping: {scene} has no motion clip targets.",
                    flush=True,
                )
                return 0
            cmd.extend(["--only", *targets])
        else:
            cmd.append("--all")
        return _run_step("motion", cmd)

    if stage == "ui":
        if scene and scene not in UI_SCENES:
            print(
                f"\n=== [ui] ===\n  Skipping: {scene} is a pure motion/terminal scene.", flush=True
            )
            return 0
        cmd = [py, str(SCRIPTS_DIR / "capture_ui_clips.py"), "--port", str(args.port)]
        if args.auto_server and not args.dry_run:
            cmd.append("--auto-server")
        if scene:
            cmd.extend(["--only", scene])
        else:
            cmd.append("--all")
        if args.force:
            cmd.append("--force")
        if args.dry_run:
            cmd.append("--dry-run")
        return _run_step("ui", cmd)

    if stage == "assemble":
        cmd = [py, str(SCRIPTS_DIR / "assemble_video.py"), "--out", str(args.out)]
        if scene:
            cmd.extend(["--scene", scene])
        if args.force:
            cmd.append("--force")
        if args.allow_placeholders:
            cmd.append("--allow-placeholders")
        if args.dry_run:
            cmd.append("--dry-run")
        return _run_step("assemble", cmd)

    if stage == "preview":
        if scene:
            print(
                f"\n=== [preview] ===\n  Skipping compact preview/poster for single scene {scene}.",
                flush=True,
            )
            return 0
        cmd = [
            py,
            str(SCRIPTS_DIR / "assemble_video.py"),
            "--preview-only",
            "--out",
            str(args.out),
            "--preview-out",
            str(args.preview_out),
            "--poster-out",
            str(args.poster_out),
        ]
        if args.dry_run:
            cmd.append("--dry-run")
        return _run_step("preview", cmd)

    if stage == "verify":
        target = (BUILD_ROOT / "previews" / f"{scene}.mp4") if scene else args.out
        return _verify_final_mp4(
            target,
            dry_run=args.dry_run,
            preview_path=None if scene else args.preview_out,
            poster_path=None if scene else args.poster_out,
        )

    raise ValueError(f"Unsupported stage: {stage}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="End-to-end reproducible build runner for the Dodaios Official Demo Video."
    )
    parser.add_argument(
        "--stage",
        choices=VALID_STAGES,
        default="all",
        help="Pipeline stage to execute (default: all; use visual-all to preserve audio/).",
    )
    parser.add_argument(
        "--scene",
        default=None,
        help="Optional single scene ID (e.g. scene_15) for rapid tweak & preview re-render.",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--out", type=Path, default=FINAL_OUTPUT_MP4)
    parser.add_argument("--preview-out", type=Path, default=FINAL_PREVIEW_MP4)
    parser.add_argument("--poster-out", type=Path, default=FINAL_POSTER_JPG)
    parser.add_argument(
        "--no-auto-server",
        dest="auto_server",
        action="store_false",
        help="Connect to an already-running local DemoServer instead of starting one.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force regeneration/re-encoding of existing stage outputs.",
    )
    parser.add_argument(
        "--allow-placeholders",
        action="store_true",
        help="Pass --allow-placeholders through to assemble_video.py for smoke tests.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate scripts, toolchain, manifests, and timeline without heavy rendering.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.scene and not re.fullmatch(r"scene_(?:0[1-9]|1[0-9]|2[0-4])", args.scene):
        raise ValueError(
            f"Invalid --scene value {args.scene!r}; expected scene_01 through scene_24."
        )

    if args.stage == "all":
        stages = list(ALL_STAGE_ORDER)
    elif args.stage == "visual-all":
        audio_issues = _verify_sacred_audio_intact()
        if audio_issues:
            print("  [ERROR] Cannot run --stage visual-all: audio/ pre-flight failed:", flush=True)
            for issue in audio_issues:
                print(f"    - {issue}", flush=True)
            return 1
        stages = list(VISUAL_STAGE_ORDER)
    else:
        stages = [args.stage]

    t_start = time.perf_counter()
    print(
        f"Dodaios Demo Video Pipeline | stages={stages} scene={args.scene or 'all'} "
        f"dry_run={args.dry_run}",
        flush=True,
    )
    for st in stages:
        rc = run_stage(st, args)
        if rc != 0:
            print(f"\nPipeline stopped at stage '{st}' (exit {rc}).", flush=True)
            return rc

    print(f"\nPipeline completed cleanly in {time.perf_counter() - t_start:.1f}s.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
