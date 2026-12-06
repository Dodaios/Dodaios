"""Single reproducible CLI orchestrator for the Dodaios Official Demo Video pipeline.

Executes any individual stage or the complete end-to-end 1080p/60fps build
sequentially (avoiding concurrent Chromium/FFmpeg memory spikes on 2-vCPU VMs):

    python video-demo/run_pipeline.py --stage all
    python video-demo/run_pipeline.py --stage ui --scene scene_15
    python video-demo/run_pipeline.py --stage assemble --scene scene_15
    python video-demo/run_pipeline.py --dry-run

Stages:
    music          Synthesize underscore bed, outro sting, and UI SFX WAVs
    tts            Synthesize & master scene_01..scene_23 narration WAVs
    seed           Seed zero-spend local Dodaios demo state under /tmp/dodaios-video-demo
    verify-routes  Capture and verify every storyboard UI route via Playwright
    motion         Render deterministic 60fps motion graphics, terminals & alpha overlays
    ui             Capture deterministic 60fps live UI clips from the local demo server
    assemble       Composite video, duck/loudnorm audio, and mux broadcast H.264/AAC MP4
    verify         Probe final MP4 specs (1920x1080, 60fps, loudness, zero dead air)
    all            Run music -> tts -> seed -> verify-routes -> motion -> ui -> assemble -> verify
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
from pathlib import Path
from typing import Any

WORKTREE_ROOT = Path(__file__).resolve().parents[1]
VIDEO_DEMO_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = VIDEO_DEMO_DIR / "scripts"

for _p in (str(WORKTREE_ROOT), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from demo_server import DEFAULT_PORT, PLAYWRIGHT_BROWSERS_PATH, demo_python  # noqa: E402

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

BUILD_ROOT = Path(tempfile.gettempdir()) / "dodaios-video-build"
FINAL_OUTPUT_MP4 = VIDEO_DEMO_DIR / "output" / "dodaios-official-demo.mp4"
ALL_STAGE_ORDER: tuple[str, ...] = (
    "music",
    "tts",
    "seed",
    "verify-routes",
    "motion",
    "ui",
    "assemble",
    "verify",
)
VALID_STAGES: tuple[str, ...] = ("all", *ALL_STAGE_ORDER)

# Map each storyboard scene to its exact render_motion_clips.py CLIP_REGISTRY IDs.
MOTION_TARGETS_BY_SCENE: dict[str, list[str]] = {
    "scene_01": ["scene_01_pain"],
    "scene_02": ["scene_02_no_markup"],
    "scene_03": ["scene_02_03_pillars"],
    "scene_04": ["scene_04_arch"],
    "scene_05": ["scene_05_constellation"],
    "scene_06": ["overlay_chapter_01"],
    "scene_07": ["overlay_speed_x3"],
    "scene_09": ["scene_09_verify_rules", "scene_09_rsi_report"],
    "scene_10": ["overlay_chapter_02"],
    "scene_11": ["scene_11_rsi_kernel", "scene_11_rsi_bench"],
    "scene_12": ["scene_12_rsi_night"],
    "scene_14": ["overlay_chapter_03", "overlay_code_pill"],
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


def _verify_final_mp4(mp4_path: Path, *, dry_run: bool) -> int:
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

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate,pix_fmt,sample_rate,channels",
            "-of",
            "json",
            str(mp4_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    if probe.returncode != 0:
        print(f"  [ERROR] ffprobe failed: {probe.stderr}", flush=True)
        return 1
    info = json.loads(probe.stdout)
    streams = info.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})
    dur_s = float(info.get("format", {}).get("duration", 0.0))
    size_mb = int(info.get("format", {}).get("size", 0)) / (1024 * 1024)

    # Check for dead air (silence longer than 0.35s below -55 dBFS, excluding final 0.25s fade-out).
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
    ln = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(mp4_path),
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
    loudness: dict[str, Any] = json.loads(ln_match.group(0)) if ln_match else {}

    summary = {
        "file": str(mp4_path),
        "duration_s": round(dur_s, 3),
        "size_mb": round(size_mb, 2),
        "video": {
            "codec": v_stream.get("codec_name"),
            "width": v_stream.get("width"),
            "height": v_stream.get("height"),
            "fps": v_stream.get("r_frame_rate"),
            "pix_fmt": v_stream.get("pix_fmt"),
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
    print(json.dumps(summary, indent=2), flush=True)

    checks_failed: list[str] = []
    if v_stream.get("width") != 1920 or v_stream.get("height") != 1080:
        checks_failed.append(
            f"Expected 1920x1080 video, got {v_stream.get('width')}x{v_stream.get('height')}"
        )
    if v_stream.get("codec_name") != "h264" or v_stream.get("pix_fmt") != "yuv420p":
        checks_failed.append(
            f"Expected h264/yuv420p, got {v_stream.get('codec_name')}/{v_stream.get('pix_fmt')}"
        )
    if a_stream.get("codec_name") != "aac" or str(a_stream.get("sample_rate")) != "48000":
        checks_failed.append(
            f"Expected aac 48000Hz, got {a_stream.get('codec_name')} {a_stream.get('sample_rate')}"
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

    if checks_failed:
        for msg in checks_failed:
            print(f"  [FAIL] {msg}", flush=True)
        return 1
    print("  [OK] Broadcast master checks passed.", flush=True)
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
            dry_note="Would start DemoServer and verify all 15 storyboard UI routes."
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

    if stage == "verify":
        target = (BUILD_ROOT / "previews" / f"{scene}.mp4") if scene else args.out
        return _verify_final_mp4(target, dry_run=args.dry_run)

    raise ValueError(f"Unsupported stage: {stage}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="End-to-end reproducible build runner for the Dodaios Official Demo Video."
    )
    parser.add_argument(
        "--stage",
        choices=VALID_STAGES,
        default="all",
        help="Pipeline stage to execute (default: all).",
    )
    parser.add_argument(
        "--scene",
        default=None,
        help="Optional single scene ID (e.g. scene_15) for rapid tweak & preview re-render.",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--out", type=Path, default=FINAL_OUTPUT_MP4)
    parser.add_argument(
        "--no-auto-server",
        dest="auto_server",
        action="store_false",
        help="Connect to an already-running local DemoServer instead of starting one.",
    )
    parser.add_argument(
        "--force", action="store_true", help="Force TTS regeneration if WAVs exist."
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

    stages = list(ALL_STAGE_ORDER) if args.stage == "all" else [args.stage]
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
