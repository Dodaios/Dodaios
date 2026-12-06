#!/usr/bin/env python3
"""Deterministic 60fps Playwright -> FFmpeg renderer for Dodaios demo motion clips.

Drives every HTML/CSS/SVG template under ``video-demo/motion/`` through
``window.setVideoTime(frame / 60.0, durationSeconds, params)`` at exact
``60.000 fps`` (``1920x1080``) with zero dropped frames and zero external
network/CDN requests.

All rendered previews, clips, and alpha overlays are written strictly outside
the git worktree under ``/tmp/dodaios-video-build/``.
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import functools
import http.server
import io
import json
import mimetypes
import os
import queue
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

FPS = 60
WIDTH = 1920
HEIGHT = 1080
DEFAULT_JPEG_QUALITY = 96
FRAME_CACHE_MAX_ENTRIES = 16

# Precomputed full-range -> TV-range BT.601 LUTs matching FFmpeg swscale yuv420p.
_Y_TV_LUT: list[int] = [round(16 + i * 219 / 255) for i in range(256)]
_C_TV_LUT: list[int] = [round(16 + i * 224 / 255) for i in range(256)]

DEFAULT_MANIFEST = REPO_ROOT / "video-demo" / "audio-manifest.json"
DEFAULT_STORYBOARD = REPO_ROOT / "video-demo" / "storyboard.md"
DEFAULT_TRANSCRIPTS_DIR = Path(tempfile.gettempdir()) / "dodaios-video-demo" / "transcripts"
DEFAULT_BUILD_ROOT = Path(tempfile.gettempdir()) / "dodaios-video-build"
DEFAULT_PREVIEWS_DIR = DEFAULT_BUILD_ROOT / "motion-previews"
DEFAULT_CLIPS_DIR = DEFAULT_BUILD_ROOT / "clips" / "motion"
DEFAULT_OVERLAYS_DIR = DEFAULT_BUILD_ROOT / "overlays"
DEFAULT_PLAYWRIGHT_BROWSERS = "/opt/ms-playwright"

SCENE_HEADING_RE = re.compile(r"^####\s+`(scene_\d+)`\s+—\s+(.+?)\s*$", re.MULTILINE)
SCENE_DUR_RE = re.compile(r"\*\*Duration:\*\*\s+`(\d+(?:\.\d+)?)s`")

REQUIRED_FONT_FAMILIES = ("Inter Variable", "JetBrains Mono", "Pixelify Sans")


@dataclass(frozen=True)
class ClipSpec:
    """Definition for a renderable motion clip or transparent overlay."""

    clip_id: str
    template_rel: str
    scene_id: str | None
    default_duration_s: float
    duration_scale: float = 1.0
    transparent: bool = False
    is_overlay: bool = False
    transcript_name: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    preview_times: tuple[float, ...] = ()
    motion_fps: int = 60


CLIP_REGISTRY: tuple[ClipSpec, ...] = (
    ClipSpec(
        clip_id="scene_01_pain",
        template_rel="video-demo/motion/scenes/scene_01_pain.html",
        scene_id="scene_01",
        default_duration_s=15.0,
        preview_times=(10.5, 13.6),
        motion_fps=30,
    ),
    ClipSpec(
        clip_id="scene_02_no_markup",
        template_rel="video-demo/motion/scenes/scene_02_03_pillars.html",
        scene_id=None,
        default_duration_s=4.0,
        params={"mode": "no_markup"},
        preview_times=(3.4,),
    ),
    ClipSpec(
        clip_id="scene_02_03_pillars",
        template_rel="video-demo/motion/scenes/scene_02_03_pillars.html",
        scene_id="scene_03",
        default_duration_s=22.0,
        params={"mode": "pillars"},
        preview_times=(6.5,),
    ),
    ClipSpec(
        clip_id="scene_04_arch",
        template_rel="video-demo/motion/scenes/scene_04_05_arch.html",
        scene_id="scene_04",
        default_duration_s=17.0,
        params={"mode": "arch"},
        preview_times=(14.5,),
        motion_fps=30,
    ),
    ClipSpec(
        clip_id="scene_05_constellation",
        template_rel="video-demo/motion/scenes/scene_02_03_pillars.html",
        scene_id="scene_05",
        default_duration_s=10.0,
        params={"mode": "constellation"},
        preview_times=(6.2,),
        motion_fps=30,
    ),
    ClipSpec(
        clip_id="scene_09_verify_rules",
        template_rel="video-demo/motion/scenes/scene_04_05_arch.html",
        scene_id=None,
        default_duration_s=8.0,
        params={"mode": "verify_rules"},
        preview_times=(5.5,),
    ),
    ClipSpec(
        clip_id="scene_09_rsi_report",
        template_rel="video-demo/motion/scenes/terminal_renderer.html",
        scene_id=None,
        default_duration_s=12.0,
        transcript_name="rsi_report.txt",
        params={"mode": "rsi_report"},
        preview_times=(7.5,),
    ),
    ClipSpec(
        clip_id="scene_11_rsi_kernel",
        template_rel="video-demo/motion/scenes/scene_04_05_arch.html",
        scene_id=None,
        default_duration_s=9.0,
        params={"mode": "rsi_kernel"},
        preview_times=(5.5,),
    ),
    ClipSpec(
        clip_id="scene_11_rsi_bench",
        template_rel="video-demo/motion/scenes/terminal_renderer.html",
        scene_id=None,
        default_duration_s=10.0,
        transcript_name="rsi_bench.txt",
        params={"mode": "rsi_bench"},
        preview_times=(6.5,),
    ),
    ClipSpec(
        clip_id="scene_12_rsi_night",
        template_rel="video-demo/motion/scenes/terminal_renderer.html",
        scene_id="scene_12",
        default_duration_s=20.0,
        transcript_name="rsi_night.txt",
        params={"mode": "rsi_night"},
        preview_times=(9.5, 17.8),
        motion_fps=30,
    ),
    ClipSpec(
        clip_id="scene_18_tour_card",
        template_rel="video-demo/motion/scenes/tour_card.html",
        scene_id="scene_18",
        default_duration_s=15.0,
        transparent=True,
        params={"card": "scene_18", "transparent": True},
        preview_times=(1.2, 12.5),
    ),
    ClipSpec(
        clip_id="scene_19_tour_card",
        template_rel="video-demo/motion/scenes/tour_card.html",
        scene_id="scene_19",
        default_duration_s=15.0,
        transparent=True,
        params={"card": "scene_19", "transparent": True},
        preview_times=(12.5,),
    ),
    ClipSpec(
        clip_id="scene_20_tour_card",
        template_rel="video-demo/motion/scenes/tour_card.html",
        scene_id="scene_20",
        default_duration_s=15.0,
        transparent=True,
        params={"card": "scene_20", "transparent": True},
        preview_times=(12.5,),
    ),
    ClipSpec(
        clip_id="scene_20_factory_fallback",
        template_rel="video-demo/motion/scenes/scene_20_factory_fallback.html",
        scene_id=None,
        default_duration_s=6.0,
        preview_times=(4.2,),
        motion_fps=30,
    ),
    ClipSpec(
        clip_id="scene_21_install",
        template_rel="video-demo/motion/scenes/terminal_renderer.html",
        scene_id="scene_21",
        default_duration_s=16.0,
        params={"mode": "install"},
        preview_times=(1.5, 14.5),
        motion_fps=30,
    ),
    ClipSpec(
        clip_id="scene_22_cta_links",
        template_rel="video-demo/motion/scenes/scene_22_cta_links.html",
        scene_id="scene_22",
        default_duration_s=15.0,
        preview_times=(3.8, 12.0),
    ),
    ClipSpec(
        clip_id="scene_23_coda",
        template_rel="video-demo/motion/scenes/scene_23_coda.html",
        scene_id="scene_23",
        default_duration_s=12.0,
        preview_times=(3.5, 10.6),
    ),
    ClipSpec(
        clip_id="scene_24_sting",
        template_rel="video-demo/motion/scenes/scene_24_sting.html",
        scene_id="scene_24",
        default_duration_s=2.0,
        preview_times=(1.0,),
    ),
    # Reusable transparent overlay clips
    ClipSpec(
        clip_id="overlay_chapter_01",
        template_rel="video-demo/motion/overlays/chapter_tag.html",
        scene_id=None,
        default_duration_s=2.4,
        transparent=True,
        is_overlay=True,
        params={
            "index": "01",
            "label": "AGENTIC IDE & VERIFICATION",
            "startT": 0.0,
            "totalDur": 2.2,
        },
        preview_times=(1.0,),
    ),
    ClipSpec(
        clip_id="overlay_chapter_02",
        template_rel="video-demo/motion/overlays/chapter_tag.html",
        scene_id=None,
        default_duration_s=2.4,
        transparent=True,
        is_overlay=True,
        params={
            "index": "02",
            "label": "MEMORY VAULT & SELF-IMPROVEMENT",
            "startT": 0.0,
            "totalDur": 2.2,
        },
    ),
    ClipSpec(
        clip_id="overlay_chapter_03",
        template_rel="video-demo/motion/overlays/chapter_tag.html",
        scene_id=None,
        default_duration_s=2.4,
        transparent=True,
        is_overlay=True,
        params={
            "index": "03",
            "label": "NODES — BEYOND CODE",
            "startT": 0.0,
            "totalDur": 2.2,
        },
    ),
    ClipSpec(
        clip_id="overlay_chapter_04",
        template_rel="video-demo/motion/overlays/chapter_tag.html",
        scene_id=None,
        default_duration_s=2.4,
        transparent=True,
        is_overlay=True,
        params={"index": "04", "label": "QUICK TOUR", "startT": 0.0, "totalDur": 2.2},
    ),
    ClipSpec(
        clip_id="overlay_chapter_05",
        template_rel="video-demo/motion/overlays/chapter_tag.html",
        scene_id=None,
        default_duration_s=2.4,
        transparent=True,
        is_overlay=True,
        params={"index": "05", "label": "GET STARTED", "startT": 0.0, "totalDur": 2.2},
    ),
    ClipSpec(
        clip_id="overlay_speed_x3",
        template_rel="video-demo/motion/overlays/speed_badge.html",
        scene_id=None,
        default_duration_s=7.0,
        transparent=True,
        is_overlay=True,
        params={"fastLabel": "x3", "startT": 0.0, "flipT": 5.8},
        preview_times=(2.0, 6.1),
    ),
    ClipSpec(
        clip_id="overlay_speed_x8",
        template_rel="video-demo/motion/overlays/speed_badge.html",
        scene_id=None,
        default_duration_s=8.0,
        transparent=True,
        is_overlay=True,
        params={"fastLabel": "x8", "startT": 0.0, "flipT": 6.8},
    ),
    ClipSpec(
        clip_id="overlay_highlight_bar",
        template_rel="video-demo/motion/overlays/highlight_bar.html",
        scene_id=None,
        default_duration_s=2.6,
        transparent=True,
        is_overlay=True,
        params={
            "bars": [
                {
                    "x": 420,
                    "y": 420,
                    "w": 680,
                    "h": 54,
                    "color": "gold",
                    "startT": 0.0,
                    "holdDur": 1.8,
                },
                {
                    "x": 420,
                    "y": 510,
                    "w": 680,
                    "h": 54,
                    "color": "blue",
                    "startT": 0.15,
                    "holdDur": 1.8,
                },
                {
                    "x": 420,
                    "y": 600,
                    "w": 680,
                    "h": 54,
                    "color": "red",
                    "startT": 0.3,
                    "holdDur": 1.8,
                },
            ]
        },
        preview_times=(1.1,),
    ),
    ClipSpec(
        clip_id="overlay_code_pill",
        template_rel="video-demo/motion/overlays/code_pill.html",
        scene_id=None,
        default_duration_s=4.5,
        transparent=True,
        is_overlay=True,
        params={
            "x": 960,
            "y": 952,
            "align": "center",
            "pills": [
                {
                    "text": "JSON spec -> normalize() -> Offline Sandboxed HTML (network off)",
                    "variant": "gold",
                    "dot": "#FFD60A",
                }
            ],
        },
        preview_times=(1.4,),
    ),
)

CLIPS_BY_ID: dict[str, ClipSpec] = {spec.clip_id: spec for spec in CLIP_REGISTRY}


def parse_storyboard_durations(storyboard_path: Path) -> dict[str, float]:
    """Parse planned target scene durations from video-demo/storyboard.md."""
    if not storyboard_path.is_file():
        return {}
    text = storyboard_path.read_text(encoding="utf-8")
    matches = list(SCENE_HEADING_RE.finditer(text))
    durations: dict[str, float] = {}
    for idx, match in enumerate(matches):
        scene_id = match.group(1)
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        block = text[start:end]
        dur_match = SCENE_DUR_RE.search(block)
        if dur_match:
            durations[scene_id] = float(dur_match.group(1))
    return durations


def load_timing_context(
    manifest_path: Path, storyboard_path: Path
) -> tuple[dict[str, float], dict[str, dict[str, Any]]]:
    """Return (scene_durations, scene_meta) preferring audio-manifest.json over storyboard.md."""
    durations = parse_storyboard_durations(storyboard_path)
    meta_by_scene: dict[str, dict[str, Any]] = {}

    if not manifest_path.is_file():
        return durations, meta_by_scene

    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return durations, meta_by_scene

    # Sting duration from music_and_sfx if present
    sting = raw.get("music_and_sfx", {}).get("sting_outro", {})
    if isinstance(sting, dict) and sting.get("duration_s"):
        durations["scene_24"] = float(sting["duration_s"])

    scenes = raw.get("scenes")
    if isinstance(scenes, list):
        for entry in scenes:
            if not isinstance(entry, dict):
                continue
            sid = entry.get("scene_id")
            if not isinstance(sid, str):
                continue
            meta_by_scene[sid] = entry
            if entry.get("duration_s") is not None:
                durations[sid] = float(entry["duration_s"])

    return durations, meta_by_scene


def resolve_clip_duration(spec: ClipSpec, scene_durations: dict[str, float]) -> float:
    """Resolve final duration in seconds for a clip specification."""
    if spec.scene_id and spec.scene_id in scene_durations:
        return round(scene_durations[spec.scene_id] * spec.duration_scale, 3)
    return spec.default_duration_s


def build_clip_params(
    spec: ClipSpec,
    duration_s: float,
    scene_meta: dict[str, dict[str, Any]],
    transcripts_dir: Path,
) -> dict[str, Any]:
    """Assemble runtime template params, including transcripts and manifest beat timings."""
    params: dict[str, Any] = dict(spec.params)

    if spec.transcript_name:
        transcript_path = transcripts_dir / spec.transcript_name
        if transcript_path.is_file():
            params["transcript"] = transcript_path.read_text(encoding="utf-8")
        else:
            print(
                f"  [warn] transcript missing at {transcript_path}; using embedded fallback",
                file=sys.stderr,
            )

    if spec.clip_id == "scene_23_coda":
        s23 = scene_meta.get("scene_23", {})
        coda_beat_s: float | None = None
        if isinstance(s23.get("coda_beat_s"), (int, float)):
            coda_beat_s = float(s23["coda_beat_s"])
        elif isinstance(s23.get("metrics"), dict):
            metrics = s23["metrics"]
            if isinstance(metrics.get("coda_beat_s"), (int, float)):
                coda_beat_s = float(metrics["coda_beat_s"])
            elif isinstance(metrics.get("coda_pause_s"), (int, float)):
                # Sweep highlight as the deliberate coda pause lands before the final 3 words
                pause_s = float(metrics["coda_pause_s"])
                coda_beat_s = max(duration_s * 0.68, duration_s - (pause_s + 1.9))
        if coda_beat_s is None:
            coda_beat_s = max(duration_s * 0.72, duration_s - 2.6)
        params["coda_beat_s"] = round(coda_beat_s, 3)
        params["slam_s"] = round(min(coda_beat_s - 2.6, duration_s * 0.458), 3)

    return params


class _QuietStaticHandler(http.server.SimpleHTTPRequestHandler):
    """Silent static file handler serving REPO_ROOT on localhost only."""

    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".woff2": "font/woff2",
        ".woff": "font/woff",
        ".svg": "image/svg+xml",
        ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".html": "text/html; charset=utf-8",
    }

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class LocalAssetServer:
    """Ephemeral 127.0.0.1 HTTP server for zero-CDN local font & SVG loading."""

    def __init__(self, root_dir: Path) -> None:
        self._root_dir = root_dir
        self._httpd: socketserver.TCPServer | None = None
        self._thread: threading.Thread | None = None
        self.base_url = ""

    def __enter__(self) -> LocalAssetServer:
        mimetypes.add_type("font/woff2", ".woff2")
        handler = functools.partial(_QuietStaticHandler, directory=str(self._root_dir))
        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._httpd.daemon_threads = True
        port = self._httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


def _assert_local_fonts_loaded(page: Any, clip_id: str) -> list[str]:
    """Wait for document.fonts and confirm bundled @fontsource families loaded cleanly."""
    loaded_families: list[str] = page.evaluate(
        """async () => {
            await document.fonts.ready;
            // Force-load all 3 bundled families so even unused ones on a given scene are verified
            await Promise.all([
                document.fonts.load('600 24px "Inter Variable"'),
                document.fonts.load('700 24px "JetBrains Mono"'),
                document.fonts.load('700 48px "Pixelify Sans"'),
            ]);
            const ok = new Set();
            for (const f of document.fonts) {
                if (f.status === 'loaded') {
                    ok.add(f.family.replace(/^["']|["']$/g, ''));
                }
            }
            return Array.from(ok).sort();
        }"""
    )
    missing = [fam for fam in REQUIRED_FONT_FAMILIES if fam not in loaded_families]
    if missing:
        raise RuntimeError(
            f"{clip_id}: local bundled font(s) failed to load: {missing} (loaded={loaded_families})"
        )
    return loaded_families


def _open_template(page: Any, base_url: str, spec: ClipSpec, params: dict[str, Any]) -> list[str]:
    """Load a template from the local server, block external hosts, and verify fonts."""
    template_abs = REPO_ROOT / spec.template_rel
    if not template_abs.is_file():
        raise FileNotFoundError(f"Template not found: {template_abs}")

    url = f"{base_url}/{spec.template_rel}"
    page.goto(url, wait_until="load", timeout=30000)
    fonts = _assert_local_fonts_loaded(page, spec.clip_id)
    page.evaluate("(cfg) => window.setSceneConfig && window.setSceneConfig(cfg)", params)
    return fonts


def _encoded_frame_to_yuv420p(image_bytes: bytes) -> bytes:
    """Decode one unique opaque JPEG/PNG frame directly into TV-range 1920x1080 yuv420p."""
    from PIL import Image

    with Image.open(io.BytesIO(image_bytes)) as im:
        if im.format == "JPEG":
            im.draft("YCbCr", (WIDTH, HEIGHT))
            im.load()
        ycc = im if im.mode == "YCbCr" else im.convert("YCbCr")
        if ycc.size != (WIDTH, HEIGHT):
            ycc = ycc.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
        y, cb, cr = ycc.split()
    y_tv = y.point(_Y_TV_LUT)
    cb_tv = cb.resize((WIDTH // 2, HEIGHT // 2), Image.Resampling.BOX).point(_C_TV_LUT)
    cr_tv = cr.resize((WIDTH // 2, HEIGHT // 2), Image.Resampling.BOX).point(_C_TV_LUT)
    return y_tv.tobytes() + cb_tv.tobytes() + cr_tv.tobytes()


def _build_ffmpeg_command(
    out_path: Path,
    transparent: bool,
    alpha_codec: str,
    *,
    ffmpeg_threads: int = 0,
) -> list[str]:
    """Build exact 60.000fps FFmpeg command reading PNG (alpha) or yuv420p (opaque) from stdin."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg not found on PATH")

    thread_args = ["-threads", str(ffmpeg_threads)] if ffmpeg_threads > 0 else []

    if transparent:
        base = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-framerate",
            str(FPS),
            "-i",
            "-",
        ]
        if alpha_codec == "qtrle":
            return [
                *base,
                *thread_args,
                "-c:v",
                "qtrle",
                "-pix_fmt",
                "argb",
                "-r",
                str(FPS),
                str(out_path),
            ]
        if alpha_codec == "vp9":
            return [
                *base,
                *thread_args,
                "-c:v",
                "libvpx-vp9",
                "-pix_fmt",
                "yuva420p",
                "-crf",
                "18",
                "-b:v",
                "0",
                "-r",
                str(FPS),
                str(out_path),
            ]
        # Default: stream-copy lossless RGBA PNG packets directly into MOV (no re-encode).
        return [*base, "-c:v", "copy", str(out_path)]

    # Opaque intermediate: pre-converted yuv420p raw frames -> visually-lossless ultrafast H.264
    # (52+ dB PSNR, 5x faster than re-decoding repeated JPEGs through swscale + fast preset).
    return [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "yuv420p",
        "-s",
        f"{WIDTH}x{HEIGHT}",
        "-framerate",
        str(FPS),
        "-i",
        "-",
        *thread_args,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "14",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(FPS),
        "-movflags",
        "+faststart",
        str(out_path),
    ]


def _output_path_for(
    spec: ClipSpec, clips_dir: Path, overlays_dir: Path, alpha_codec: str
) -> Path:
    base_dir = overlays_dir if spec.is_overlay else clips_dir
    if spec.transparent:
        ext = ".webm" if alpha_codec == "vp9" else ".mov"
    else:
        ext = ".mp4"
    return base_dir / f"{spec.clip_id}{ext}"


def _capture_frame_cdp(
    cdp: Any,
    *,
    transparent: bool,
    jpeg_quality: int,
    force_png: bool,
) -> bytes:
    """Capture a single 1920x1080 frame via CDP with minimal CPU compression overhead."""
    if transparent or force_png:
        payload: dict[str, Any] = {"format": "png", "optimizeForSpeed": True}
    else:
        payload = {"format": "jpeg", "quality": jpeg_quality}
    resp = cdp.send("Page.captureScreenshot", payload)
    return base64.b64decode(resp["data"])


def render_clip_video(
    page: Any,
    base_url: str,
    spec: ClipSpec,
    duration_s: float,
    params: dict[str, Any],
    out_path: Path,
    alpha_codec: str,
    *,
    cdp: Any = None,
    jpeg_quality: int = DEFAULT_JPEG_QUALITY,
    force_png: bool = False,
    ffmpeg_threads: int = 0,
    motion_fps_override: int = 0,
) -> dict[str, Any]:
    """Step template at exact 60.000fps with DOM-hash static-frame reuse into FFmpeg."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = max(1, round(duration_s * FPS))
    effective_motion_fps = motion_fps_override if motion_fps_override > 0 else spec.motion_fps
    frame_step = max(1, round(FPS / max(1, effective_motion_fps)))
    t0 = time.monotonic()

    fonts = _open_template(page, base_url, spec, params)
    owns_cdp = cdp is None
    session = page.context.new_cdp_session(page) if owns_cdp else cdp

    cmd = _build_ffmpeg_command(
        out_path,
        spec.transparent,
        alpha_codec,
        ffmpeg_threads=ffmpeg_threads,
    )

    if spec.transparent:
        session.send(
            "Emulation.setDefaultBackgroundColorOverride",
            {"color": {"r": 0, "g": 0, "b": 0, "a": 0}},
        )
    else:
        session.send("Emulation.setDefaultBackgroundColorOverride", {})

    proc = subprocess.Popen(  # noqa: S603
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert proc.stdin is not None
    stdin_pipe = proc.stdin

    captured_frames = 0
    reused_frames = 0
    frames_written = 0
    seen_hashes: OrderedDict[str, None] = OrderedDict()

    # Background pipe worker overlaps PIL YUV420p decode + FFmpeg stdin writes with CDP capture.
    work_q: queue.Queue[tuple[str, Any] | None] = queue.Queue(maxsize=6)
    writer_error: list[BaseException] = []

    def _pipe_worker() -> None:
        frame_cache: OrderedDict[str, bytes] = OrderedDict()
        last_payload: bytes | None = None
        try:
            while True:
                item = work_q.get()
                if item is None:
                    break
                kind, payload = item
                if kind == "repeat":
                    assert last_payload is not None
                    for _ in range(int(payload)):
                        stdin_pipe.write(last_payload)
                elif kind == "cached":
                    cur_hash_k, emit_n = payload
                    cur = frame_cache[str(cur_hash_k)]
                    frame_cache.move_to_end(str(cur_hash_k))
                    for _ in range(int(emit_n)):
                        stdin_pipe.write(cur)
                    last_payload = cur
                elif kind == "raw":
                    cur_hash, raw_img, emit_n = payload
                    cur = raw_img if spec.transparent else _encoded_frame_to_yuv420p(raw_img)
                    if cur_hash is not None:
                        frame_cache[str(cur_hash)] = cur
                        if len(frame_cache) > FRAME_CACHE_MAX_ENTRIES:
                            frame_cache.popitem(last=False)
                    for _ in range(int(emit_n)):
                        stdin_pipe.write(cur)
                    last_payload = cur
        except BaseException as exc:  # noqa: BLE001 - surface worker failure to main thread
            writer_error.append(exc)

    def _enqueue(item: tuple[str, Any] | None) -> None:
        while True:
            if writer_error:
                raise writer_error[0]
            try:
                work_q.put(item, timeout=0.1)
                return
            except queue.Full:
                continue

    worker = threading.Thread(target=_pipe_worker, daemon=True)
    worker.start()

    try:
        has_fast_step = bool(
            page.evaluate("() => typeof window.advanceUntilDomChange === 'function'")
        )
        if has_fast_step:
            next_frame = 0
            last_hash: str | None = None
            while next_frame < n_frames:
                step = page.evaluate(
                    "([start, total, fps, dur, prev, fstep]) => "
                    "window.advanceUntilDomChange(start, total, fps, dur, prev, fstep)",
                    [next_frame, n_frames, FPS, duration_s, last_hash, frame_step],
                )
                rep = int(step["repeated"])
                if rep > 0:
                    _enqueue(("repeat", rep))
                    frames_written += rep
                    reused_frames += rep
                if step["done"]:
                    break

                emit_n = max(1, int(step.get("emit", 1)))
                cur_hash = str(step["hash"])
                if cur_hash in seen_hashes:
                    seen_hashes.move_to_end(cur_hash)
                    _enqueue(("cached", (cur_hash, emit_n)))
                    reused_frames += emit_n
                else:
                    raw_img = _capture_frame_cdp(
                        session,
                        transparent=spec.transparent,
                        jpeg_quality=jpeg_quality,
                        force_png=force_png,
                    )
                    captured_frames += 1
                    reused_frames += emit_n - 1
                    seen_hashes[cur_hash] = None
                    if len(seen_hashes) > FRAME_CACHE_MAX_ENTRIES:
                        seen_hashes.popitem(last=False)
                    _enqueue(("raw", (cur_hash, raw_img, emit_n)))

                frames_written += emit_n
                last_hash = cur_hash
                next_frame = int(step["frame"]) + emit_n
        else:
            for frame_idx in range(n_frames):
                t_sec = frame_idx / float(FPS)
                page.evaluate(
                    "([t, dur, cfg]) => window.setVideoTime(t, dur, cfg)",
                    [t_sec, duration_s, params],
                )
                raw_img = _capture_frame_cdp(
                    session,
                    transparent=spec.transparent,
                    jpeg_quality=jpeg_quality,
                    force_png=force_png,
                )
                captured_frames += 1
                _enqueue(("raw", (None, raw_img, 1)))
                frames_written += 1

        if frames_written != n_frames:
            raise RuntimeError(
                f"{spec.clip_id}: frame count mismatch ({frames_written} != {n_frames})"
            )
        _enqueue(None)
        worker.join()
        if writer_error:
            raise writer_error[0]
        stdin_pipe.close()
    except Exception:
        try:
            work_q.put_nowait(None)
        except queue.Full:
            pass
        proc.kill()
        worker.join(timeout=2.0)
        proc.wait(timeout=5)
        raise
    finally:
        if spec.transparent:
            try:
                session.send("Emulation.setDefaultBackgroundColorOverride", {})
            except Exception as reset_exc:  # noqa: BLE001 - best-effort cleanup on page teardown
                print(
                    f"  [warn] failed resetting transparent bg override: {reset_exc}",
                    file=sys.stderr,
                )
        if owns_cdp:
            try:
                session.detach()
            except Exception as detach_exc:  # noqa: BLE001 - best-effort CDP detach
                print(f"  [warn] failed detaching CDP session: {detach_exc}", file=sys.stderr)

    stderr_bytes = proc.stderr.read() if proc.stderr is not None else b""
    rc = proc.wait()
    if rc != 0:
        err_text = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg failed for {spec.clip_id} (rc={rc}): {err_text}")

    elapsed = round(time.monotonic() - t0, 2)
    return {
        "clip_id": spec.clip_id,
        "output": str(out_path),
        "frames": n_frames,
        "captured_frames": captured_frames,
        "reused_frames": reused_frames,
        "duration_s": round(n_frames / float(FPS), 3),
        "transparent": spec.transparent,
        "fonts": fonts,
        "elapsed_s": elapsed,
        "size_bytes": out_path.stat().st_size,
    }


def _check_alpha_pixels(png_path: Path, spec: ClipSpec) -> str:
    """Sanity-check alpha channel presence on transparent templates via Pillow."""
    from PIL import Image

    with Image.open(png_path) as img:
        if img.mode != "RGBA":
            raise RuntimeError(f"{png_path.name}: expected RGBA PNG, got {img.mode}")
        if spec.clip_id.endswith("_tour_card"):
            # Left 65% cutout (638, 535) must be alpha=0; right rail (1560, 500) must be opaque
            center_a = img.getpixel((638, 535))[3]
            rail_a = img.getpixel((1560, 500))[3]
            if center_a != 0 or rail_a < 250:
                raise RuntimeError(
                    f"{png_path.name}: TourCard cutout alpha check failed "
                    f"(center_alpha={center_a}, rail_alpha={rail_a})"
                )
            return f"RGBA cutout OK (viewport alpha={center_a}, rail alpha={rail_a})"
        # General transparent overlay: corner (1900, 20) should be transparent
        corner_a = img.getpixel((1900, 20))[3]
        if corner_a != 0:
            raise RuntimeError(
                f"{png_path.name}: overlay background is not transparent (corner alpha={corner_a})"
            )
        return f"RGBA overlay OK (bg alpha={corner_a})"


def render_preview_stills(
    page: Any,
    base_url: str,
    specs: list[ClipSpec],
    scene_durations: dict[str, float],
    scene_meta: dict[str, dict[str, Any]],
    transcripts_dir: Path,
    previews_dir: Path,
) -> list[dict[str, Any]]:
    """Render 1-2 hero keyframe PNGs per template into previews_dir for visual QA."""
    previews_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    for spec in specs:
        if not spec.preview_times:
            continue
        duration_s = resolve_clip_duration(spec, scene_durations)
        params = build_clip_params(spec, duration_s, scene_meta, transcripts_dir)
        fonts = _open_template(page, base_url, spec, params)

        for idx, raw_t in enumerate(spec.preview_times, start=1):
            t_sec = min(raw_t, max(0.0, duration_s - 0.05))
            page.evaluate(
                "([t, dur, cfg]) => window.setVideoTime(t, dur, cfg)",
                [t_sec, duration_s, params],
            )
            suffix = f"_k{idx}" if len(spec.preview_times) > 1 else ""
            out_png = previews_dir / f"{spec.clip_id}{suffix}.png"
            page.screenshot(path=str(out_png), type="png", omit_background=spec.transparent)
            alpha_note = _check_alpha_pixels(out_png, spec) if spec.transparent else "RGB opaque"
            print(
                f"  [preview] {out_png.name}  t={t_sec:.2f}s/{duration_s:.2f}s  "
                f"fonts={','.join(fonts)}  ({alpha_note})"
            )
            results.append(
                {
                    "clip_id": spec.clip_id,
                    "file": str(out_png),
                    "t_s": round(t_sec, 3),
                    "duration_s": duration_s,
                    "fonts": fonts,
                    "alpha": alpha_note,
                }
            )
    return results


def _launch_page(playwright: Any) -> tuple[Any, Any, Any]:
    """Launch headless Chromium at exact 1920x1080 with non-localhost network blocked."""
    browser = playwright.chromium.launch(
        headless=True,
        args=[
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--font-render-hinting=none",
            "--disable-gpu-sandbox",
        ],
    )
    context = browser.new_context(
        viewport={"width": WIDTH, "height": HEIGHT},
        device_scale_factor=1,
        color_scheme="dark",
    )
    page = context.new_page()

    def _block_external(route: Any) -> None:
        url = route.request.url
        if url.startswith(("http://127.0.0.1:", "http://localhost:", "data:", "blob:")):
            route.continue_()
        else:
            route.abort()

    page.route("**/*", _block_external)
    return browser, context, page


def _render_worker_batch(
    work_items: list[tuple[str, float, dict[str, Any], str]],
    base_url: str,
    alpha_codec: str,
    jpeg_quality: int,
    force_png: bool,
    ffmpeg_threads: int = 0,
    motion_fps_override: int = 0,
) -> list[dict[str, Any]]:
    """Render an assigned batch of clips in one Chromium process reusing one CDP session."""
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", DEFAULT_PLAYWRIGHT_BROWSERS)
    from playwright.sync_api import sync_playwright

    results: list[dict[str, Any]] = []
    with sync_playwright() as pw:
        browser, context, page = _launch_page(pw)
        cdp = context.new_cdp_session(page)
        try:
            for clip_id, dur, params, out_path_str in work_items:
                spec = CLIPS_BY_ID[clip_id]
                out_path = Path(out_path_str)
                print(
                    f"Rendering {spec.clip_id} ({dur:.3f}s @ {FPS}fps = {round(dur * FPS)} frames) "
                    f"-> {out_path}",
                    flush=True,
                )
                info = render_clip_video(
                    page=page,
                    base_url=base_url,
                    spec=spec,
                    duration_s=dur,
                    params=params,
                    out_path=out_path,
                    alpha_codec=alpha_codec,
                    cdp=cdp,
                    jpeg_quality=jpeg_quality,
                    force_png=force_png,
                    ffmpeg_threads=ffmpeg_threads,
                    motion_fps_override=motion_fps_override,
                )
                saved_pct = 100.0 * info["reused_frames"] / max(1, info["frames"])
                print(
                    f"  [ok] {spec.clip_id}: {info['frames']} frames "
                    f"({info['captured_frames']} captured, {saved_pct:.0f}% static-reused) "
                    f"in {info['elapsed_s']}s ({info['size_bytes']:,} bytes)",
                    flush=True,
                )
                results.append(info)
        finally:
            try:
                cdp.detach()
            except Exception as detach_exc:  # noqa: BLE001 - best-effort CDP cleanup
                print(f"  [warn] CDP detach failed: {detach_exc}", file=sys.stderr)
            context.close()
            browser.close()
    return results


def _partition_work_items(
    items: list[tuple[str, float, dict[str, Any], str]],
    jobs: int,
) -> list[list[tuple[str, float, dict[str, Any], str]]]:
    """Greedy longest-duration-first bin packing across worker processes."""
    buckets: list[list[tuple[str, float, dict[str, Any], str]]] = [[] for _ in range(jobs)]
    loads: list[float] = [0.0] * jobs
    for item in sorted(items, key=lambda entry: entry[1], reverse=True):
        idx = min(range(jobs), key=loads.__getitem__)
        buckets[idx].append(item)
        loads[idx] += item[1]
    return [b for b in buckets if b]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render Dodaios 1920x1080 60fps motion graphics and transparent overlays.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--list",
        action="store_true",
        help="List all registered clips/overlays, resolved durations, and output paths.",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Alias for --list: print resolved clips, durations, and outputs without rendering.",
    )
    mode.add_argument(
        "--preview-stills",
        action="store_true",
        help="Render 1-2 hero keyframe PNGs per template into motion-previews/ for visual QA.",
    )
    mode.add_argument(
        "--only",
        nargs="+",
        metavar="CLIP_ID",
        help="Render one or more specific clip IDs at deterministic 60.000fps.",
    )
    mode.add_argument(
        "--all",
        action="store_true",
        help="Render all registered motion clips and transparent overlays at 60.000fps.",
    )
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--storyboard", type=Path, default=DEFAULT_STORYBOARD)
    parser.add_argument("--transcripts-dir", type=Path, default=DEFAULT_TRANSCRIPTS_DIR)
    parser.add_argument("--previews-dir", type=Path, default=DEFAULT_PREVIEWS_DIR)
    parser.add_argument("--clips-dir", type=Path, default=DEFAULT_CLIPS_DIR)
    parser.add_argument("--overlays-dir", type=Path, default=DEFAULT_OVERLAYS_DIR)
    parser.add_argument(
        "--alpha-codec",
        choices=("png", "qtrle", "vp9"),
        default="png",
        help="Video codec for transparent alpha overlays & TourCard frames (default: png in .mov).",
    )
    parser.add_argument(
        "--capture-format",
        choices=("auto", "png"),
        default="auto",
        help="Frame capture mode: auto uses JPEG q96 for opaque clips and lossless PNG for alpha.",
    )
    parser.add_argument(
        "--jpeg-quality",
        type=int,
        default=DEFAULT_JPEG_QUALITY,
        help=(
            f"JPEG quality (1-100) for opaque clips in auto mode "
            f"(default: {DEFAULT_JPEG_QUALITY})."
        ),
    )
    parser.add_argument(
        "--motion-fps",
        type=int,
        choices=(0, 30, 60),
        default=0,
        help="Animation stepping rate (0 = per-clip default; output is always exact 60.000fps).",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=0,
        help="Parallel Chromium worker processes (0 = auto up to 2 on multi-clip renders).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", DEFAULT_PLAYWRIGHT_BROWSERS)

    scene_durations, scene_meta = load_timing_context(args.manifest, args.storyboard)

    if args.list or args.dry_run:
        print(f"Registered motion clips & overlays ({len(CLIP_REGISTRY)} total):")
        for spec in CLIP_REGISTRY:
            dur = resolve_clip_duration(spec, scene_durations)
            out = _output_path_for(spec, args.clips_dir, args.overlays_dir, args.alpha_codec)
            kind = "alpha" if spec.transparent else "opaque"
            print(f"  {spec.clip_id:28s} {dur:6.2f}s  {kind:6s}  -> {out}")
        return 0

    if args.only:
        unknown = [cid for cid in args.only if cid not in CLIPS_BY_ID]
        if unknown:
            print(f"Unknown clip_id(s): {', '.join(unknown)}", file=sys.stderr)
            print(f"Available: {', '.join(CLIPS_BY_ID)}", file=sys.stderr)
            return 2
        selected = [CLIPS_BY_ID[cid] for cid in args.only]
    else:
        selected = list(CLIP_REGISTRY)

    force_png = args.capture_format == "png"
    jpeg_quality = max(75, min(100, int(args.jpeg_quality)))
    motion_fps_override = int(args.motion_fps)

    with LocalAssetServer(REPO_ROOT) as srv:
        if args.preview_stills:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as pw:
                browser, context, page = _launch_page(pw)
                try:
                    print(f"Rendering hero preview stills into {args.previews_dir} ...")
                    previews = render_preview_stills(
                        page=page,
                        base_url=srv.base_url,
                        specs=selected,
                        scene_durations=scene_durations,
                        scene_meta=scene_meta,
                        transcripts_dir=args.transcripts_dir,
                        previews_dir=args.previews_dir,
                    )
                    print(f"Done: {len(previews)} preview PNGs written to {args.previews_dir}")
                    return 0
                finally:
                    context.close()
                    browser.close()

        work_items: list[tuple[str, float, dict[str, Any], str]] = []
        for spec in selected:
            dur = resolve_clip_duration(spec, scene_durations)
            params = build_clip_params(spec, dur, scene_meta, args.transcripts_dir)
            out_path = _output_path_for(spec, args.clips_dir, args.overlays_dir, args.alpha_codec)
            work_items.append((spec.clip_id, dur, params, str(out_path)))

        cpu_n = max(1, os.cpu_count() or 1)
        if args.jobs > 0:
            jobs = min(args.jobs, len(work_items))
        else:
            jobs = min(2, len(work_items), cpu_n)

        t_wall0 = time.monotonic()
        if jobs <= 1:
            summary = _render_worker_batch(
                work_items,
                srv.base_url,
                args.alpha_codec,
                jpeg_quality,
                force_png,
                ffmpeg_threads=0,
                motion_fps_override=motion_fps_override,
            )
        else:
            buckets = _partition_work_items(work_items, jobs)
            per_worker_threads = max(1, cpu_n // len(buckets))
            print(
                f"Rendering {len(work_items)} clip(s) across "
                f"{len(buckets)} parallel Chromium workers...",
                flush=True,
            )
            by_id: dict[str, dict[str, Any]] = {}
            with concurrent.futures.ProcessPoolExecutor(max_workers=len(buckets)) as pool:
                futures = [
                    pool.submit(
                        _render_worker_batch,
                        bucket,
                        srv.base_url,
                        args.alpha_codec,
                        jpeg_quality,
                        force_png,
                        per_worker_threads,
                        motion_fps_override,
                    )
                    for bucket in buckets
                ]
                for fut in concurrent.futures.as_completed(futures):
                    for item_info in fut.result():
                        by_id[item_info["clip_id"]] = item_info
            summary = [by_id[spec.clip_id] for spec in selected if spec.clip_id in by_id]

        total_wall = round(time.monotonic() - t_wall0, 2)
        total_frames = sum(item["frames"] for item in summary)
        total_captured = sum(item["captured_frames"] for item in summary)
        print(
            f"Completed {len(summary)} clip(s) ({total_frames} frames, "
            f"{total_captured} captured) in {total_wall}s wall time.",
            flush=True,
        )

        report_path = args.clips_dir / "render-manifest.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(f"Render summary written to {report_path}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
