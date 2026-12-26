#!/usr/bin/env python3
"""Deterministic 60fps Playwright -> FFmpeg renderer for Dodaios demo motion clips.

Drives every HTML/CSS/SVG template under ``video-demo/motion/`` through
``window.setVideoTime(frame / 60.0, durationSeconds, params)`` at exact
``60.000 fps`` (``1920x1080``, BT.709 color tagging) with zero dropped frames
and zero external network/CDN requests.

Also renders static RGBA PNG title masks (``overlays/pillar_01.png``..``pillar_05.png``)
and compact lossless ``qtrle`` alpha ``.mov`` overlays/TourCards.

All rendered previews, clips, and overlays are written strictly outside the
git worktree under ``/tmp/dodaios-video-build/``.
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

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

FPS = 60
WIDTH = 1920
HEIGHT = 1080
DEFAULT_JPEG_QUALITY = 96
FRAME_CACHE_MAX_ENTRIES = 16

# Chapter-boundary breathers matching capture_ui_clips.py & assemble_video.py
CHAPTER_BREATHERS_S: dict[str, float] = {
    "scene_05": 0.80,
    "scene_09": 0.70,
    "scene_13": 0.80,
    "scene_17": 0.70,
    "scene_20": 0.80,
}

# Unified TourCard UI-cut & bullet-sweep timing table (synced to WAV pauses @ exact 60fps frames).
# Imported by capture_ui_clips.py and assemble_video.py, and injected into tour_card.html.
TOUR_CARD_TIMING: dict[str, dict[str, Any]] = {
    "scene_18": {
        "tiling_s": 5.900,  # 354/60f — sentence pause before "Use Folio..." (5.98s)
        "bullets": ((2.95, 5.80), (5.90, 9.55), (9.70, 11.75), (11.95, 16.10)),
    },
    "scene_19": {
        "trust_s": 12.200,  # 732/60f — sentence pause before "Voice Hub adds..." (12.37s)
        "bullets": ((1.80, 5.45), (5.55, 12.10), (12.20, 14.30), (14.40, 16.55)),
    },
    "scene_20": {
        "plugins_s": 7.000,  # 420/60f — clause pause before "and an open marketplace." (7.11s)
        "part1_s": 11.800,  # 708/60f — sentence pause before "And yes, ... Factory beta." (12.06s)
        "factory_s": 5.350,  # 321/60f — exact remainder to 17.150s (708 + 321 = 1029f)
        "bullets": ((0.45, 6.90), (7.00, 8.65), (8.90, 11.70), (11.80, 16.95)),
    },
}
DEFAULT_FACTORY_FALLBACK_AT_S = float(TOUR_CARD_TIMING["scene_20"]["part1_s"])

DEFAULT_MANIFEST = REPO_ROOT / "video-demo" / "audio-manifest.json"
DEFAULT_STORYBOARD = REPO_ROOT / "video-demo" / "storyboard.md"
DEFAULT_TRANSCRIPTS_DIR = Path(tempfile.gettempdir()) / "dodaios-video-demo" / "transcripts"
DEFAULT_BUILD_ROOT = Path(tempfile.gettempdir()) / "dodaios-video-build"
DEFAULT_PREVIEWS_DIR = DEFAULT_BUILD_ROOT / "motion-previews"
DEFAULT_CLIPS_DIR = DEFAULT_BUILD_ROOT / "clips" / "motion"
DEFAULT_OVERLAYS_DIR = DEFAULT_BUILD_ROOT / "overlays"
DEFAULT_ROUTE_REPORT = DEFAULT_BUILD_ROOT / "route-checks" / "route-report.json"
DEFAULT_PLAYWRIGHT_BROWSERS = "/opt/ms-playwright"

SCENE_HEADING_RE = re.compile(r"^####\s+`(scene_\d+)`\s+—\s+(.+?)\s*$", re.MULTILINE)
SCENE_DUR_RE = re.compile(r"\*\*Duration:\*\*\s+`(\d+(?:\.\d+)?)s`")

REQUIRED_FONT_FAMILIES = ("Inter Variable", "JetBrains Mono", "Pixelify Sans")

# Runtime brand-hygiene gate for dynamic /tmp transcripts & template params.
# Character classes prevent literal forbidden brand tokens from appearing in source.
_FORBIDDEN_RENDER_BRAND_RE = re.compile(
    r"\b(?:"
    r"c[l]aude(?:-code)?|a[n]thropic|c[o]dex|c[u]rsor|w[i]ndsurf|c[o]pilot|"
    r"a[i]der|c[l]ine|d[e]vin|o[p]encode|a[g]y|p[o]sthog|j[a]rvis"
    r")\b",
    re.IGNORECASE,
)


def _iter_param_strings(prefix: str, value: Any) -> list[tuple[str, str]]:
    """Recursively collect (path, text) string leaves from template params."""
    if isinstance(value, str):
        return [(prefix, value)] if value else []
    if isinstance(value, dict):
        out: list[tuple[str, str]] = []
        for k, v in value.items():
            out.extend(_iter_param_strings(f"{prefix}.{k}" if prefix else str(k), v))
        return out
    if isinstance(value, (list, tuple)):
        out = []
        for idx, item in enumerate(value):
            out.extend(_iter_param_strings(f"{prefix}[{idx}]", item))
        return out
    return []


def _assert_render_params_brand_clean(clip_id: str, params: dict[str, Any]) -> None:
    """Fail closed if any dynamic transcript or text param contains banned brand names."""
    for key_path, text in _iter_param_strings("", params):
        for lineno, line in enumerate(text.splitlines(), start=1):
            match = _FORBIDDEN_RENDER_BRAND_RE.search(line)
            if match:
                raise RuntimeError(
                    f"{clip_id}: param {key_path!r} failed runtime brand-hygiene gate at line "
                    f"{lineno} (matched {match.group(0)!r}); sanitize or fix source transcript "
                    f"before rendering frames."
                )


@dataclass(frozen=True)
class ClipSpec:
    """Definition for a renderable motion clip, alpha overlay, or static RGBA PNG mask."""

    clip_id: str
    template_rel: str
    scene_id: str | None
    default_duration_s: float
    duration_scale: float = 1.0
    transparent: bool = False
    is_overlay: bool = False
    is_static_png: bool = False
    transcript_name: str | None = None
    optional_transcript: bool = False
    params: dict[str, Any] = field(default_factory=dict)
    preview_times: tuple[float, ...] = ()
    motion_fps: int = 60


CLIP_REGISTRY: tuple[ClipSpec, ...] = (
    # Chapter 1 — Hook
    ClipSpec(
        clip_id="scene_01_pain",
        template_rel="video-demo/motion/scenes/scene_01_pain.html",
        scene_id=None,
        default_duration_s=8.700,
        preview_times=(0.4, 7.6),
    ),
    ClipSpec(
        clip_id="scene_02_os_parity",
        template_rel="video-demo/motion/scenes/scene_02_03_pillars.html",
        scene_id=None,
        default_duration_s=3.500,
        params={"mode": "os_parity"},
        preview_times=(2.8,),
    ),
    ClipSpec(
        clip_id="scene_02_no_markup",
        template_rel="video-demo/motion/scenes/scene_02_03_pillars.html",
        scene_id=None,
        default_duration_s=4.733,
        params={"mode": "no_markup"},
        preview_times=(3.9,),
    ),
    ClipSpec(
        clip_id="scene_03_p2_verify",
        template_rel="video-demo/motion/scenes/terminal_renderer.html",
        scene_id=None,
        default_duration_s=4.500,
        transcript_name="rsi_report.txt",
        params={"mode": "scene_03_p2_verify"},
        preview_times=(3.6,),
    ),
    ClipSpec(
        clip_id="scene_04_arch",
        template_rel="video-demo/motion/scenes/scene_04_05_arch.html",
        scene_id="scene_04",
        default_duration_s=19.617,
        params={"mode": "arch"},
        preview_times=(5.6, 11.4, 17.5),
    ),
    ClipSpec(
        clip_id="scene_05_constellation",
        template_rel="video-demo/motion/scenes/scene_02_03_pillars.html",
        scene_id="scene_05",
        default_duration_s=10.717,
        params={"mode": "constellation"},
        preview_times=(4.0, 9.8),
    ),
    # Chapter 2 — Verification
    ClipSpec(
        clip_id="scene_09_verify_rules",
        template_rel="video-demo/motion/scenes/scene_04_05_arch.html",
        scene_id=None,
        default_duration_s=9.673,
        params={"mode": "verify_rules"},
        preview_times=(9.0,),
    ),
    ClipSpec(
        clip_id="scene_09_rsi_report",
        template_rel="video-demo/motion/scenes/terminal_renderer.html",
        scene_id=None,
        default_duration_s=14.510,
        transcript_name="rsi_report.txt",
        params={"mode": "rsi_report"},
        preview_times=(9.8,),
    ),
    # Chapter 3 — Measured Self-Improvement
    ClipSpec(
        clip_id="scene_11_rsi_kernel",
        template_rel="video-demo/motion/scenes/scene_04_05_arch.html",
        scene_id=None,
        default_duration_s=11.202,
        params={"mode": "rsi_kernel"},
        preview_times=(8.0,),
    ),
    ClipSpec(
        clip_id="scene_11_rsi_bench",
        template_rel="video-demo/motion/scenes/terminal_renderer.html",
        scene_id=None,
        default_duration_s=12.631,
        transcript_name="rsi_bench.txt",
        params={"mode": "rsi_bench"},
        preview_times=(8.2,),
    ),
    ClipSpec(
        clip_id="scene_12_rsi_night",
        template_rel="video-demo/motion/scenes/terminal_renderer.html",
        scene_id="scene_12",
        default_duration_s=20.100,
        transcript_name="rsi_night.txt",
        params={"mode": "rsi_night"},
        preview_times=(9.0, 17.5),
    ),
    # Chapter 5 — Quick Tour Cards & Factory Fallback Schematic
    ClipSpec(
        clip_id="scene_18_tour_card",
        template_rel="video-demo/motion/scenes/tour_card.html",
        scene_id="scene_18",
        default_duration_s=16.267,
        transparent=True,
        params={"card": "scene_18", "transparent": True},
        preview_times=(7.2,),
    ),
    ClipSpec(
        clip_id="scene_19_tour_card",
        template_rel="video-demo/motion/scenes/tour_card.html",
        scene_id="scene_19",
        default_duration_s=16.700,
        transparent=True,
        params={"card": "scene_19", "transparent": True},
        preview_times=(7.6,),
    ),
    ClipSpec(
        clip_id="scene_20_tour_card",
        template_rel="video-demo/motion/scenes/tour_card.html",
        scene_id="scene_20",
        default_duration_s=17.150,
        transparent=True,
        params={"card": "scene_20", "transparent": True},
        preview_times=(4.0, 13.5),
    ),
    ClipSpec(
        clip_id="scene_20_factory_fallback",
        template_rel="video-demo/motion/scenes/scene_20_factory_fallback.html",
        scene_id=None,
        default_duration_s=float(TOUR_CARD_TIMING["scene_20"]["factory_s"]),
        transcript_name="system_status.txt",
        optional_transcript=True,
        preview_times=(4.8,),
    ),
    # Chapter 6 — Install, Open Source CTA, Coda & Outro Sting
    ClipSpec(
        clip_id="scene_21_install",
        template_rel="video-demo/motion/scenes/terminal_renderer.html",
        scene_id="scene_21",
        default_duration_s=15.783,
        params={"mode": "install"},
        preview_times=(2.8, 6.2, 10.6, 15.2),
    ),
    ClipSpec(
        clip_id="scene_22_cta_links",
        template_rel="video-demo/motion/scenes/scene_22_cta_links.html",
        scene_id="scene_22",
        default_duration_s=14.733,
        preview_times=(6.5, 11.2),
    ),
    ClipSpec(
        clip_id="scene_23_coda",
        template_rel="video-demo/motion/scenes/scene_23_coda.html",
        scene_id="scene_23",
        default_duration_s=10.967,
        preview_times=(3.5, 9.6),
    ),
    ClipSpec(
        clip_id="scene_24_sting",
        template_rel="video-demo/motion/scenes/scene_24_sting.html",
        scene_id="scene_24",
        default_duration_s=2.000,
        preview_times=(1.0,),
    ),
    # Active transparent overlay video (used by scene_07 at 10.72-17.30s)
    ClipSpec(
        clip_id="overlay_speed_x3",
        template_rel="video-demo/motion/overlays/speed_badge.html",
        scene_id=None,
        default_duration_s=6.580,
        transparent=True,
        is_overlay=True,
        params={"fastLabel": "x3", "startT": 0.0, "flipT": 5.73},
        preview_times=(2.0, 6.0),
    ),
    # Static RGBA PNG title masks for scene_03's 5 real pillar beats
    ClipSpec(
        clip_id="pillar_01",
        template_rel="video-demo/motion/overlays/pillar_frame.html",
        scene_id=None,
        default_duration_s=0.0,
        transparent=True,
        is_overlay=True,
        is_static_png=True,
        params={
            "pillar": "pillar_01",
            "title": "Agentic IDE & Team Threads",
            "transparent": True,
        },
        preview_times=(0.0,),
    ),
    ClipSpec(
        clip_id="pillar_02",
        template_rel="video-demo/motion/overlays/pillar_frame.html",
        scene_id=None,
        default_duration_s=0.0,
        transparent=True,
        is_overlay=True,
        is_static_png=True,
        params={
            "pillar": "pillar_02",
            "title": "Independent Run Verification",
            "transparent": True,
        },
        preview_times=(0.0,),
    ),
    ClipSpec(
        clip_id="pillar_03",
        template_rel="video-demo/motion/overlays/pillar_frame.html",
        scene_id=None,
        default_duration_s=0.0,
        transparent=True,
        is_overlay=True,
        is_static_png=True,
        params={
            "pillar": "pillar_03",
            "title": "SQLite Memory Vault",
            "transparent": True,
        },
        preview_times=(0.0,),
    ),
    ClipSpec(
        clip_id="pillar_04",
        template_rel="video-demo/motion/overlays/pillar_frame.html",
        scene_id=None,
        default_duration_s=0.0,
        transparent=True,
        is_overlay=True,
        is_static_png=True,
        params={
            "pillar": "pillar_04",
            "title": "Measured Self-Improvement",
            "transparent": True,
        },
        preview_times=(0.0,),
    ),
    ClipSpec(
        clip_id="pillar_05",
        template_rel="video-demo/motion/overlays/pillar_frame.html",
        scene_id=None,
        default_duration_s=0.0,
        transparent=True,
        is_overlay=True,
        is_static_png=True,
        params={
            "pillar": "pillar_05",
            "title": "Native Offline Nodes",
            "transparent": True,
        },
        preview_times=(0.0,),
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
    """Resolve exact 60fps-aligned duration in seconds (including chapter breathers)."""
    if spec.is_static_png:
        return 0.0
    if spec.scene_id and spec.scene_id in scene_durations:
        base_s = scene_durations[spec.scene_id] + CHAPTER_BREATHERS_S.get(spec.scene_id, 0.0)
        n_frames = max(1, round(base_s * spec.duration_scale * FPS))
        return round(n_frames / float(FPS), 3)
    return spec.default_duration_s


def _detect_factory_fallback_at(
    route_report_path: Path, explicit_fallback_at: float | None
) -> float | None:
    """Determine if scene_20 uses the Factory fallback schematic and at what timestamp."""
    if explicit_fallback_at is not None:
        return explicit_fallback_at if explicit_fallback_at > 0 else None
    if not route_report_path.is_file():
        return DEFAULT_FACTORY_FALLBACK_AT_S
    try:
        raw = json.loads(route_report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DEFAULT_FACTORY_FALLBACK_AT_S
    if isinstance(raw, dict):
        verdict = str(raw.get("factory_verdict") or "").strip().lower()
        if verdict in {"use-live", "live", "ok"}:
            return None
    return DEFAULT_FACTORY_FALLBACK_AT_S


def build_clip_params(
    spec: ClipSpec,
    duration_s: float,
    scene_meta: dict[str, dict[str, Any]],
    transcripts_dir: Path,
    *,
    route_report_path: Path = DEFAULT_ROUTE_REPORT,
    factory_fallback_at: float | None = None,
) -> dict[str, Any]:
    """Assemble runtime template params, real transcripts, and manifest beat timings."""
    params: dict[str, Any] = dict(spec.params)

    if spec.transcript_name:
        transcript_path = transcripts_dir / spec.transcript_name
        if transcript_path.is_file():
            params["transcript"] = transcript_path.read_text(encoding="utf-8")
        elif not spec.optional_transcript:
            print(
                f"  [warn] transcript missing at {transcript_path}; using embedded fallback",
                file=sys.stderr,
            )

    if spec.clip_id.endswith("_tour_card") and spec.scene_id in TOUR_CARD_TIMING:
        params["bulletWindows"] = [
            [float(a), float(b)] for a, b in TOUR_CARD_TIMING[spec.scene_id]["bullets"]
        ]

    if spec.clip_id == "scene_20_tour_card":
        fb_at = _detect_factory_fallback_at(route_report_path, factory_fallback_at)
        if fb_at is not None:
            params["factoryFallbackAt"] = round(fb_at, 3)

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
                pause_s = float(metrics["coda_pause_s"])
                coda_beat_s = max(duration_s * 0.68, duration_s - (pause_s + 2.2))
        if coda_beat_s is None:
            coda_beat_s = max(duration_s * 0.69, duration_s - 3.2)
        params["coda_beat_s"] = round(coda_beat_s, 3)
        params["slam_s"] = round(min(coda_beat_s - 2.3, duration_s * 0.46), 3)

    _assert_render_params_brand_clean(spec.clip_id, params)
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
    """Wait for document.fonts and confirm bundled @fontsource families (incl. italic) loaded."""
    loaded_families: list[str] = page.evaluate(
        """async () => {
            await document.fonts.ready;
            await Promise.all([
                document.fonts.load('400 24px "Inter Variable"'),
                document.fonts.load('600 24px "Inter Variable"'),
                document.fonts.load('700 24px "Inter Variable"'),
                document.fonts.load('italic 400 24px "Inter Variable"'),
                document.fonts.load('500 24px "JetBrains Mono"'),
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


def _encoded_frame_to_yuv420p_bt709(image_bytes: bytes) -> bytes:
    """Decode one unique opaque PNG/JPEG frame into exact ITU-R BT.709 TV-range yuv420p."""
    from PIL import Image

    with Image.open(io.BytesIO(image_bytes)) as im:
        rgb_img = im if im.mode == "RGB" else im.convert("RGB")
        if rgb_img.size != (WIDTH, HEIGHT):
            rgb_img = rgb_img.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
        rgb = np.asarray(rgb_img, dtype=np.float32)

    r = rgb[:, :, 0]
    g = rgb[:, :, 1]
    b = rgb[:, :, 2]

    # Exact ITU-R BT.709 limited-range (16..235 luma, 16..240 chroma)
    y = np.rint(16.0 + 0.18258588 * r + 0.61423059 * g + 0.06200706 * b)
    y_u8 = np.clip(y, 16, 235).astype(np.uint8)

    # 2x2 box-averaged RGB before chroma projection (avoids 4:2:0 color aliasing)
    rgb_half = rgb.reshape(HEIGHT // 2, 2, WIDTH // 2, 2, 3).mean(axis=(1, 3))
    rh = rgb_half[:, :, 0]
    gh = rgb_half[:, :, 1]
    bh = rgb_half[:, :, 2]

    cb = np.rint(128.0 - 0.10064373 * rh - 0.33857195 * gh + 0.43921569 * bh)
    cr = np.rint(128.0 + 0.43921569 * rh - 0.39894216 * gh - 0.04027353 * bh)
    cb_u8 = np.clip(cb, 16, 240).astype(np.uint8)
    cr_u8 = np.clip(cr, 16, 240).astype(np.uint8)

    return y_u8.tobytes() + cb_u8.tobytes() + cr_u8.tobytes()


def _build_ffmpeg_command(
    out_path: Path,
    transparent: bool,
    alpha_codec: str,
    *,
    ffmpeg_threads: int = 0,
) -> list[str]:
    """Build exact 60.000fps BT.709 FFmpeg command reading PNG (alpha) or yuv420p (opaque)."""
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
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-colorspace",
                "bt709",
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
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-colorspace",
                "bt709",
                "-r",
                str(FPS),
                str(out_path),
            ]
        return [*base, "-c:v", "copy", str(out_path)]

    # Opaque intermediate: exact BT.709 TV-range yuv420p -> visually-lossless H.264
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
        "-color_range",
        "tv",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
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
        "12",
        "-pix_fmt",
        "yuv420p",
        "-color_range",
        "tv",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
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
    if spec.is_static_png:
        return base_dir / f"{spec.clip_id}.png"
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
    use_png: bool,
) -> bytes:
    """Capture a single 1920x1080 frame via CDP."""
    if transparent or use_png:
        payload: dict[str, Any] = {"format": "png", "optimizeForSpeed": True}
    else:
        payload = {"format": "jpeg", "quality": jpeg_quality}
    resp = cdp.send("Page.captureScreenshot", payload)
    return base64.b64decode(resp["data"])


def _check_alpha_pixels(png_path: Path, spec: ClipSpec) -> str:
    """Verify exact RGBA cutout & surround pixels on transparent templates via Pillow."""
    from PIL import Image

    with Image.open(png_path) as img:
        if img.mode != "RGBA":
            raise RuntimeError(f"{png_path.name}: expected RGBA PNG, got {img.mode}")
        if spec.clip_id.endswith("_tour_card"):
            # Exact PROJECT.md cutout: x=36..1348, y=172..910 (center 692, 541); right rail opaque
            center_a = img.getpixel((692, 541))[3]
            rail_a = img.getpixel((1600, 500))[3]
            if center_a != 0 or rail_a < 250:
                raise RuntimeError(
                    f"{png_path.name}: TourCard cutout alpha check failed "
                    f"(center_alpha={center_a}, rail_alpha={rail_a})"
                )
            return f"RGBA cutout OK (viewport alpha={center_a}, rail alpha={rail_a})"
        if spec.clip_id.startswith("pillar_"):
            # Exact pillar mask cutout: x=112..1808, y=102..1056 (center 960, 580); top frame opaque
            center_a = img.getpixel((960, 580))[3]
            top_px = img.getpixel((960, 12))
            if center_a != 0 or top_px[3] < 250:
                raise RuntimeError(
                    f"{png_path.name}: Pillar mask alpha check failed "
                    f"(center_alpha={center_a}, top_px={top_px})"
                )
            return f"RGBA pillar mask OK (cutout alpha={center_a}, top={top_px[:3]})"
        corner_a = img.getpixel((1900, 20))[3]
        if corner_a != 0:
            raise RuntimeError(
                f"{png_path.name}: overlay background is not transparent (corner alpha={corner_a})"
            )
        return f"RGBA overlay OK (bg alpha={corner_a})"


def render_static_png(
    page: Any,
    base_url: str,
    spec: ClipSpec,
    params: dict[str, Any],
    out_path: Path,
) -> dict[str, Any]:
    """Render a static 1920x1080 RGBA PNG mask (e.g., overlays/pillar_01.png..pillar_05.png)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    fonts = _open_template(page, base_url, spec, params)
    page.evaluate(
        "([t, dur, cfg]) => window.setVideoTime(t, dur, cfg)",
        [0.0, 1.0, params],
    )
    page.screenshot(path=str(out_path), type="png", omit_background=spec.transparent)
    if spec.transparent:
        _check_alpha_pixels(out_path, spec)
    elapsed = round(time.monotonic() - t0, 2)
    return {
        "clip_id": spec.clip_id,
        "output": str(out_path),
        "frames": 1,
        "captured_frames": 1,
        "reused_frames": 0,
        "duration_s": 0.0,
        "transparent": spec.transparent,
        "static_png": True,
        "fonts": fonts,
        "elapsed_s": elapsed,
        "size_bytes": out_path.stat().st_size,
    }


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
    use_png: bool = True,
    ffmpeg_threads: int = 0,
    motion_fps_override: int = 0,
) -> dict[str, Any]:
    """Step template at exact 60.000fps with DOM-hash static-frame reuse into FFmpeg."""
    if spec.is_static_png:
        return render_static_png(page, base_url, spec, params, out_path)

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
                    cur = (
                        raw_img if spec.transparent else _encoded_frame_to_yuv420p_bt709(raw_img)
                    )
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
                        use_png=use_png,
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
                    use_png=use_png,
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


def render_preview_stills(
    page: Any,
    base_url: str,
    specs: list[ClipSpec],
    scene_durations: dict[str, float],
    scene_meta: dict[str, dict[str, Any]],
    transcripts_dir: Path,
    previews_dir: Path,
    *,
    route_report_path: Path = DEFAULT_ROUTE_REPORT,
    factory_fallback_at: float | None = None,
) -> list[dict[str, Any]]:
    """Render hero keyframe PNGs per template into previews_dir for visual QA."""
    previews_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    for spec in specs:
        if not spec.preview_times:
            continue
        duration_s = resolve_clip_duration(spec, scene_durations)
        params = build_clip_params(
            spec,
            duration_s,
            scene_meta,
            transcripts_dir,
            route_report_path=route_report_path,
            factory_fallback_at=factory_fallback_at,
        )
        fonts = _open_template(page, base_url, spec, params)

        for idx, raw_t in enumerate(spec.preview_times, start=1):
            t_sec = 0.0 if spec.is_static_png else min(raw_t, max(0.0, duration_s - 0.05))
            page.evaluate(
                "([t, dur, cfg]) => window.setVideoTime(t, dur, cfg)",
                [t_sec, max(1.0, duration_s), params],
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
    use_png: bool,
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
                if spec.is_static_png:
                    print(f"Rendering static RGBA mask {spec.clip_id} -> {out_path}", flush=True)
                else:
                    n_f = round(dur * FPS)
                    print(
                        f"Rendering {spec.clip_id} ({dur:.3f}s @ {FPS}fps = {n_f} frames) "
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
                    use_png=use_png,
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
        loads[idx] += max(0.5, item[1])
    return [b for b in buckets if b]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Render Dodaios 1920x1080 60fps BT.709 motion clips, alpha overlays & PNG masks."
        ),
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--list",
        action="store_true",
        help="List all registered clips/overlays/masks, resolved durations, and output paths.",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Alias for --list: print resolved clips, durations, and outputs without rendering.",
    )
    mode.add_argument(
        "--preview-stills",
        action="store_true",
        help="Render hero keyframe PNGs per template into previews-dir for visual QA.",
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
        help="Render all registered motion clips, alpha overlays, and pillar masks.",
    )
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--storyboard", type=Path, default=DEFAULT_STORYBOARD)
    parser.add_argument("--transcripts-dir", type=Path, default=DEFAULT_TRANSCRIPTS_DIR)
    parser.add_argument("--route-report", type=Path, default=DEFAULT_ROUTE_REPORT)
    parser.add_argument("--previews-dir", type=Path, default=DEFAULT_PREVIEWS_DIR)
    parser.add_argument("--clips-dir", type=Path, default=DEFAULT_CLIPS_DIR)
    parser.add_argument("--overlays-dir", type=Path, default=DEFAULT_OVERLAYS_DIR)
    parser.add_argument(
        "--factory-fallback-at",
        type=float,
        default=None,
        help=(
            "Timestamp (s) in scene_20_tour_card where Factory switches to fallback caption "
            "(<= 0 disables; default: auto from route-report.json)."
        ),
    )
    parser.add_argument(
        "--alpha-codec",
        choices=("qtrle", "png", "vp9"),
        default="qtrle",
        help="Video codec for transparent alpha overlays & TourCards (default: qtrle in .mov).",
    )
    parser.add_argument(
        "--capture-format",
        choices=("png", "auto", "jpeg"),
        default="png",
        help="Frame capture mode: png (default, lossless zero-ringing) or jpeg.",
    )
    parser.add_argument(
        "--jpeg-quality",
        type=int,
        default=DEFAULT_JPEG_QUALITY,
        help=(
            f"JPEG quality (75-100) for opaque clips when --capture-format=jpeg "
            f"(default: {DEFAULT_JPEG_QUALITY})."
        ),
    )
    parser.add_argument(
        "--motion-fps",
        type=int,
        choices=(0, 30, 60),
        default=0,
        help="Animation stepping rate (0 = per-clip 60fps default; output is always 60.000fps).",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=0,
        help="Parallel Chromium worker processes (0 = auto up to 2 on multi-clip renders).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-render and overwrite existing outputs (always enabled; accepted for CLI parity).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", DEFAULT_PLAYWRIGHT_BROWSERS)

    scene_durations, scene_meta = load_timing_context(args.manifest, args.storyboard)

    if args.list or args.dry_run:
        print(f"Registered motion clips, overlays & masks ({len(CLIP_REGISTRY)} total):")
        for spec in CLIP_REGISTRY:
            dur = resolve_clip_duration(spec, scene_durations)
            out = _output_path_for(spec, args.clips_dir, args.overlays_dir, args.alpha_codec)
            kind = "png-mask" if spec.is_static_png else ("alpha" if spec.transparent else "opaque")
            print(f"  {spec.clip_id:28s} {dur:6.3f}s  {kind:8s}  -> {out}")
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

    use_png = args.capture_format != "jpeg"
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
                        route_report_path=args.route_report,
                        factory_fallback_at=args.factory_fallback_at,
                    )
                    print(f"Done: {len(previews)} preview PNGs written to {args.previews_dir}")
                    return 0
                finally:
                    context.close()
                    browser.close()

        work_items: list[tuple[str, float, dict[str, Any], str]] = []
        for spec in selected:
            dur = resolve_clip_duration(spec, scene_durations)
            params = build_clip_params(
                spec,
                dur,
                scene_meta,
                args.transcripts_dir,
                route_report_path=args.route_report,
                factory_fallback_at=args.factory_fallback_at,
            )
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
                use_png,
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
                        use_png,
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
        merged_by_id: dict[str, dict[str, Any]] = {}
        if args.only and report_path.is_file():
            try:
                prev = json.loads(report_path.read_text(encoding="utf-8"))
                if isinstance(prev, list):
                    for entry in prev:
                        if isinstance(entry, dict) and isinstance(entry.get("clip_id"), str):
                            merged_by_id[entry["clip_id"]] = entry
            except (OSError, ValueError) as exc:
                print(
                    f"  [warn] could not merge existing {report_path}: {exc}",
                    file=sys.stderr,
                )
        for entry in summary:
            merged_by_id[entry["clip_id"]] = entry
        ordered_summary = [
            merged_by_id[s.clip_id] for s in CLIP_REGISTRY if s.clip_id in merged_by_id
        ]
        report_path.write_text(json.dumps(ordered_summary, indent=2) + "\n", encoding="utf-8")
        print(f"Render summary written to {report_path} ({len(ordered_summary)} entries)")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
