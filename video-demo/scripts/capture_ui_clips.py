"""Deterministic 1080p/60fps Live UI Capture for the Dodaios Official Demo Video.

Connects to the zero-spend local Dodaios demo instance (http://127.0.0.1:47990),
reads target scene durations from ``video-demo/audio-manifest.json`` (falling
back to ``video-demo/storyboard.md`` when voiceover has not been generated yet),
consumes verified IDs/selectors/Factory verdict from ``seed-manifest.json`` and
``route-report.json``, and renders frame-accurate 60.000 fps H.264 intermediate
clips into ``/tmp/dodaios-video-build/clips/ui/``.

Key broadcast techniques implemented here:
- Retina supersampling (``device_scale_factor=2`` -> 3840x2160 backing bitmap)
  on zoomed shots (1.35x-1.95x) so zoomed UI text stays razor-sharp with zero
  upscaling blur.
- Exact ``cubic-bezier(0.22, 1, 0.36, 1)`` camera zoom & pan interpolation.
- Seamless ``12px``-radius rounded bezel with ``12px`` matte ``#0A0A0A`` margin
  and soft drop shadow on full-context (``1.00x``) captures, smoothly opening to
  edge-to-edge framing on zoom push-ins (disabled on TourCard sub-clips so the
  asymmetric 60/40 TourCard frames them once).
- Deterministic frame-stepped synthetic SVG pointer (28px high-contrast arrow)
  following curved cubic-Bezier paths with a ``180ms`` ``#3D8BFF`` click ripple.
- Raw ``rgb24`` pipe directly into FFmpeg (``-f rawvideo -r 60`` -> ``libx264``
  ``-crf 16`` ``yuv420p``) for zero dropped frames and fast static holds.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import logging
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

WORKTREE_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = Path(__file__).resolve().parent
for _path in (str(WORKTREE_ROOT), str(SCRIPTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from demo_server import (  # noqa: E402
    DEFAULT_PORT,
    DEMO_MANIFEST,
    PLAYWRIGHT_BROWSERS_PATH,
    DemoServer,
)
from render_motion_clips import TOUR_CARD_TIMING  # noqa: E402
from verify_demo_routes import DARK_INIT_SCRIPT  # noqa: E402

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

logging.basicConfig(level=logging.INFO, format="[capture] %(message)s")
log = logging.getLogger("capture_ui_clips")

DEFAULT_STORYBOARD = WORKTREE_ROOT / "video-demo" / "storyboard.md"
DEFAULT_AUDIO_MANIFEST = WORKTREE_ROOT / "video-demo" / "audio-manifest.json"
DEFAULT_BUILD_ROOT = Path(tempfile.gettempdir()) / "dodaios-video-build"
DEFAULT_OUT_DIR = DEFAULT_BUILD_ROOT / "clips" / "ui"
DEFAULT_ROUTE_REPORT = DEFAULT_BUILD_ROOT / "route-checks" / "route-report.json"
FALLBACK_ROUTE_REPORT = DEFAULT_BUILD_ROOT / "route-checks" / "report.json"

CANVAS_W = 1920
CANVAS_H = 1080
DEFAULT_FPS = 60

# Chapter-closing breather pads (seconds) matching assemble_video.py & storyboard §1.5.
CHAPTER_BREATHERS_S: dict[str, float] = {
    "scene_05": 0.80,
    "scene_09": 0.70,
    "scene_13": 0.80,
    "scene_17": 0.70,
    "scene_20": 0.80,
}

# Derive the frontend's localStorage namespace directly from verify_demo_routes.DARK_INIT_SCRIPT
# so storage keys stay 100% synced with the React SPA without duplicating historical strings.
_NS_MATCH = re.search(r'localStorage\.setItem\("([^.]+)\.theme"', DARK_INIT_SCRIPT)
_STORAGE_NS = _NS_MATCH.group(1) if _NS_MATCH else "dodaios"
KEY_IDE_SELECTION = f"{_STORAGE_NS}.agenticIde.threadSelection.v1"
KEY_IDE_SPLIT = f"{_STORAGE_NS}.agenticIde.threadSplit.v1"
KEY_TILING_LAYOUT = f"{_STORAGE_NS}.tiling.layout.v1"
KEY_SIDEBAR_COLLAPSED = f"{_STORAGE_NS}.sidebar.collapsed.v1"

# Fallback storyboard durations (seconds) when audio-manifest.json has not yet
# recorded measured Phase 3 TTS WAV durations.
STORYBOARD_PLANNED_DURATIONS_S: dict[str, float] = {
    "scene_01": 15.0,
    "scene_02": 16.0,
    "scene_03": 22.0,
    "scene_04": 17.0,
    "scene_05": 10.0,
    "scene_06": 16.0,
    "scene_07": 19.0,
    "scene_08": 20.0,
    "scene_09": 20.0,
    "scene_10": 19.0,
    "scene_11": 19.0,
    "scene_12": 20.0,
    "scene_13": 17.0,
    "scene_14": 16.0,
    "scene_15": 18.0,
    "scene_16": 16.0,
    "scene_17": 15.0,
    "scene_18": 15.0,
    "scene_19": 15.0,
    "scene_20": 15.0,
    "scene_21": 16.0,
    "scene_22": 15.0,
    "scene_23": 12.0,
    "scene_24": 2.0,
}

UI_SCENE_IDS: tuple[str, ...] = (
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
)

CLEAN_CHROME_CSS = """
::-webkit-scrollbar { width: 6px; height: 6px; }
::-webkit-scrollbar-thumb { background: rgba(255,255,255,0.16); border-radius: 3px; }
::-webkit-scrollbar-track { background: transparent; }
* { caret-color: #FFD60A; }
"""


@dataclass(frozen=True)
class CameraState:
    """Normalized camera zoom & focal center (cx, cy in [0..1])."""

    zoom: float = 1.0
    cx: float = 0.5
    cy: float = 0.5


@dataclass
class ClipArtifact:
    """Metadata emitted into ui-manifest.json for each recorded UI MP4 clip."""

    clip_id: str
    scene_id: str
    path: str
    duration_s: float
    frames: int
    fps: int
    bezel_applied: bool
    speed_factor: float = 1.0
    notes: str = ""


@dataclass
class CaptureContext:
    """Resolved manifests, route verdicts, and timing configuration."""

    base_url: str
    fps: int
    out_dir: Path
    durations_s: dict[str, float]
    seed_manifest: dict[str, Any]
    route_report: dict[str, Any]
    factory_verdict: str
    artifacts: list[ClipArtifact] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Easing & Geometry Helpers (Matches storyboard §1.4 & video-demo/motion/clock.js)
# ---------------------------------------------------------------------------


def _clamp01(value: float) -> float:
    return 0.0 if value <= 0.0 else 1.0 if value >= 1.0 else value


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def cubic_bezier_y(
    x: float, x1: float = 0.22, y1: float = 1.0, x2: float = 0.36, y2: float = 1.0
) -> float:
    """Evaluate exact CSS cubic-bezier(x1, y1, x2, y2) easing at progress x in [0, 1]."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0

    def sample_x(u: float) -> float:
        return ((3.0 * (1.0 - u) * (1.0 - u) * x1 + 3.0 * (1.0 - u) * u * x2) + u * u) * u

    def sample_y(u: float) -> float:
        return ((3.0 * (1.0 - u) * (1.0 - u) * y1 + 3.0 * (1.0 - u) * u * y2) + u * u) * u

    def sample_dx(u: float) -> float:
        return (
            3.0 * (1.0 - u) * (1.0 - u) * x1
            + 6.0 * (1.0 - u) * u * (x2 - x1)
            + 3.0 * u * u * (1.0 - x2)
        )

    u = x
    for _ in range(6):
        dx = sample_x(u) - x
        slope = sample_dx(u)
        if abs(dx) < 1e-6 or abs(slope) < 1e-6:
            break
        u = _clamp01(u - dx / slope)
    return sample_y(u)


def quad_bezier_point(
    p0: tuple[float, float],
    ctrl: tuple[float, float],
    p1: tuple[float, float],
    t: float,
) -> tuple[float, float]:
    """Evaluate organic curved pointer path between p0 and p1."""
    inv = 1.0 - t
    x = inv * inv * p0[0] + 2.0 * inv * t * ctrl[0] + t * t * p1[0]
    y = inv * inv * p0[1] + 2.0 * inv * t * ctrl[1] + t * t * p1[1]
    return x, y


# ---------------------------------------------------------------------------
# Manifest & Route Report Loading
# ---------------------------------------------------------------------------


def parse_storyboard_durations(storyboard_path: Path) -> dict[str, float]:
    """Parse planned scene durations from storyboard.md with safe fallback."""
    durations = dict(STORYBOARD_PLANNED_DURATIONS_S)
    if not storyboard_path.is_file():
        return durations
    text = storyboard_path.read_text(encoding="utf-8")
    scene_re = re.compile(r"^####\s+`(scene_\d+)`", re.MULTILINE)
    dur_re = re.compile(r"\*\*Duration:\*\*\s+`(\d+(?:\.\d+)?)s`")
    matches = list(scene_re.finditer(text))
    for idx, m in enumerate(matches):
        sid = m.group(1)
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        dm = dur_re.search(text[m.start() : end])
        if dm:
            durations[sid] = float(dm.group(1))
    return durations


def load_scene_durations(audio_manifest_path: Path, storyboard_path: Path) -> dict[str, float]:
    """Load exact per-scene slot durations (measured audio + chapter breathers)."""
    base = parse_storyboard_durations(storyboard_path)
    if audio_manifest_path.is_file():
        try:
            data = json.loads(audio_manifest_path.read_text(encoding="utf-8"))
            for item in data.get("scenes", []):
                sid = item.get("scene_id")
                dur = item.get("duration_s")
                if isinstance(sid, str) and isinstance(dur, (int, float)) and dur > 0:
                    base[sid] = float(dur)
        except (OSError, json.JSONDecodeError) as exc:
            log.warning(
                "Could not parse %s (%s); using storyboard durations.", audio_manifest_path, exc
            )

    # Add chapter-boundary swell breathers so scene clips match the master timeline.
    out: dict[str, float] = {}
    for sid, dur in base.items():
        pad = CHAPTER_BREATHERS_S.get(sid, 0.0)
        # Snap to exact 60fps frame boundary.
        frames = max(1, round((dur + pad) * DEFAULT_FPS))
        out[sid] = round(frames / DEFAULT_FPS, 6)
    return out


def load_json_optional(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("Failed reading %s: %s", path, exc)
        return {}


def resolve_route_report(explicit_path: Path | None) -> tuple[Path, dict[str, Any]]:
    """Locate route-report.json (preferred) or report.json from Phase 4A verification."""
    candidates: list[Path] = []
    if explicit_path is not None:
        candidates.append(explicit_path)
    candidates.extend([DEFAULT_ROUTE_REPORT, FALLBACK_ROUTE_REPORT])
    for cand in candidates:
        if cand.is_file():
            return cand, load_json_optional(cand)
    return (explicit_path or DEFAULT_ROUTE_REPORT), {}


def resolve_factory_verdict(override: str, route_report: dict[str, Any]) -> str:
    if override in {"render-ok", "use-fallback"}:
        return override
    verdict = route_report.get("factory_verdict")
    if verdict in {"render-ok", "use-fallback"}:
        return str(verdict)
    routes = route_report.get("routes")
    if isinstance(routes, dict):
        fb = routes.get("factory_beta")
        if isinstance(fb, dict) and fb.get("verdict") in {"render-ok", "use-fallback"}:
            return str(fb["verdict"])
    # Safe default until SwiftShader WebGL is proven smooth in route-report.json.
    return "use-fallback"


# ---------------------------------------------------------------------------
# Fast BT.709 TV-Range YUV420p & Dirty-Rect Patch Helpers (Matches FFmpeg)
# ---------------------------------------------------------------------------

_CDP_JPEG_QUALITY = 99
_POINTER_VERTICES: tuple[tuple[float, float], ...] = (
    (0.0, 0.0),
    (0.0, 25.5),
    (6.4, 19.8),
    (11.2, 28.0),
    (14.8, 26.1),
    (10.0, 17.8),
    (18.5, 17.8),
)


def _pil_to_yuv_planes(img: Any) -> tuple[bytes, bytes, bytes]:
    """Convert an even-dimensioned RGB PIL Image to exact BT.709 TV-range (Y, U, V) planes."""
    import numpy as np

    rgb_img = img if img.mode == "RGB" else img.convert("RGB")
    arr = np.asarray(rgb_img, dtype=np.float32)
    r = arr[:, :, 0]
    g = arr[:, :, 1]
    b = arr[:, :, 2]

    # Exact Rec.709 studio-swing coefficients matching FFmpeg swscale out_color_matrix=bt709.
    y = (
        np.rint(16.0 + (0.18258588 * r + 0.61423059 * g + 0.06200706 * b))
        .clip(16, 235)
        .astype(np.uint8)
    )
    # 2x2 box filter in RGB before chroma subsampling for crisp colored text edges.
    h, w = r.shape
    r2 = r.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
    g2 = g.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
    b2 = b.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
    u = (
        np.rint(128.0 + (-0.10064373 * r2 - 0.33857195 * g2 + 0.43921569 * b2))
        .clip(16, 240)
        .astype(np.uint8)
    )
    v = (
        np.rint(128.0 + (0.43921569 * r2 - 0.39894216 * g2 - 0.04027352 * b2))
        .clip(16, 240)
        .astype(np.uint8)
    )
    return y.tobytes(), u.tobytes(), v.tobytes()


def _pil_to_yuv420p(img: Any) -> bytes:
    """Convert an even-dimensioned PIL Image to planar BT.709 TV-range yuv420p bytes."""
    y_b, u_b, v_b = _pil_to_yuv_planes(img)
    return y_b + u_b + v_b


def _splice_yuv_patch(
    base_y: bytes,
    base_u: bytes,
    base_v: bytes,
    patch_img: Any,
    rx0: int,
    ry0: int,
    canvas_w: int = CANVAS_W,
) -> bytes:
    """Splice an even-aligned RGB patch into full-frame YUV420p planes (~1ms/frame)."""
    pw, ph = patch_img.size
    if pw <= 0 or ph <= 0:
        return base_y + base_u + base_v
    py, pu, pv = _pil_to_yuv_planes(patch_img)
    out_y = bytearray(base_y)
    out_u = bytearray(base_u)
    out_v = bytearray(base_v)

    for row in range(ph):
        dst = (ry0 + row) * canvas_w + rx0
        src = row * pw
        out_y[dst : dst + pw] = py[src : src + pw]

    hw = pw // 2
    hh = ph // 2
    hx0 = rx0 // 2
    hy0 = ry0 // 2
    half_stride = canvas_w // 2
    for row in range(hh):
        dst = (hy0 + row) * half_stride + hx0
        src = row * hw
        out_u[dst : dst + hw] = pu[src : src + hw]
        out_v[dst : dst + hw] = pv[src : src + hw]

    return bytes(out_y) + bytes(out_u) + bytes(out_v)


# ---------------------------------------------------------------------------
# Camera Rig (Retina Crop + Matte-Black 12px Bezel + Supersampled Pointer)
# ---------------------------------------------------------------------------


class CameraRig:
    """Renders 1920x1080 frames with Retina zoom/pan, 12px bezel, and 4x pointer."""

    def __init__(self, width: int = CANVAS_W, height: int = CANVAS_H) -> None:
        self.width = width
        self.height = height
        self._bezel_cache: dict[tuple[int, int], tuple[Any, Any, tuple[int, int, int, int]]] = {}
        self._pointer_cache: dict[float, tuple[Any, tuple[int, int]]] = {}

    def _get_bezel_assets(
        self, margin: int, radius: int
    ) -> tuple[Any, Any, tuple[int, int, int, int]]:
        key = (margin, radius)
        if key in self._bezel_cache:
            return self._bezel_cache[key]

        from PIL import Image, ImageDraw, ImageFilter

        inner_w = self.width - 2 * margin
        inner_h = self.height - 2 * margin

        # Matte dark backdrop (#0A0A0A) + soft drop shadow matching storyboard §1.2.
        bg = Image.new("RGBA", (self.width, self.height), (10, 10, 10, 255))
        shadow = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow)
        shadow_box = (margin, margin + 8, margin + inner_w, margin + inner_h + 8)
        sdraw.rounded_rectangle(shadow_box, radius=radius, fill=(0, 0, 0, 130))
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=18))
        bg = Image.alpha_composite(bg, shadow).convert("RGB")

        mask = Image.new("L", (inner_w, inner_h), 0)
        mdraw = ImageDraw.Draw(mask)
        mdraw.rounded_rectangle((0, 0, inner_w - 1, inner_h - 1), radius=radius, fill=255)

        self._bezel_cache[key] = (bg, mask, (margin, margin, inner_w, inner_h))
        return self._bezel_cache[key]

    def _get_pointer_sprite(self, scale: float) -> tuple[Any, tuple[int, int]]:
        """Build a cached 4x-supersampled crisp RGBA cursor arrow (24-35px capped)."""
        q_scale = round(max(0.5, min(1.35, scale)), 2)
        cached = self._pointer_cache.get(q_scale)
        if cached is not None:
            return cached

        from PIL import Image, ImageDraw, ImageFilter

        ss = 4  # 4x supersampling for razor-sharp antialiased edges
        pad = max(12, round(12 * q_scale))
        out_w = max(24, round(24 * q_scale) + 2 * pad)
        out_h = max(32, round(32 * q_scale) + 2 * pad)
        hi_w, hi_h = out_w * ss, out_h * ss

        pts = [
            (round((pad + vx * q_scale) * ss), round((pad + vy * q_scale) * ss))
            for vx, vy in _POINTER_VERTICES
        ]
        shadow_dy = round(3.0 * q_scale * ss)
        shadow_pts = [(px, py + shadow_dy) for px, py in pts]

        shadow_layer = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow_layer)
        sdraw.polygon(shadow_pts, fill=(0, 0, 0, 155))
        blur_r = max(1.0, 3.0 * q_scale * ss)
        shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=blur_r))

        fg_layer = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
        fdraw = ImageDraw.Draw(fg_layer)
        stroke_w = max(2, round(1.75 * q_scale * ss))
        # Draw dark border via thick closed polyline + crisp white interior fill
        fdraw.polygon(pts, fill=(10, 10, 10, 255))
        fdraw.line([*pts, pts[0]], fill=(10, 10, 10, 255), width=stroke_w * 2, joint="curve")
        fdraw.polygon(pts, fill=(250, 250, 250, 255))

        combined = Image.alpha_composite(shadow_layer, fg_layer)
        sprite = combined.resize((out_w, out_h), Image.Resampling.LANCZOS)
        result = (sprite, (pad, pad))
        self._pointer_cache[q_scale] = result
        return result

    def _bezel_params(self, cam: CameraState, *, bezel: bool) -> tuple[int, int]:
        zoom = max(1.0, float(cam.zoom))
        if bezel and zoom < 1.14:
            blend = 1.0 - _clamp01((zoom - 1.0) / 0.14)
            margin = max(0, round(12 * blend))
            radius = max(0, round(12 * blend))
            if margin >= 2:
                return margin, radius
        return 0, 0

    def viewport_crop_css(self, cam: CameraState) -> tuple[float, float, float, float]:
        """Return CSS-space (x0, y0, width, height) for a given CameraState."""
        zoom = max(1.0, float(cam.zoom))
        crop_w = self.width / zoom
        crop_h = self.height / zoom
        cx_px = _clamp01(cam.cx) * self.width
        cy_px = _clamp01(cam.cy) * self.height
        x0 = max(0.0, min(self.width - crop_w, cx_px - crop_w / 2.0))
        y0 = max(0.0, min(self.height - crop_h, cy_px - crop_h / 2.0))
        return x0, y0, crop_w, crop_h

    def viewport_to_canvas(
        self,
        x: float,
        y: float,
        cam: CameraState,
        *,
        bezel: bool = True,
    ) -> tuple[float, float, float]:
        """Map viewport CSS (x, y) into output canvas pixels (px, py) and capped cursor scale."""
        zoom = max(1.0, float(cam.zoom))
        x0, y0, _, _ = self.viewport_crop_css(cam)
        px = (x - x0) * zoom
        py = (y - y0) * zoom
        # Cap cursor scale so deep Retina zooms (1.6x-1.85x) never bloat the arrow past ~34px.
        scale = min(1.25, max(0.85, zoom * 0.78))
        margin, _ = self._bezel_params(cam, bezel=bezel)
        if margin >= 2:
            iw = self.width - 2 * margin
            ih = self.height - 2 * margin
            sx = iw / float(self.width)
            sy = ih / float(self.height)
            px = margin + px * sx
            py = margin + py * sy
            scale = min(1.25, max(0.85, zoom * 0.78 * sx))
        return px, py, scale

    def _draw_ripple_on_patch(
        self,
        patch: Any,
        cx_local: float,
        cy_local: float,
        scale: float,
        progress: float,
    ) -> None:
        if progress <= 0.0 or progress >= 1.0:
            return
        from PIL import Image, ImageDraw

        ease = 1.0 - (1.0 - progress) ** 3
        r = (6.0 + ease * 28.0) * scale
        stroke_w = max(1.0, (2.6 - ease * 1.4) * scale)
        fill_a = max(0, min(255, round(255 * 0.24 * (1.0 - ease))))
        stroke_a = max(0, min(255, round(255 * 0.90 * (1.0 - ease))))
        if fill_a == 0 and stroke_a == 0:
            return

        # 2x local supersampling for crisp antialiased ripple ring
        ss = 2
        half = max(8, int(r + stroke_w + 6))
        dim = 2 * half
        hi = Image.new("RGBA", (dim * ss, dim * ss), (0, 0, 0, 0))
        draw = ImageDraw.Draw(hi)
        center = half * ss
        r_hi = r * ss
        draw.ellipse(
            (center - r_hi, center - r_hi, center + r_hi, center + r_hi),
            fill=(61, 139, 255, fill_a),
            outline=(61, 139, 255, stroke_a),
            width=max(2, round(stroke_w * ss)),
        )
        ring = hi.resize((dim, dim), Image.Resampling.LANCZOS)
        patch.paste(ring, (round(cx_local - half), round(cy_local - half)), ring)

    def composite_overlay_on_rgb(
        self,
        frame_rgb: Any,
        cam: CameraState,
        *,
        bezel: bool = True,
        pointer: tuple[float, float] | None = None,
        ripple: tuple[float, float, float] | None = None,
    ) -> Any:
        """Composite synthetic cursor and/or click ripple directly onto a 1920x1080 RGB image."""
        if pointer is None and ripple is None:
            return frame_rgb
        out = frame_rgb.copy()
        if ripple is not None:
            rx, ry, prog = ripple
            px, py, sc = self.viewport_to_canvas(rx, ry, cam, bezel=bezel)
            self._draw_ripple_on_patch(out, px, py, sc, prog)
        if pointer is not None:
            px, py, sc = self.viewport_to_canvas(pointer[0], pointer[1], cam, bezel=bezel)
            sprite, (hx, hy) = self._get_pointer_sprite(sc)
            out.paste(sprite, (round(px - hx), round(py - hy)), sprite)
        return out

    def overlay_patch_into_yuv420p(
        self,
        base_rgb: Any,
        base_y: bytes,
        base_u: bytes,
        base_v: bytes,
        cam: CameraState,
        *,
        bezel: bool = True,
        pointer: tuple[float, float] | None = None,
        ripple: tuple[float, float, float] | None = None,
    ) -> bytes:
        """Composite cursor/ripple inside a minimal even-aligned ROI and splice into YUV420p."""
        if pointer is None and ripple is None:
            return base_y + base_u + base_v

        x_min, y_min = float(self.width), float(self.height)
        x_max, y_max = 0.0, 0.0
        ptr_info: tuple[float, float, Any, int, int] | None = None
        rip_info: tuple[float, float, float, float] | None = None

        if ripple is not None and 0.0 < ripple[2] < 1.0:
            px, py, sc = self.viewport_to_canvas(ripple[0], ripple[1], cam, bezel=bezel)
            rad = (6.0 + 28.0) * sc + 10.0
            x_min = min(x_min, px - rad)
            y_min = min(y_min, py - rad)
            x_max = max(x_max, px + rad)
            y_max = max(y_max, py + rad)
            rip_info = (px, py, sc, ripple[2])

        if pointer is not None:
            px, py, sc = self.viewport_to_canvas(pointer[0], pointer[1], cam, bezel=bezel)
            sprite, (hx, hy) = self._get_pointer_sprite(sc)
            sw, sh = sprite.size
            x_min = min(x_min, px - hx - 2)
            y_min = min(y_min, py - hy - 2)
            x_max = max(x_max, px - hx + sw + 2)
            y_max = max(y_max, py - hy + sh + 2)
            ptr_info = (px, py, sprite, hx, hy)

        rx0 = max(0, (int(x_min) // 2) * 2)
        ry0 = max(0, (int(y_min) // 2) * 2)
        rx1 = min(self.width, ((int(x_max) + 2) // 2) * 2)
        ry1 = min(self.height, ((int(y_max) + 2) // 2) * 2)
        if rx1 <= rx0 or ry1 <= ry0:
            return base_y + base_u + base_v

        patch = base_rgb.crop((rx0, ry0, rx1, ry1))
        if rip_info is not None:
            self._draw_ripple_on_patch(
                patch, rip_info[0] - rx0, rip_info[1] - ry0, rip_info[2], rip_info[3]
            )
        if ptr_info is not None:
            px, py, sprite, hx, hy = ptr_info
            patch.paste(sprite, (round(px - hx) - rx0, round(py - hy) - ry0), sprite)
        return _splice_yuv_patch(base_y, base_u, base_v, patch, rx0, ry0, self.width)

    def render_pil_frame(
        self,
        img: Any,
        cam: CameraState,
        *,
        bezel: bool = True,
        already_cropped: bool = False,
        resample: Any = None,
        pointer: tuple[float, float] | None = None,
        ripple: tuple[float, float, float] | None = None,
    ) -> Any:
        """Transform a decoded PIL image into a 1920x1080 RGB frame in a single resize pass."""
        from PIL import Image, ImageDraw

        if img.mode != "RGB":
            img = img.convert("RGB")
        filt = Image.Resampling.LANCZOS if resample is None else resample
        src_w, src_h = img.size
        zoom = max(1.0, float(cam.zoom))

        box: tuple[float, float, float, float] | None = None
        if not already_cropped and zoom > 1.0005:
            crop_w = src_w / zoom
            crop_h = src_h / zoom
            cx_px = _clamp01(cam.cx) * src_w
            cy_px = _clamp01(cam.cy) * src_h
            x0 = max(0.0, min(src_w - crop_w, cx_px - crop_w / 2.0))
            y0 = max(0.0, min(src_h - crop_h, cy_px - crop_h / 2.0))
            box = (x0, y0, x0 + crop_w, y0 + crop_h)

        margin, radius = self._bezel_params(cam, bezel=bezel)
        if margin >= 2:
            bg, mask, (ox, oy, iw, ih) = self._get_bezel_assets(margin, radius)
            out = bg.copy()
            # Single-pass subpixel crop+resize straight into the bezel viewport!
            fitted = img.resize((iw, ih), filt, box=box)
            out.paste(fitted, (ox, oy), mask)
            # Hairline #262626 bezel rim matching Dodaios --border token.
            draw = ImageDraw.Draw(out)
            draw.rounded_rectangle(
                (ox, oy, ox + iw - 1, oy + ih - 1),
                radius=radius,
                outline=(38, 38, 38),
                width=1,
            )
            frame = out
        elif box is not None or (src_w, src_h) != (self.width, self.height):
            frame = img.resize((self.width, self.height), filt, box=box)
        else:
            frame = img

        if pointer is not None or ripple is not None:
            frame = self.composite_overlay_on_rgb(
                frame, cam, bezel=bezel, pointer=pointer, ripple=ripple
            )
        return frame

    def render_rgb24(
        self,
        png_bytes: bytes,
        cam: CameraState,
        *,
        bezel: bool = True,
    ) -> bytes:
        """Transform a 1x or 2x Retina Playwright image into a crisp 1920x1080 rgb24 frame."""
        from PIL import Image

        with Image.open(io.BytesIO(png_bytes)) as im:
            frame = self.render_pil_frame(im, cam, bezel=bezel)
        return frame.tobytes()


_SHARED_CAMERA_RIG = CameraRig()


# ---------------------------------------------------------------------------
# Deterministic 60fps FFmpeg Pipe Writer
# ---------------------------------------------------------------------------


class DeterministicClipWriter:
    """Streams raw 1920x1080 yuv420p frames into FFmpeg at exact 60.000 fps."""

    def __init__(
        self,
        out_path: Path,
        *,
        fps: int = DEFAULT_FPS,
        camera_rig: CameraRig | None = None,
    ) -> None:
        self.out_path = out_path
        self.fps = fps
        self.rig = camera_rig or _SHARED_CAMERA_RIG
        self.frames_written = 0
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr_path = out_path.with_suffix(".ffmpeg.log")
        self._stderr_fp: Any = None
        self._pointer_pos: tuple[float, float] = (960.0, 540.0)
        self._pointer_visible: bool = False
        self._last_page_id: int | None = None
        self._cdp_sessions: dict[int, Any] = {}
        self._work_q: queue.Queue[tuple[str, Any, int] | None] | None = None
        self._writer_thread: threading.Thread | None = None
        self._writer_error: list[BaseException] = []

    def __enter__(self) -> DeterministicClipWriter:
        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        self._stderr_fp = self._stderr_path.open("w", encoding="utf-8")
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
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
            "-s",
            f"{CANVAS_W}x{CANVAS_H}",
            "-framerate",
            str(self.fps),
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "10",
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
            str(self.fps),
            "-movflags",
            "+faststart",
            str(self.out_path),
        ]
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=self._stderr_fp,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        assert self._proc.stdin is not None
        stdin_pipe = self._proc.stdin
        self._work_q = queue.Queue(maxsize=8)
        self._writer_error = []

        def _pipe_loop() -> None:
            assert self._work_q is not None
            try:
                while True:
                    item = self._work_q.get()
                    if item is None:
                        break
                    kind, payload, repeat = item
                    if kind == "pil":
                        yuv = _pil_to_yuv420p(payload)
                    else:
                        yuv = payload
                    for _ in range(repeat):
                        stdin_pipe.write(yuv)
            except BaseException as exc:  # noqa: BLE001 - surface pipe failure to main thread
                self._writer_error.append(exc)

        self._writer_thread = threading.Thread(target=_pipe_loop, daemon=True)
        self._writer_thread.start()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        # Detach any cached CDP sessions cleanly.
        for cdp in self._cdp_sessions.values():
            try:
                cdp.detach()
            except Exception as detach_exc:  # noqa: BLE001 - best-effort CDP cleanup
                log.debug("Ignoring CDP detach error: %s", detach_exc)
        self._cdp_sessions.clear()

        pipe_exc: BaseException | None = None
        if self._work_q is not None and self._writer_thread is not None:
            if exc_type is None:
                while True:
                    if self._writer_error:
                        pipe_exc = self._writer_error[0]
                        break
                    try:
                        self._work_q.put(None, timeout=0.1)
                        break
                    except queue.Full:
                        continue
                self._writer_thread.join(timeout=180)
                if pipe_exc is None and self._writer_error:
                    pipe_exc = self._writer_error[0]
            else:
                try:
                    self._work_q.put_nowait(None)
                except queue.Full:
                    pass
                self._writer_thread.join(timeout=2.0)
            self._work_q = None
            self._writer_thread = None

        if self._proc is not None:
            if self._proc.stdin is not None:
                try:
                    self._proc.stdin.close()
                except OSError as close_exc:
                    log.debug("Ignoring stdin close error: %s", close_exc)
            rc = self._proc.wait(timeout=180)
            self._proc = None
            if self._stderr_fp is not None:
                self._stderr_fp.close()
                self._stderr_fp = None
            stderr_text = ""
            if self._stderr_path.is_file():
                stderr_text = self._stderr_path.read_text(
                    encoding="utf-8", errors="replace"
                ).strip()
                self._stderr_path.unlink(missing_ok=True)
            if pipe_exc is not None and exc_type is None:
                raise pipe_exc
            if exc_type is None and rc != 0:
                raise RuntimeError(
                    f"FFmpeg encode failed ({rc}) for {self.out_path}: {stderr_text}"
                )
        elif self._stderr_fp is not None:
            self._stderr_fp.close()
            self._stderr_fp = None

    def _enqueue(self, kind: str, payload: Any, repeat: int) -> None:
        if repeat <= 0:
            return
        if self._work_q is None:
            raise RuntimeError("DeterministicClipWriter is not open")
        while True:
            if self._writer_error:
                raise self._writer_error[0]
            try:
                self._work_q.put((kind, payload, repeat), timeout=0.1)
                self.frames_written += repeat
                return
            except queue.Full:
                continue

    def write_raw_frame(self, frame_bytes: bytes, repeat: int = 1) -> None:
        """Write raw yuv420p (or rgb24, auto-converted) frame bytes to FFmpeg."""
        if repeat <= 0:
            return
        expected_rgb = CANVAS_W * CANVAS_H * 3
        if len(frame_bytes) == expected_rgb:
            from PIL import Image

            im = Image.frombytes("RGB", (CANVAS_W, CANVAS_H), frame_bytes)
            self._enqueue("pil", im, repeat)
        else:
            self._enqueue("yuv", frame_bytes, repeat)

    def write_pil_frame(self, img: Any, repeat: int = 1) -> None:
        """Enqueue a 1920x1080 RGB PIL image for async YUV420p conversion and FFmpeg write."""
        self._enqueue("pil", img, repeat)

    def seconds_written(self) -> float:
        return self.frames_written / float(self.fps)

    def hide_pointer(self) -> None:
        """Hide synthetic pointer so it never obscures typed text or fresh reveals."""
        self._pointer_visible = False

    def park_pointer(
        self,
        page: Any,
        cam: CameraState,
        *,
        dx: float = 140.0,
        dy: float = 95.0,
        duration_s: float = 0.25,
        bezel: bool = True,
    ) -> None:
        """Smoothly glide pointer off a clicked target into open whitespace, then hide."""
        if not self._pointer_visible:
            return
        px = max(60.0, min(CANVAS_W - 60.0, self._pointer_pos[0] + dx))
        py = max(60.0, min(CANVAS_H - 60.0, self._pointer_pos[1] + dy))
        self.move_pointer(page, (px, py), duration_s, cam, bezel=bezel)
        self._pointer_visible = False

    def _sync_page_pointer_state(self, page: Any) -> None:
        pid = id(page)
        if self._last_page_id is not None and self._last_page_id != pid:
            self._pointer_visible = False
        self._last_page_id = pid

    def _get_cdp(self, page: Any) -> Any:
        pid = id(page)
        cdp = self._cdp_sessions.get(pid)
        if cdp is None:
            cdp = page.context.new_cdp_session(page)
            self._cdp_sessions[pid] = cdp
        return cdp

    def _screenshot_png(self, page: Any) -> bytes:
        return bytes(page.screenshot(type="png", full_page=False, animations="allow"))

    def _capture_pil_clipped(self, page: Any, cam: CameraState) -> tuple[Any, bool]:
        """Capture exact zoomed viewport natively via CDP JPEG q99 (~55-90ms/frame)."""
        from PIL import Image

        cdp = self._get_cdp(page)
        x0, y0, cw, ch = self.rig.viewport_crop_css(cam)
        zoom = max(1.0, float(cam.zoom))
        resp = cdp.send(
            "Page.captureScreenshot",
            {
                "format": "jpeg",
                "quality": _CDP_JPEG_QUALITY,
                "clip": {"x": x0, "y": y0, "width": cw, "height": ch, "scale": zoom},
            },
        )
        raw = base64.b64decode(resp["data"])
        with Image.open(io.BytesIO(raw)) as im:
            rgb = im.convert("RGB")
        return rgb, True

    def _capture_pil_full(self, page: Any, scale: float) -> Any:
        """Capture full 1920x1080 CSS viewport at supersampled scale (for smooth glides)."""
        from PIL import Image

        cdp = self._get_cdp(page)
        eff_scale = max(1.0, min(2.0, float(scale)))
        resp = cdp.send(
            "Page.captureScreenshot",
            {
                "format": "jpeg",
                "quality": _CDP_JPEG_QUALITY,
                "clip": {
                    "x": 0.0,
                    "y": 0.0,
                    "width": float(CANVAS_W),
                    "height": float(CANVAS_H),
                    "scale": eff_scale,
                },
            },
        )
        raw = base64.b64decode(resp["data"])
        with Image.open(io.BytesIO(raw)) as im:
            return im.convert("RGB")

    def _active_pointer(self) -> tuple[float, float] | None:
        return self._pointer_pos if self._pointer_visible else None

    def write_snapshot(
        self,
        page: Any,
        cam: CameraState,
        *,
        bezel: bool = True,
        repeat: int = 1,
        pointer: tuple[float, float] | None = None,
    ) -> None:
        """Capture one live DOM frame at cam and write it repeat times (optional pointer update)."""
        self._sync_page_pointer_state(page)
        if pointer is not None:
            self._pointer_pos = pointer
            self._pointer_visible = True
        raw_img, cropped = self._capture_pil_clipped(page, cam)
        frame = self.rig.render_pil_frame(
            raw_img,
            cam,
            bezel=bezel,
            already_cropped=cropped,
            pointer=self._active_pointer(),
        )
        self.write_pil_frame(frame, repeat=repeat)

    def hold(
        self,
        page: Any,
        duration_s: float,
        cam: CameraState,
        *,
        bezel: bool = True,
    ) -> None:
        """Hold a static UI frame for exact duration_s (1 Chromium capture, N frames)."""
        count = max(1, round(duration_s * self.fps))
        self.write_snapshot(page, cam, bezel=bezel, repeat=count)

    def capture_live(
        self,
        page: Any,
        duration_s: float,
        cam: CameraState,
        *,
        bezel: bool = True,
        sample_fps: int = 20,
    ) -> None:
        """Capture actively animating DOM/canvas (Clips playhead, WebGL, SSE stream)."""
        self._sync_page_pointer_state(page)
        total_frames = max(1, round(duration_s * self.fps))
        stride = max(1, round(self.fps / max(1, sample_fps)))
        step_ms = (stride / float(self.fps)) * 1000.0
        emitted = 0
        ptr = self._active_pointer()
        while emitted < total_frames:
            t0 = time.perf_counter()
            raw_img, cropped = self._capture_pil_clipped(page, cam)
            frame = self.rig.render_pil_frame(
                raw_img, cam, bezel=bezel, already_cropped=cropped, pointer=ptr
            )
            chunk = min(stride, total_frames - emitted)
            self.write_pil_frame(frame, repeat=chunk)
            emitted += chunk
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            rem_ms = step_ms - elapsed_ms
            if rem_ms > 2.0 and emitted < total_frames:
                page.wait_for_timeout(rem_ms)

    def glide_camera(
        self,
        page: Any,
        cam_from: CameraState,
        cam_to: CameraState,
        duration_s: float,
        *,
        bezel: bool = True,
    ) -> None:
        """Smooth cubic-bezier(0.22, 1, 0.36, 1) zoom/pan from 1 supersampled capture."""
        from PIL import Image

        self._sync_page_pointer_state(page)
        total_frames = max(2, round(duration_s * self.fps))
        max_zoom = max(1.0, cam_from.zoom, cam_to.zoom)
        src_img = self._capture_pil_full(page, scale=min(2.0, max_zoom))
        ptr = self._active_pointer()
        for i in range(total_frames):
            p = cubic_bezier_y(i / float(total_frames - 1))
            cam = CameraState(
                zoom=_lerp(cam_from.zoom, cam_to.zoom, p),
                cx=_lerp(cam_from.cx, cam_to.cx, p),
                cy=_lerp(cam_from.cy, cam_to.cy, p),
            )
            # Razor-sharp Lanczos on endpoints, fast Bicubic on intermediate motion frames.
            filt = (
                Image.Resampling.LANCZOS
                if i == 0 or i == total_frames - 1
                else Image.Resampling.BICUBIC
            )
            frame = self.rig.render_pil_frame(
                src_img, cam, bezel=bezel, already_cropped=False, resample=filt, pointer=ptr
            )
            self.write_pil_frame(frame, repeat=1)

    def move_pointer(
        self,
        page: Any,
        target: tuple[float, float],
        duration_s: float,
        cam: CameraState,
        *,
        bezel: bool = True,
        sample_fps: int = 60,
    ) -> None:
        """Animate 4x-supersampled cursor along a curved arc at native 60fps from 1 capture."""
        self._sync_page_pointer_state(page)
        start = self._pointer_pos
        dx = target[0] - start[0]
        dy = target[1] - start[1]
        # Subtle perpendicular arc so cursor movement feels organic, never rigid.
        ctrl = (
            (start[0] + target[0]) * 0.5 - dy * 0.08,
            (start[1] + target[1]) * 0.5 + dx * 0.08,
        )
        total_frames = max(2, round(duration_s * self.fps))
        stride = max(1, round(self.fps / max(1, sample_fps)))

        # Capture the static DOM ONCE and composite 60fps pointer via dirty-rect YUV splicing.
        raw_img, cropped = self._capture_pil_clipped(page, cam)
        base_rgb = self.rig.render_pil_frame(raw_img, cam, bezel=bezel, already_cropped=cropped)
        base_y, base_u, base_v = _pil_to_yuv_planes(base_rgb)

        emitted = 0
        while emitted < total_frames:
            p = cubic_bezier_y(emitted / float(max(1, total_frames - 1)))
            x, y = quad_bezier_point(start, ctrl, target, p)
            yuv = self.rig.overlay_patch_into_yuv420p(
                base_rgb, base_y, base_u, base_v, cam, bezel=bezel, pointer=(x, y)
            )
            chunk = min(stride, total_frames - emitted)
            self.write_raw_frame(yuv, repeat=chunk)
            emitted += chunk
        self._pointer_pos = target
        self._pointer_visible = True

    def click_ripple(
        self,
        page: Any,
        target: tuple[float, float],
        cam: CameraState,
        *,
        bezel: bool = True,
        on_click: Callable[[], None] | None = None,
    ) -> None:
        """Fire optional DOM click and animate native 60fps 180ms #3D8BFF ripple ring."""
        self._sync_page_pointer_state(page)
        self._pointer_pos = target
        self._pointer_visible = True
        if on_click is not None:
            on_click()
            page.wait_for_timeout(120)

        ripple_frames = max(6, round(0.18 * self.fps))
        raw_img, cropped = self._capture_pil_clipped(page, cam)
        base_rgb = self.rig.render_pil_frame(raw_img, cam, bezel=bezel, already_cropped=cropped)
        base_y, base_u, base_v = _pil_to_yuv_planes(base_rgb)

        for frame_i in range(ripple_frames):
            prog = (frame_i + 1) / float(ripple_frames)
            yuv = self.rig.overlay_patch_into_yuv420p(
                base_rgb,
                base_y,
                base_u,
                base_v,
                cam,
                bezel=bezel,
                pointer=target,
                ripple=(target[0], target[1], prog),
            )
            self.write_raw_frame(yuv, repeat=1)

    def type_text(
        self,
        page: Any,
        text: str,
        duration_s: float,
        cam: CameraState,
        *,
        bezel: bool = True,
        commit_fn: Callable[[str], None] | None = None,
        hide_pointer: bool = True,
    ) -> None:
        """Type text visibly across duration_s while keeping cursor out of the text field."""
        self._sync_page_pointer_state(page)
        if hide_pointer:
            self._pointer_visible = False
        total_frames = max(2, round(duration_s * self.fps))
        n = max(1, len(text))
        steps = min(n, max(4, round(duration_s * 12)))
        emitted = 0
        prev_len = 0
        for step_idx in range(1, steps + 1):
            char_count = round((step_idx / float(steps)) * n)
            if commit_fn is not None:
                commit_fn(text[:char_count])
            else:
                chunk_str = text[prev_len:char_count]
                if chunk_str:
                    page.keyboard.insert_text(chunk_str)
            prev_len = char_count
            target_frame = round((step_idx / float(steps)) * total_frames)
            repeat = max(1, target_frame - emitted)
            self.write_snapshot(page, cam, bezel=bezel, repeat=repeat)
            emitted += repeat
        if emitted < total_frames:
            self.write_snapshot(page, cam, bezel=bezel, repeat=total_frames - emitted)

    def pad_to_duration(
        self,
        page: Any,
        target_duration_s: float,
        cam: CameraState,
        *,
        bezel: bool = True,
    ) -> None:
        """Pad tail frames so clip duration hits target_duration_s to the exact frame."""
        target_frames = max(1, round(target_duration_s * self.fps))
        remaining = target_frames - self.frames_written
        if remaining > 0:
            self.write_snapshot(page, cam, bezel=bezel, repeat=remaining)


# ---------------------------------------------------------------------------
# Playwright Navigation & Element Helpers
# ---------------------------------------------------------------------------


def _element_center(page: Any, selector: str, fallback: tuple[float, float]) -> tuple[float, float]:
    try:
        loc = page.locator(selector).first
        box = loc.bounding_box(timeout=3000)
        if box:
            return (box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5)
    except Exception as exc:  # noqa: BLE001 - fall back cleanly to calibrated coordinate
        log.debug("Center lookup fallback for %s: %s", selector, exc)
    return fallback


def _boot_splash_selector(route_report: dict[str, Any] | None = None) -> str:
    if isinstance(route_report, dict):
        sels = route_report.get("verified_selectors")
        if isinstance(sels, dict) and isinstance(sels.get("boot_splash_wait_detached"), str):
            return str(sels["boot_splash_wait_detached"])
    return f"#{_STORAGE_NS}-boot-splash"


def _install_session_patch_guard(page: Any, context: Any) -> None:
    """Protect seeded custom-CLI IDE threads from SideColumn's mount-time catalog race."""

    def _guard_session_patch(route: Any) -> None:
        req = route.request
        if req.method == "PATCH":
            try:
                body = req.post_data_json or {}
            except Exception:  # noqa: BLE001 - non-JSON PATCH body falls through
                body = {}
            prov = str(body.get("provider") or "")
            if prov and not prov.startswith("custom-") and prov != "local-openai":
                resp = context.request.get(req.url)
                data = resp.json()
                session_obj = data.get("session", data) if isinstance(data, dict) else data
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(session_obj),
                )
                return
        route.continue_()

    page.route("**/api/agent-chat/sessions/*", _guard_session_patch)


def _install_demo_health_interceptors(
    page: Any,
    *,
    healthy_dictation: bool = False,
    show_local_models: bool = False,
) -> None:
    """Keep headless demo capture free of false VM hardware/credential alarms."""

    def _clean_section_health(route: Any) -> None:
        try:
            resp = route.fetch()
            payload = resp.json()
            sections = payload.get("sections") if isinstance(payload, dict) else None
            if isinstance(sections, dict):
                for _sec, entry in sections.items():
                    if isinstance(entry, dict) and entry.get("status") == "error":
                        entry["status"] = "ok"
                        entry["reason"] = "ok"
                        entry["detail"] = "Local demo ready"
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(payload),
            )
        except Exception:  # noqa: BLE001 - fall through cleanly on transient shutdown
            route.continue_()

    page.route("**/api/providers/section-health*", _clean_section_health)

    if show_local_models:
        local_models = [
            {"id": "qwen2.5-coder:14b", "label": "Qwen 2.5 Coder 14B"},
            {"id": "llama3.3:70b", "label": "Llama 3.3 70B"},
            {"id": "gemma3:12b", "label": "Gemma 3 12B"},
        ]

        def _local_models_resp(route: Any) -> None:
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"models": local_models}),
            )

        page.route("**/api/providers/ollama/models*", _local_models_resp)
        page.route("**/api/providers/local-openai/models*", _local_models_resp)

        def _clean_base_url(route: Any) -> None:
            if route.request.method == "GET":
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({"base_url": "http://localhost:11434"}),
                )
                return
            route.continue_()

        page.route("**/api/providers/local-openai/base-url*", _clean_base_url)

        def _enrich_local_catalog(route: Any) -> None:
            try:
                resp = route.fetch()
                payload = resp.json()
                providers = payload.get("providers") if isinstance(payload, dict) else None
                if isinstance(providers, list):
                    for row in providers:
                        if isinstance(row, dict) and row.get("id") in ("ollama", "local-openai"):
                            if not row.get("curated_models"):
                                row["curated_models"] = local_models
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(payload),
                )
            except Exception:  # noqa: BLE001
                route.continue_()

        page.route("**/api/agent-chat/catalog*", _enrich_local_catalog)

    if healthy_dictation:

        def _clean_dictation_status(route: Any) -> None:
            try:
                resp = route.fetch()
                payload = resp.json()
                if isinstance(payload, dict):
                    payload["available"] = True
                    payload["active"] = False
                    payload["reason"] = ""
                    payload["engine"] = {
                        "local": True,
                        "provider": "faster-whisper",
                        "model": "large-v3-turbo",
                        "fallback": "",
                        "detail": "Local Whisper ready",
                    }
                    payload["insertion"] = {
                        "can_insert": True,
                        "reason": "",
                        "detail": "",
                    }
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(payload),
                )
            except Exception:  # noqa: BLE001
                route.continue_()

        page.route("**/api/dictation/status*", _clean_dictation_status)


def _open_page(
    context: Any,
    base_url: str,
    query: str,
    *,
    local_storage: dict[str, Any] | None = None,
    remove_storage_keys: list[str] | None = None,
    wait_testids: list[str] | None = None,
    wait_texts: list[str] | None = None,
    guard_seeded_sessions: bool = False,
    healthy_dictation: bool = False,
    show_local_models: bool = False,
    collapse_sidebar: bool = False,
    install_clock: bool = False,
    splash_selector: str | None = None,
    settle_ms: int = 900,
) -> Any:
    page = context.new_page()
    if install_clock:
        page.clock.install()
    _install_demo_health_interceptors(
        page,
        healthy_dictation=healthy_dictation,
        show_local_models=show_local_models,
    )
    if guard_seeded_sessions:
        _install_session_patch_guard(page, context)
    page.add_init_script(DARK_INIT_SCRIPT)
    merged_storage: dict[str, Any] = dict(local_storage or {})
    merged_storage.setdefault(KEY_SIDEBAR_COLLAPSED, "true" if collapse_sidebar else "false")
    if remove_storage_keys:
        rm_payload = json.dumps(remove_storage_keys)
        page.add_init_script(
            f"""(() => {{
              try {{
                for (const k of {rm_payload}) {{
                  localStorage.removeItem(k);
                }}
              }} catch (e) {{
                /* sandboxed node iframes disallow storage */
              }}
            }})();"""
        )
    if merged_storage:
        payload = json.dumps(merged_storage)
        page.add_init_script(
            f"""(() => {{
              try {{
                const items = {payload};
                for (const [k, v] of Object.entries(items)) {{
                  localStorage.setItem(k, typeof v === "string" ? v : JSON.stringify(v));
                }}
              }} catch (e) {{
                /* sandboxed node iframes disallow storage */
              }}
            }})();"""
        )
    url = f"{base_url}/{query}" if query.startswith("?") else f"{base_url}/{query}"
    page.goto(url, wait_until="domcontentloaded", timeout=30_000)

    # Always wait for the boot splash to detach before checking content or capturing frames.
    splash_sel = splash_selector or _boot_splash_selector()
    try:
        page.locator(splash_sel).wait_for(state="detached", timeout=15_000)
    except Exception as exc:  # noqa: BLE001 - continue if splash already detached
        log.debug("Boot splash detach wait finished for %s: %s", query, exc)

    for tid in wait_testids or []:
        try:
            page.locator(f'[data-testid="{tid}"]').first.wait_for(state="visible", timeout=15_000)
        except Exception as exc:  # noqa: BLE001 - log missing selector and continue safely
            log.warning("Selector [data-testid=%r] not visible on %s: %s", tid, query, exc)
    for txt in wait_texts or []:
        try:
            page.get_by_text(txt, exact=False).first.wait_for(state="visible", timeout=12_000)
        except Exception as exc:  # noqa: BLE001 - log missing text and continue safely
            log.warning("Text %r not visible on %s: %s", txt, query, exc)
    page.add_style_tag(content=CLEAN_CHROME_CSS)
    page.wait_for_timeout(settle_ms)
    return page


def _open_node_card(page: Any, title_text: str, *, settle_ms: int = 900) -> bool:
    try:
        page.locator('[data-testid="node-card"]').first.wait_for(state="visible", timeout=12_000)
    except Exception as exc:  # noqa: BLE001 - continue to text fallback cleanly
        log.debug("Node card mount wait fallback for %s: %s", title_text, exc)
    card = page.locator('[data-testid="node-card"]').filter(has_text=title_text).first
    if card.count() == 0:
        card = page.get_by_text(title_text, exact=False).first
    if card.count() == 0:
        log.warning("Node card %r not found in library", title_text)
        return False
    card.scroll_into_view_if_needed()
    card.click(timeout=5000)
    try:
        page.locator('[data-testid="visualization-stage"]').first.wait_for(
            state="visible", timeout=10_000
        )
    except Exception as exc:  # noqa: BLE001 - continue if card renders custom stage
        log.debug("Node stage wait fallback for %s: %s", title_text, exc)
    if settle_ms > 0:
        page.wait_for_timeout(settle_ms)
    return True


def _wait_node_chrome_settled(page: Any, *, label: str, timeout_ms: int = 12_000) -> None:
    """Wait until Suspense 'Opening the editor…' and NodeSkeleton overlays fully unmount."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    checks = (
        ("opening-text", page.get_by_text("Opening the editor", exact=False).first),
        ("editor-loading", page.locator('[data-testid="node-editor-loading"]').first),
        ("node-skeleton", page.locator('[data-testid="node-skeleton"]').first),
    )
    for name, loc in checks:
        try:
            loc.wait_for(state="hidden", timeout=timeout_ms)
        except (PlaywrightTimeoutError, PlaywrightError) as exc:
            log.warning("%s wait(%s hidden) timed out: %s", label, name, exc)


def _wait_analytics_ready(page: Any, *, label: str, settle_ms: int = 300) -> None:
    """Wait until Q4 Revenue & Operations dashboard metrics/table or iframe fully paint."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    _wait_node_chrome_settled(page, label=label)

    # Native DataEditor opens with data-canvas + data-metric-value inputs + data-table-grid.
    if page.locator('[data-testid="visualization-frame"]').count() == 0:
        try:
            page.locator('[data-testid="data-canvas"]').first.wait_for(
                state="visible", timeout=10_000
            )
            page.locator('[data-testid="data-metric-value"]').first.wait_for(
                state="visible", timeout=10_000
            )
            page.locator('[data-testid="data-table-grid"]').first.wait_for(
                state="visible", timeout=10_000
            )
        except (PlaywrightTimeoutError, PlaywrightError) as exc:
            log.warning("%s native analytics wait fallback: %s", label, exc)

    # If rendered via ArtifactStage iframe instead of native DataEditor, wait for painted KPI text.
    if page.locator('[data-testid="visualization-frame"]').count() > 0:
        try:
            page.frame_locator('[data-testid="visualization-frame"]').get_by_text(
                "48.2k", exact=False
            ).first.wait_for(state="visible", timeout=10_000)
        except (PlaywrightTimeoutError, PlaywrightError) as exc:
            log.warning("%s iframe analytics wait fallback: %s", label, exc)

    if settle_ms > 0:
        page.wait_for_timeout(settle_ms)


def _clear_tiling() -> list[str]:
    return [KEY_TILING_LAYOUT]


def _ide_columns_storage(seed: dict[str, Any]) -> dict[str, Any]:
    repos = seed.get("repos", {})
    chats = seed.get("chats", {})
    ledger_pid = repos.get("ledger_project_id", "")
    trailhead_pid = repos.get("trailhead_project_id", "")
    sids = chats.get("ide_session_ids", ["", "", ""])
    s1 = sids[0] if len(sids) > 0 else ""
    s2 = sids[1] if len(sids) > 1 else ""
    s3 = sids[2] if len(sids) > 2 else ""
    return {
        KEY_IDE_SELECTION: {"projectId": ledger_pid, "sessionId": s1},
        KEY_IDE_SPLIT: {
            "split": [
                {"sessionId": s2, "projectId": ledger_pid},
                {"sessionId": s3, "projectId": trailhead_pid},
            ],
            "mainAt": 0,
        },
    }


def _team_peers_storage(seed: dict[str, Any]) -> dict[str, Any]:
    repos = seed.get("repos", {})
    chats = seed.get("chats", {})
    return {
        KEY_IDE_SELECTION: {
            "projectId": repos.get("ledger_project_id", ""),
            "sessionId": None,
            "team": chats.get("team_peers_id", ""),
        },
        KEY_IDE_SPLIT: {"split": [], "mainAt": 0},
    }


def _record_artifact(
    ctx: CaptureContext,
    clip_id: str,
    scene_id: str,
    writer: DeterministicClipWriter,
    *,
    bezel: bool,
    speed_factor: float = 1.0,
    notes: str = "",
) -> ClipArtifact:
    art = ClipArtifact(
        clip_id=clip_id,
        scene_id=scene_id,
        path=str(writer.out_path),
        duration_s=round(writer.frames_written / float(writer.fps), 4),
        frames=writer.frames_written,
        fps=writer.fps,
        bezel_applied=bezel,
        speed_factor=speed_factor,
        notes=notes,
    )
    ctx.artifacts.append(art)
    log.info("  -> wrote %s (%.2fs, %d frames)", writer.out_path.name, art.duration_s, art.frames)
    return art


# ---------------------------------------------------------------------------
# Per-Scene Live UI Capture Routines (Storyboard §2)
# ---------------------------------------------------------------------------


def _wait_chats_hydrated(page: Any) -> None:
    """Wait until AssistantChat's Suspense fallback clears and seeded chat messages mount."""
    loading_loc = page.locator('[data-testid="home-conversation-column"] [role="status"]').first
    try:
        loading_loc.wait_for(state="detached", timeout=15_000)
    except Exception as exc:  # noqa: BLE001 - continue if loading status already detached
        log.debug("Chat loading status detach wait finished: %s", exc)
    try:
        page.get_by_text("Loading...", exact=True).first.wait_for(state="detached", timeout=10_000)
    except Exception as exc:  # noqa: BLE001 - continue if Loading... already detached
        log.debug("Chat Loading... detach wait finished: %s", exc)
    try:
        page.locator(
            '[data-testid="home-conversation-column"] textarea, '
            '[data-testid="home-conversation-column"] [contenteditable="true"], '
            'textarea, [contenteditable="true"]'
        ).first.wait_for(state="visible", timeout=15_000)
    except Exception as exc:  # noqa: BLE001 - log and continue safely
        log.warning("Chat composer input did not become visible: %s", exc)
    try:
        page.get_by_text("Found the root cause", exact=False).first.wait_for(
            state="visible", timeout=15_000
        )
    except Exception as exc:  # noqa: BLE001 - log and continue safely
        log.warning("Seeded lead chat message did not become visible: %s", exc)
    page.wait_for_timeout(400)


def capture_scene_01(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_01: Cold-open Nova composer typing (3.500s) + calm workspace reveal (3.033s)."""
    cold_s = 3.500
    reveal_s = 3.033
    splash_sel = _boot_splash_selector(ctx.route_report)

    # Clip 1A: scene_01_cold_open.mp4 (3.500s) — stay on Nova lead chat (ZERO vendor name!)
    out_cold = ctx.out_dir / "scene_01_cold_open.mp4"
    page_cold = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=chats",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["home-view", "home-conversation-column", "sidebar", "sidebar-rail"],
        wait_texts=["Found the root cause"],
        splash_selector=splash_sel,
    )
    try:
        _wait_chats_hydrated(page_cold)
        cam_full = CameraState(1.0, 0.5, 0.5)
        composer_sel = (
            '[data-testid="home-conversation-column"] textarea, '
            '[data-testid="voice-input"], '
            'textarea, [contenteditable="true"]'
        )
        comp_xy = _element_center(page_cold, composer_sel, (1080.0, 960.0))
        cam_comp = CameraState(
            1.45,
            max(0.54, min(0.62, comp_xy[0] / CANVAS_W)),
            max(0.72, min(0.88, comp_xy[1] / CANVAS_H)),
        )
        with DeterministicClipWriter(out_cold, fps=ctx.fps) as writer:
            writer.hold(page_cold, 0.45, cam_full, bezel=True)
            writer.glide_camera(page_cold, cam_full, cam_comp, 0.40, bezel=True)
            loc = page_cold.locator(composer_sel).first
            if loc.count() > 0:
                loc.click(timeout=3000)
            writer.type_text(
                page_cold,
                "Why are three invoices off by one cent?",
                1.60,
                cam_comp,
                bezel=False,
                hide_pointer=True,
            )
            writer.glide_camera(page_cold, cam_comp, cam_full, 0.45, bezel=True)
            writer.pad_to_duration(page_cold, cold_s, cam_full, bezel=True)
        _record_artifact(ctx, "scene_01_cold_open", "scene_01", writer, bezel=True)
    finally:
        page_cold.close()

    # Clip 1B: scene_01_real_reveal.mp4 (3.033s) — calm lived-in workspace reveal
    out_rev = ctx.out_dir / "scene_01_real_reveal.mp4"
    page_rev = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=chats",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["home-view", "home-conversation-column", "sidebar", "sidebar-rail"],
        wait_texts=["Found the root cause"],
        splash_selector=splash_sel,
    )
    try:
        _wait_chats_hydrated(page_rev)
        cam_full = CameraState(1.0, 0.5, 0.5)
        with DeterministicClipWriter(out_rev, fps=ctx.fps) as writer:
            writer.hold(page_rev, reveal_s, cam_full, bezel=True)
            writer.pad_to_duration(page_rev, reveal_s, cam_full, bezel=True)
        _record_artifact(ctx, "scene_01_real_reveal", "scene_01", writer, bezel=True)
    finally:
        page_rev.close()


def capture_scene_02(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_02: Workspace rail sweep (4.800s) + unclipped API Keys & Providers (5.900s)."""
    part1_s = 4.800
    part2_s = 5.900
    splash_sel = _boot_splash_selector(ctx.route_report)

    # Clip 2A: scene_02_workspace_part1.mp4 (4.800s)
    out1 = ctx.out_dir / "scene_02_workspace_part1.mp4"
    page_home = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=chats",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["home-view", "sidebar", "sidebar-rail", "home-conversation-column"],
        wait_texts=["Found the root cause"],
        splash_selector=splash_sel,
    )
    try:
        _wait_chats_hydrated(page_home)
        cam_full = CameraState(1.0, 0.5, 0.5)
        cam_gentle = CameraState(1.12, 0.44, 0.50)
        with DeterministicClipWriter(out1, fps=ctx.fps) as w1:
            w1.hold(page_home, 1.30, cam_full, bezel=True)
            # Gentle glide along left workspace rail icons without clipping any sidebar text.
            w1.move_pointer(page_home, (26.0, 120.0), 0.55, cam_full, bezel=True)
            w1.move_pointer(page_home, (26.0, 290.0), 0.85, cam_full, bezel=True)
            w1.hide_pointer()
            w1.glide_camera(page_home, cam_full, cam_gentle, 0.50, bezel=True)
            w1.pad_to_duration(page_home, part1_s, cam_gentle, bezel=True)
        _record_artifact(ctx, "scene_02_workspace_part1", "scene_02", w1, bezel=True)
    finally:
        page_home.close()

    # Clip 2B: scene_02_apikeys.mp4 (5.900s) — unclipped Providers + local Ollama/OpenAI models
    out2 = ctx.out_dir / "scene_02_apikeys.mp4"
    page_keys = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=apikeys",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["api-keys-provider-scroll", "api-keys-category-tabs"],
        show_local_models=True,
        collapse_sidebar=True,
        splash_selector=splash_sel,
        settle_ms=1100,
    )
    try:
        cam_full = CameraState(1.0, 0.5, 0.5)
        # Centered on API Keys & Providers + On this computer + local models (ZERO Control Key
        # footer and ZERO clipped icon sliver on left!).
        cam_keys = CameraState(1.20, 0.56, 0.36)
        with DeterministicClipWriter(out2, fps=ctx.fps) as w2:
            w2.hold(page_keys, 1.30, cam_full, bezel=True)
            w2.glide_camera(page_keys, cam_full, cam_keys, 0.50, bezel=True)
            w2.hold(page_keys, 1.50, cam_keys, bezel=False)
            # Scroll gently to reveal local models without exposing Control Key.
            for frac in (0.06, 0.12, 0.18, 0.24, 0.30):
                page_keys.evaluate(
                    """(f) => {
                      const el = document.querySelector('[data-testid="api-keys-provider-scroll"]');
                      if (el && el.scrollHeight > el.clientHeight) {
                        el.scrollTop = Math.round((el.scrollHeight - el.clientHeight) * f);
                      }
                    }""",
                    frac,
                )
                w2.hold(page_keys, 0.14, cam_keys, bezel=False)
            w2.pad_to_duration(page_keys, part2_s, cam_keys, bezel=False)
        _record_artifact(ctx, "scene_02_apikeys", "scene_02", w2, bezel=True)
    finally:
        page_keys.close()


def capture_scene_03(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_03: Workspace rail opener + 4 crisp Retina live UI pillar clips (exact durations)."""
    splash_sel = _boot_splash_selector(ctx.route_report)

    specs: list[
        tuple[str, str, dict[str, Any] | None, list[str], float, CameraState, bool, bool, bool]
    ] = [
        (
            "scene_03_pan",
            "?view=chats",
            None,
            ["home-view", "home-conversation-column", "sidebar", "sidebar-rail"],
            3.300,
            CameraState(1.0, 0.5, 0.5),
            True,
            False,
            False,
        ),
        (
            "scene_03_p1_ide",
            "?view=agentic-ide",
            _ide_columns_storage(ctx.seed_manifest),
            ["igentic-ide", "thread-columns"],
            5.300,
            CameraState(1.0, 0.5, 0.5),
            False,
            True,
            True,
        ),
        (
            "scene_03_p3_memory",
            "?view=memory",
            None,
            ["memory-vault-view"],
            4.500,
            CameraState(1.0, 0.5, 0.5),
            False,
            False,
            True,
        ),
        (
            "scene_03_p4_si",
            "?view=self-improvement",
            None,
            ["self-improvement-view", "si-scores"],
            4.400,
            CameraState(1.0, 0.5, 0.5),
            False,
            False,
            True,
        ),
        (
            "scene_03_p5_nodes",
            "?view=visualization",
            None,
            ["nodes-library", "nodes-type-row"],
            4.783,
            CameraState(1.0, 0.5, 0.5),
            False,
            False,
            True,
        ),
    ]

    for (
        clip_id,
        route,
        storage,
        testids,
        clip_dur,
        cam_end,
        use_bezel,
        guard_ide,
        collapse_sb,
    ) in specs:
        out = ctx.out_dir / f"{clip_id}.mp4"
        page = _open_page(
            ctx2x,
            ctx.base_url,
            route,
            local_storage=storage,
            remove_storage_keys=_clear_tiling(),
            wait_testids=testids,
            wait_texts=["Found the root cause"] if clip_id == "scene_03_pan" else None,
            guard_seeded_sessions=guard_ide,
            collapse_sidebar=collapse_sb,
            splash_selector=splash_sel,
            settle_ms=1100,
        )
        try:
            if clip_id == "scene_03_pan":
                from playwright.sync_api import Error as PlaywrightError
                from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

                conv_col = page.locator('[data-testid="home-conversation-column"]').first
                try:
                    conv_col.get_by_text("Loading", exact=False).first.wait_for(
                        state="hidden", timeout=10_000
                    )
                    conv_col.get_by_text("Found the root cause", exact=False).first.wait_for(
                        state="visible", timeout=10_000
                    )
                except (PlaywrightTimeoutError, PlaywrightError) as exc:
                    log.warning("scene_03_pan chat-history wait fallback: %s", exc)
                page.wait_for_timeout(250)
            elif clip_id == "scene_03_p3_memory":
                first_row = page.locator('[data-testid="vault-row"]').first
                if first_row.count() > 0:
                    first_row.click(timeout=3000)
                    page.wait_for_timeout(300)
            elif clip_id == "scene_03_p1_ide":
                wf = page.locator('[data-testid="thread-worked-for"]').first
                if wf.count() > 0:
                    wf.click(timeout=3000)
                    page.wait_for_timeout(300)

            cam_start = CameraState(1.0, 0.5, 0.5)
            with DeterministicClipWriter(out, fps=ctx.fps) as writer:
                if clip_id == "scene_03_pan":
                    writer.hold(page, 0.90, cam_start, bezel=True)
                    writer.move_pointer(page, (26.0, 110.0), 0.45, cam_start, bezel=True)
                    writer.move_pointer(page, (26.0, 310.0), 0.95, cam_start, bezel=True)
                    writer.hide_pointer()
                    writer.pad_to_duration(page, clip_dur, cam_start, bezel=True)
                elif cam_end.zoom > 1.01:
                    writer.hold(page, 0.90, cam_start, bezel=True)
                    writer.glide_camera(page, cam_start, cam_end, 0.55, bezel=use_bezel)
                    writer.pad_to_duration(page, clip_dur, cam_end, bezel=use_bezel)
                else:
                    writer.hold(page, clip_dur, cam_end, bezel=use_bezel)
                    writer.pad_to_duration(page, clip_dur, cam_end, bezel=use_bezel)
            _record_artifact(ctx, clip_id, "scene_03", writer, bezel=use_bezel)
        finally:
            page.close()


def capture_scene_06(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_06: Nova lead composer -> 1.55x typing -> real loopback reply -> 1.00x -> IDE."""
    total_s = ctx.durations_s["scene_06"]
    out = ctx.out_dir / "scene_06_handoff.mp4"
    splash_sel = _boot_splash_selector(ctx.route_report)
    page = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=chats",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["home-view", "home-conversation-column", "sidebar"],
        wait_texts=["Found the root cause"],
        guard_seeded_sessions=True,
        splash_selector=splash_sel,
        settle_ms=1100,
    )
    try:
        _wait_chats_hydrated(page)
        # Stay on Nova lead chat (uses local-openai demo server — ZERO vendor names, REAL reply!)
        cam_full = CameraState(1.0, 0.5, 0.5)
        composer_sel = (
            '[data-testid="home-conversation-column"] textarea, '
            '[data-testid="voice-input"], '
            'textarea, [contenteditable="true"]'
        )
        comp_xy = _element_center(page, composer_sel, (1080.0, 960.0))
        cam_composer = CameraState(
            1.55,
            max(0.54, min(0.62, comp_xy[0] / CANVAS_W)),
            max(0.74, min(0.88, comp_xy[1] / CANVAS_H)),
        )

        prompt_text = (
            "Fix the half-up VAT rounding bug in ledger/invoice.py, "
            "add pytest regression tests, and hand off to a worktree thread."
        )

        with DeterministicClipWriter(out, fps=ctx.fps) as writer:
            # 1. Diegetic 1.00x rounded bezel anchor (ChapterTag overlaps 0.0-1.8s).
            writer.hold(page, 1.8, cam_full, bezel=True)
            # 2. Smooth 450ms Retina zoom onto Nova composer.
            writer.glide_camera(page, cam_full, cam_composer, 0.45, bezel=True)
            # 3. Synthetic pointer clicks composer -> hides cleanly while prompt types out!
            writer.move_pointer(page, comp_xy, 0.50, cam_composer, bezel=False)

            def _focus_composer() -> None:
                loc = page.locator(composer_sel).first
                if loc.count() > 0:
                    loc.click(timeout=3000)

            writer.click_ripple(page, comp_xy, cam_composer, bezel=False, on_click=_focus_composer)
            writer.type_text(page, prompt_text, 4.0, cam_composer, bezel=False, hide_pointer=True)
            # Submit prompt to deterministic $0.00 loopback Nova responder.
            page.keyboard.press("Enter")
            writer.capture_live(page, 1.8, cam_composer, bezel=False, sample_fps=15)
            # 4. Pull cleanly back to FULL 1.00x context (ZERO sidebar slicing!) showing response.
            writer.glide_camera(page, cam_composer, cam_full, 0.45, bezel=True)
            writer.capture_live(page, 2.0, cam_full, bezel=True, sample_fps=12)
            # 5. Click CLI Runner A · wt/vat-fix thread in sidebar for genuine single-take handoff!
            thread_sel = (
                '[data-testid="sidebar"] :text("CLI Runner A"), '
                '[data-testid="sidebar"] button:has-text("Agentic"), '
                '[data-testid="sidebar-rail"] button'
            )
            ide_xy = _element_center(page, thread_sel, (140.0, 290.0))
            writer.move_pointer(page, ide_xy, 0.65, cam_full, bezel=True)

            def _goto_ide() -> None:
                storage = _ide_columns_storage(ctx.seed_manifest)
                page.evaluate(
                    "([k1, v1, k2, v2]) => {"
                    "try {"
                    "localStorage.setItem(k1, JSON.stringify(v1));"
                    "localStorage.setItem(k2, JSON.stringify(v2));"
                    "} catch (e) {}"
                    "}",
                    [
                        KEY_IDE_SELECTION,
                        storage[KEY_IDE_SELECTION],
                        KEY_IDE_SPLIT,
                        storage[KEY_IDE_SPLIT],
                    ],
                )
                page.goto(f"{ctx.base_url}/?view=agentic-ide", wait_until="domcontentloaded")
                try:
                    page.locator(splash_sel).wait_for(state="detached", timeout=15_000)
                    page.locator('[data-testid="igentic-ide"]').first.wait_for(
                        state="visible", timeout=10_000
                    )
                except Exception as exc:  # noqa: BLE001
                    log.debug("IDE transition wait fallback: %s", exc)

            writer.click_ripple(page, ide_xy, cam_full, bezel=True, on_click=_goto_ide)
            writer.park_pointer(page, cam_full, dx=220.0, dy=120.0, duration_s=0.30, bezel=True)
            writer.pad_to_duration(page, total_s, cam_full, bezel=True)
        _record_artifact(ctx, "scene_06_handoff", "scene_06", writer, bezel=True)
    finally:
        page.close()


def capture_scene_07(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_07: Multi-runner 3-column IDE + genuine live tool/diff 3x ramp + green 9 passed."""
    part1_s = 10.720
    part2_out_s = 5.730
    part2_raw_s = round(part2_out_s * 3.0, 3)  # 17.190s raw -> 5.730s at 3x speed
    part3_s = max(1.5, round(ctx.durations_s["scene_07"] - part1_s - part2_out_s, 3))

    page = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=agentic-ide",
        local_storage=_ide_columns_storage(ctx.seed_manifest),
        remove_storage_keys=_clear_tiling(),
        wait_testids=["igentic-ide", "thread-columns"],
        guard_seeded_sessions=True,
        collapse_sidebar=True,
        splash_selector=_boot_splash_selector(ctx.route_report),
        settle_ms=1400,
    )
    try:
        cam_full = CameraState(1.0, 0.5, 0.5)
        # With sidebar collapsed, 1.00x frames all 3 columns, top bar, and composers unclipped!
        cam_split = CameraState(1.0, 0.5, 0.5)
        cam_green = CameraState(1.0, 0.5, 0.5)

        # Part 1 (10.720s): Unclipped 1.00x 3-column layout
        out1 = ctx.out_dir / "scene_07_part1_intro.mp4"
        with DeterministicClipWriter(out1, fps=ctx.fps) as w1:
            w1.hold(page, part1_s, cam_full, bezel=True)
            w1.pad_to_duration(page, part1_s, cam_full, bezel=True)
        _record_artifact(ctx, "scene_07_part1_intro", "scene_07", w1, bezel=True)

        # Part 2 (17.190s raw -> 5.730s at 3x): Unmistakable live DOM motion!
        # Expand "Worked for" tool traces + inline file diffs, scroll smoothly through tool cards,
        # inspect the real Review Changes git diff modal across changed files, and return to green.
        out2 = ctx.out_dir / "scene_07_part2_ramp_raw.mp4"
        with DeterministicClipWriter(out2, fps=ctx.fps) as w2:
            # 1. Expand "Worked for" in Column 1 & Column 2 so full tool traces & diffs appear.
            worked_btns = page.locator('[data-testid="thread-worked-for"]')
            for col_idx in range(min(2, worked_btns.count())):
                try:
                    worked_btns.nth(col_idx).click(timeout=2000)
                    page.wait_for_timeout(180)
                    w2.hold(page, 0.45, cam_split, bezel=False)
                except Exception as exc:  # noqa: BLE001
                    log.debug("Worked-for expand col %d fallback: %s", col_idx, exc)

            # 2. Expand "Show all" edited-files card in Column 1 for inline green/red diff.
            show_all = page.locator('[data-testid="igentic-ide"] button:has-text("Show all")').first
            if show_all.count() > 0:
                try:
                    show_all.click(timeout=2000)
                    page.wait_for_timeout(200)
                    w2.hold(page, 0.55, cam_split, bezel=False)
                except Exception as exc:  # noqa: BLE001
                    log.debug("Show-all expand fallback: %s", exc)

            # 3. Smoothly scroll expanded Columns 1 & 2 from top to bottom (36 distinct frames!).
            scroll_steps = 36
            scroll_step_dur = 8.40 / float(scroll_steps)
            for idx in range(scroll_steps):
                frac = idx / float(max(1, scroll_steps - 1))
                page.evaluate(
                    """(f) => {
                      const nodes = document.querySelectorAll('[data-testid="igentic-ide"] *');
                      const scrollers = Array.from(nodes).filter(
                        el => el.scrollHeight > el.clientHeight + 40 && el.clientHeight > 180
                      );
                      for (const el of scrollers.slice(0, 3)) {
                        el.scrollTop = Math.round((el.scrollHeight - el.clientHeight) * f);
                      }
                    }""",
                    frac,
                )
                w2.hold(page, scroll_step_dur, cam_split, bezel=False)

            # 4. Open real git diff Review Changes modal on wt/vat-fix and scroll across
            #    both invoice.py and test_invoice.py diffs (5.48s raw -> ~1.83s at 3x).
            rev_btn = page.locator('[data-testid="thread-header-review-changes"]').first
            if rev_btn.count() > 0:
                from playwright.sync_api import Error as PlaywrightError
                from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

                try:
                    rev_btn.click(timeout=2500)
                    page.locator('[data-testid="pane-changes-diffs"]').first.wait_for(
                        state="visible", timeout=5_000
                    )
                    page.wait_for_timeout(350)

                    def _scroll_review_modal(frac_val: float) -> None:
                        page.evaluate(
                            """(f) => {
                              const pSel = '[data-testid="pane-changes-diffs"]';
                              const pane = document.querySelector(pSel);
                              if (pane && pane.scrollHeight > pane.clientHeight + 20) {
                                pane.scrollTop = Math.round(
                                  (pane.scrollHeight - pane.clientHeight) * f
                                );
                                return;
                              }
                              const q = '[role="dialog"] *, [data-testid="thread-changes"] *';
                              const dlgs = document.querySelectorAll(q);
                              const scrollers = Array.from(dlgs).filter(
                                el => el.scrollHeight > el.clientHeight + 30
                                  && el.clientHeight > 120
                              );
                              for (const el of scrollers.slice(0, 2)) {
                                el.scrollTop = Math.round((el.scrollHeight - el.clientHeight) * f);
                              }
                            }""",
                            frac_val,
                        )

                    for step_i in range(10):
                        _scroll_review_modal(step_i / 9.0)
                        w2.hold(page, 0.38, cam_full, bezel=False)

                    # Jump back to top/second changed file and pan smoothly through both diffs.
                    file_items = page.locator('[data-testid="pane-changes-list-item"]')
                    if file_items.count() >= 2:
                        file_items.nth(1).click(timeout=2000)
                        page.wait_for_timeout(200)
                    for step_j in range(4):
                        _scroll_review_modal(max(0.0, 0.85 - step_j * 0.28))
                        w2.hold(page, 0.42, cam_full, bezel=False)

                    page.keyboard.press("Escape")
                    page.wait_for_timeout(250)
                except (PlaywrightTimeoutError, PlaywrightError) as exc:
                    log.debug("Review changes panel fallback: %s", exc)

            # 5. Collapse back to crisp final summary + green "All 9 passed in 0.14s"
            for col_idx in range(min(2, worked_btns.count())):
                try:
                    worked_btns.nth(col_idx).click(timeout=2000)
                    page.wait_for_timeout(120)
                except Exception as exc:  # noqa: BLE001
                    log.debug("Worked-for collapse col %d fallback: %s", col_idx, exc)
            w2.pad_to_duration(page, part2_raw_s, cam_split, bezel=False)
        _record_artifact(
            ctx,
            "scene_07_part2_ramp_raw",
            "scene_07",
            w2,
            bezel=False,
            speed_factor=3.0,
            notes="Sped up 3x (setpts=PTS/3.0) with genuine live tool/diff review motion",
        )

        # Part 3 (2.033s): Return to 1x, unclipped 1.00x lock on green pytest 9 passed result.
        out3 = ctx.out_dir / "scene_07_part3_green.mp4"
        with DeterministicClipWriter(out3, fps=ctx.fps) as w3:
            w3.pad_to_duration(page, part3_s, cam_green, bezel=False)
        _record_artifact(ctx, "scene_07_part3_green", "scene_07", w3, bezel=False)
    finally:
        page.close()


def capture_scene_08(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_08: Multi-model Team Room (sidebar collapsed, AR/BU/RE, 4/90 min, edge -> Story)."""
    total_s = ctx.durations_s["scene_08"]
    out = ctx.out_dir / "scene_08_team_room.mp4"
    page = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=agentic-ide",
        local_storage=_team_peers_storage(ctx.seed_manifest),
        remove_storage_keys=_clear_tiling(),
        wait_testids=["igentic-ide", "team-canvas", "team-story", "team-thread-issues"],
        collapse_sidebar=True,
        splash_selector=_boot_splash_selector(ctx.route_report),
        settle_ms=1500,
    )
    try:
        cam_full = CameraState(1.0, 0.5, 0.5)
        # With sidebar collapsed, 1.00x keeps heading, graph, and Story pane 100% unclipped.
        cam_canvas = CameraState(1.0, 0.5, 0.5)
        cam_side = CameraState(1.0, 0.5, 0.5)

        with DeterministicClipWriter(out, fps=ctx.fps) as writer:
            # 1. Full Team Room layout (Architect/Builder/Reviewer ring graph + Story side panel).
            writer.hold(page, 9.45, cam_canvas, bezel=True)
            # 2. Click handoff edge (force=True over ReactFlow SVG) -> immediately park pointer!
            edge_xy = _element_center(page, '[data-testid^="team-edge-"]', (640.0, 500.0))
            writer.move_pointer(page, edge_xy, 0.55, cam_canvas, bezel=True)

            def _click_edge() -> None:
                edges = page.locator('[data-testid^="team-edge-"]')
                if edges.count() > 0:
                    edges.first.click(force=True, timeout=3000)

            writer.click_ripple(page, edge_xy, cam_canvas, bezel=True, on_click=_click_edge)
            writer.park_pointer(page, cam_canvas, dx=160.0, dy=100.0, duration_s=0.25, bezel=True)
            writer.hold(page, 4.65, cam_side, bezel=True)
            # 3. Click Story tab to display concise caught/resolved summary + staggered timestamps.
            story_sel = 'button:has-text("Story"), [role="tab"]:has-text("Story")'
            story_xy = _element_center(page, story_sel, (1480.0, 145.0))
            writer.move_pointer(page, story_xy, 0.50, cam_side, bezel=True)

            def _click_story() -> None:
                btn = page.locator(story_sel).first
                if btn.count() > 0:
                    btn.click(timeout=3000)

            writer.click_ripple(page, story_xy, cam_side, bezel=True, on_click=_click_story)
            writer.park_pointer(page, cam_side, dx=140.0, dy=95.0, duration_s=0.25, bezel=True)
            writer.hold(page, 3.45, cam_side, bezel=True)
            writer.pad_to_duration(page, total_s, cam_full, bezel=True)
        _record_artifact(ctx, "scene_08_team_room", "scene_08", writer, bezel=True)
    finally:
        page.close()


def capture_scene_10(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_10: Memory Vault — Work filter, FTS5, History, real 60s Undo, How it works."""
    total_s = ctx.durations_s["scene_10"]
    out = ctx.out_dir / "scene_10_memory.mp4"
    page = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=memory",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["memory-vault-view", "vault-scope-filter", "vault-search"],
        splash_selector=_boot_splash_selector(ctx.route_report),
        settle_ms=1100,
    )
    try:
        # Select first memory row BEFORE Frame 1 so right inspector is populated immediately!
        first_row = page.locator('[data-testid="vault-row"]').first
        if first_row.count() > 0:
            first_row.click(timeout=3000)
            page.wait_for_timeout(350)

        cam_full = CameraState(1.0, 0.5, 0.5)
        cam_search = CameraState(1.06, 0.50, 0.52)
        cam_hist = CameraState(1.06, 0.50, 0.52)
        cam_undo = CameraState(1.06, 0.50, 0.52)

        with DeterministicClipWriter(out, fps=ctx.fps) as writer:
            # 1. Diegetic 1.00x bezel reset with populated inspector (1.8s).
            writer.hold(page, 1.8, cam_full, bezel=True)
            # 2. Push gently (1.06x) -> click Work scope -> type "pytest" in FTS5 search.
            writer.glide_camera(page, cam_full, cam_search, 0.45, bezel=True)
            work_btn = page.locator('[data-testid="vault-space-work"]').first
            if work_btn.count() > 0:
                w_xy = _element_center(page, '[data-testid="vault-space-work"]', (720.0, 125.0))
                writer.move_pointer(page, w_xy, 0.40, cam_search, bezel=True)
                writer.click_ripple(
                    page,
                    w_xy,
                    cam_search,
                    bezel=True,
                    on_click=lambda: work_btn.click(timeout=3000),
                )
                page.wait_for_timeout(250)

            search_xy = _element_center(page, '[data-testid="vault-search"]', (1220.0, 125.0))
            writer.move_pointer(page, search_xy, 0.45, cam_search, bezel=True)
            writer.click_ripple(
                page,
                search_xy,
                cam_search,
                bezel=True,
                on_click=lambda: page.locator('[data-testid="vault-search"]').first.click(
                    timeout=3000
                ),
            )
            writer.type_text(
                page,
                "pytest",
                0.95,
                cam_search,
                bezel=True,
                commit_fn=lambda s: page.locator('[data-testid="vault-search"]').first.fill(s),
                hide_pointer=True,
            )
            page.wait_for_timeout(300)
            # Select first matching row so right inspector stays populated (never Pick a memory).
            res_row = page.locator('[data-testid="vault-row"]').first
            if res_row.count() > 0:
                res_row.click(timeout=3000)
                page.wait_for_timeout(250)
            writer.hold(page, 2.4, cam_search, bezel=True)
            page.locator('[data-testid="vault-search"]').first.fill("")
            all_space = page.locator('[data-testid="vault-space-all"]').first
            if all_space.count() > 0:
                all_space.click(timeout=2000)
            page.wait_for_timeout(300)

            # 3. Click 'Earlier & ended' AND select a superseded row to show real version history!
            hist_btn = page.get_by_role(
                "button", name=re.compile(r"Earlier\s*&\s*ended|History", re.I)
            ).first
            hist_box = hist_btn.bounding_box(timeout=2000) if hist_btn.count() > 0 else None
            hist_xy = (
                (hist_box["x"] + hist_box["width"] * 0.5, hist_box["y"] + hist_box["height"] * 0.5)
                if hist_box
                else (380.0, 310.0)
            )
            writer.move_pointer(page, hist_xy, 0.45, cam_hist, bezel=True)
            writer.click_ripple(
                page,
                hist_xy,
                cam_hist,
                bezel=True,
                on_click=lambda: hist_btn.click(timeout=3000) if hist_btn.count() > 0 else None,
            )
            page.wait_for_timeout(350)
            sup_row = page.locator('[data-testid="vault-row"]').first
            if sup_row.count() > 0:
                sup_row.click(timeout=3000)
                page.wait_for_timeout(300)
            writer.park_pointer(page, cam_hist, dx=160.0, dy=95.0, duration_s=0.25, bezel=True)
            writer.hold(page, 4.1, cam_hist, bezel=True)

            # 4. Return to All memories -> select temp note -> Forget -> Confirm -> 60s Undo!
            writer.glide_camera(page, cam_hist, cam_full, 0.40, bezel=True)
            all_btn = page.get_by_role(
                "button", name=re.compile(r"^(All|Current|Everything)", re.I)
            ).first
            if all_btn.count() > 0:
                all_btn.click(timeout=3000)
                page.wait_for_timeout(350)
            temp_row = page.locator('[data-testid="vault-row"]:has-text("Temporary note")').first
            if temp_row.count() == 0:
                temp_row = page.locator('[data-testid="vault-row"]').last
            if temp_row.count() > 0:
                temp_row.scroll_into_view_if_needed()
                temp_row.click(timeout=3000)
                page.wait_for_timeout(300)

            forget_btn = page.locator(
                '[data-testid="vault-inspector"] button:has-text("Forget")'
            ).first
            if forget_btn.count() > 0:
                f_box = forget_btn.bounding_box(timeout=2000)
                f_xy = (
                    (f_box["x"] + f_box["width"] * 0.5, f_box["y"] + f_box["height"] * 0.5)
                    if f_box
                    else (1460.0, 720.0)
                )
                writer.move_pointer(page, f_xy, 0.45, cam_full, bezel=True)
                writer.click_ripple(
                    page,
                    f_xy,
                    cam_full,
                    bezel=True,
                    on_click=lambda: forget_btn.click(timeout=3000),
                )
                page.wait_for_timeout(300)
                confirm_btn = page.locator(
                    '[data-testid="memory-confirm-dialog"] button:has-text("Forget")'
                ).last
                if confirm_btn.count() > 0:
                    c_box = confirm_btn.bounding_box(timeout=2000)
                    c_xy = (
                        (c_box["x"] + c_box["width"] * 0.5, c_box["y"] + c_box["height"] * 0.5)
                        if c_box
                        else (1120.0, 360.0)
                    )
                    writer.move_pointer(page, c_xy, 0.35, cam_full, bezel=True)
                    writer.click_ripple(
                        page,
                        c_xy,
                        cam_full,
                        bezel=True,
                        on_click=lambda: confirm_btn.click(timeout=3000),
                    )
                    page.wait_for_timeout(450)
                writer.hide_pointer()
                writer.glide_camera(page, cam_full, cam_undo, 0.40, bezel=True)
                writer.hold(page, 2.85, cam_undo, bezel=True)
                writer.glide_camera(page, cam_undo, cam_full, 0.40, bezel=True)

            # 5. Finish on "How it works" tab (role="tab", data-testid="vault-mode-how")!
            how_btn = page.locator('[data-testid="vault-mode-how"]').first
            if how_btn.count() > 0:
                h_box = how_btn.bounding_box(timeout=2000)
                h_xy = (
                    (h_box["x"] + h_box["width"] * 0.5, h_box["y"] + h_box["height"] * 0.5)
                    if h_box
                    else (680.0, 125.0)
                )
                writer.move_pointer(page, h_xy, 0.40, cam_full, bezel=True)
                writer.click_ripple(
                    page,
                    h_xy,
                    cam_full,
                    bezel=True,
                    on_click=lambda: how_btn.click(timeout=3000),
                )
                writer.park_pointer(page, cam_full, dx=160.0, dy=95.0, duration_s=0.25, bezel=True)
            writer.pad_to_duration(page, total_s, cam_full, bezel=True)

            # Restore forgotten entry immediately after capture so DB stays idempotent.
            undo_btn = page.locator('[data-testid="vault-undo"]').first
            if undo_btn.count() > 0:
                try:
                    undo_btn.click(timeout=2000)
                    page.wait_for_timeout(300)
                except Exception as exc:  # noqa: BLE001
                    log.debug("Post-capture undo skipped: %s", exc)
        _record_artifact(ctx, "scene_10_memory", "scene_10", writer, bezel=True)
    finally:
        page.close()


def capture_scene_13(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_13: Self-Improvement (10.800s) + Built For You (9.200s) — exact 0ms hard cut."""
    si_s = 10.800
    build_s = 9.200
    splash_sel = _boot_splash_selector(ctx.route_report)

    # Part A: ?view=self-improvement (10.800s) — positive multi-day +11.1 pts curve & proof sheet
    out_si = ctx.out_dir / "scene_13_si.mp4"
    page_si = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=self-improvement",
        remove_storage_keys=_clear_tiling(),
        wait_testids=[
            "self-improvement-view",
            "si-headline",
            "si-scores",
            "si-stop",
            "si-change-row",
        ],
        collapse_sidebar=True,
        splash_selector=splash_sel,
        settle_ms=1200,
    )
    try:
        cam_full = CameraState(1.0, 0.5, 0.5)
        # Safe 1.18x past 56px collapsed rail: heading, +11.1 pts headline, and multi-day chart.
        cam_curve = CameraState(1.18, 0.52, 0.45)
        with DeterministicClipWriter(out_si, fps=ctx.fps) as w_si:
            w_si.hold(page_si, 2.0, cam_full, bezel=True)
            w_si.glide_camera(page_si, cam_full, cam_curve, 0.45, bezel=True)
            w_si.hold(page_si, 1.8, cam_curve, bezel=False)
            # Pull back to 1.00x framing BEFORE opening the right-hand proof drawer so every
            # line of metrics copy + Take back / Lock controls opens unclipped from frame 0.
            w_si.glide_camera(page_si, cam_curve, cam_full, 0.45, bezel=True)
            # Click verified [data-testid="si-change-row"] to open si-change-proof + undo/lock.
            change_row = page_si.locator('[data-testid="si-change-row"]').first
            if change_row.count() > 0:
                change_row.scroll_into_view_if_needed()
                page_si.wait_for_timeout(200)
                box = change_row.bounding_box(timeout=2000)
                xy = (
                    (box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5)
                    if box
                    else (880.0, 560.0)
                )
                w_si.move_pointer(page_si, xy, 0.45, cam_full, bezel=True)
                w_si.click_ripple(
                    page_si,
                    xy,
                    cam_full,
                    bezel=True,
                    on_click=lambda: change_row.click(timeout=3000),
                )
                w_si.park_pointer(
                    page_si, cam_full, dx=160.0, dy=95.0, duration_s=0.25, bezel=True
                )
                page_si.wait_for_timeout(250)
            w_si.pad_to_duration(page_si, si_s, cam_full, bezel=True)
        _record_artifact(ctx, "scene_13_si", "scene_13", w_si, bezel=True)
    finally:
        page_si.close()

    # Part B: ?view=self-build (9.200s) — unclipped Built for you (Skill/Routine/Memory/Noticed)
    out_build = ctx.out_dir / "scene_13_build.mp4"
    page_b = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=self-build",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["self-build-view"],
        wait_texts=["Built for you", "Weekly invoice reconciliation summary"],
        collapse_sidebar=True,
        splash_selector=splash_sel,
        settle_ms=1100,
    )
    try:
        cam_full = CameraState(1.0, 0.5, 0.5)
        # Safe 1.15x past 56px collapsed rail: centered Built for you, cards, Noticed & Undo.
        cam_focus = CameraState(1.15, 0.52, 0.46)
        with DeterministicClipWriter(out_build, fps=ctx.fps) as w_b:
            w_b.hold(page_b, 2.2, cam_full, bezel=True)
            w_b.glide_camera(page_b, cam_full, cam_focus, 0.45, bezel=True)
            w_b.hold(page_b, 2.4, cam_focus, bezel=False)
            undo_xy = _element_center(page_b, 'button:has-text("Undo")', (1340.0, 420.0))
            w_b.move_pointer(page_b, undo_xy, 0.55, cam_focus, bezel=False)
            w_b.hold(page_b, 0.90, cam_focus, bezel=False)
            w_b.park_pointer(page_b, cam_focus, dx=140.0, dy=90.0, duration_s=0.25, bezel=False)
            w_b.glide_camera(page_b, cam_focus, cam_full, 0.45, bezel=True)
            w_b.pad_to_duration(page_b, build_s, cam_full, bezel=True)
        _record_artifact(ctx, "scene_13_build", "scene_13", w_b, bezel=True)
    finally:
        page_b.close()


def _return_to_nodes_library(page: Any, base_url: str, splash_sel: str) -> None:
    """Navigate back to ?view=visualization and wait for verified nodes-library mount."""
    page.goto(f"{base_url}/?view=visualization", wait_until="domcontentloaded")
    try:
        page.locator(splash_sel).wait_for(state="detached", timeout=15_000)
        page.locator('[data-testid="nodes-library"]').first.wait_for(
            state="visible", timeout=12_000
        )
    except Exception as exc:  # noqa: BLE001
        log.debug("Nodes library return wait fallback: %s", exc)
    page.wait_for_timeout(600)


def capture_scene_14(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_14: Symmetrical 4x2 8-card Nodes library + 6 type chips + diegetic Code view."""
    total_s = ctx.durations_s["scene_14"]
    out = ctx.out_dir / "scene_14_nodes_library.mp4"
    page = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=visualization",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["nodes-library", "nodes-type-row"],
        splash_selector=_boot_splash_selector(ctx.route_report),
        settle_ms=1200,
    )
    try:
        cam_full = CameraState(1.0, 0.5, 0.5)
        # Safe 1.16x cropping sidebar cleanly off-left while keeping Nodes heading, all 6 type
        # chips (Docs..Clips), + New, and top row cards 100% unclipped with >=40px margin!
        cam_grid = CameraState(1.16, 0.57, 0.44)
        node_kinds = ("docs", "slides", "sheets", "data", "whiteboard", "motion")

        with DeterministicClipWriter(out, fps=ctx.fps) as writer:
            # 1. Diegetic 1.00x bezel reset showing symmetrical 4x2 8-card library (2.8s).
            writer.hold(page, 2.8, cam_full, bezel=True)
            writer.glide_camera(page, cam_full, cam_grid, 0.45, bezel=True)
            # 2. Smooth pointer sweep across all 6 live node type chips.
            for idx, kind in enumerate(node_kinds):
                sel = f'[data-testid="nodes-type-{kind}"]'
                fallback_xy = (480.0 + idx * 175.0, 220.0)
                xy = _element_center(page, sel, fallback_xy)
                writer.move_pointer(page, xy, 0.45, cam_grid, bezel=False)
                writer.hold(page, 0.45, cam_grid, bezel=False)
            writer.hide_pointer()
            writer.glide_camera(page, cam_grid, cam_full, 0.45, bezel=True)
            writer.hold(page, 1.6, cam_full, bezel=True)

            # 3. Open Release 6.0 engineering notes -> reveal real offline Code view via TitlePill!
            doc_card = page.get_by_text("Release 6.0 engineering notes", exact=False).first
            if doc_card.count() > 0:
                d_box = doc_card.bounding_box(timeout=2000)
                if d_box:
                    d_xy = (d_box["x"] + d_box["width"] * 0.5, d_box["y"] + d_box["height"] * 0.4)
                    writer.move_pointer(page, d_xy, 0.50, cam_full, bezel=True)
                    writer.click_ripple(
                        page,
                        d_xy,
                        cam_full,
                        bezel=True,
                        on_click=lambda: _open_node_card(page, "Release 6.0 engineering notes"),
                    )
                    writer.park_pointer(
                        page, cam_full, dx=160.0, dy=95.0, duration_s=0.25, bezel=True
                    )
                    more_btn = page.locator('[data-testid="visualization-more"]').first
                    if more_btn.count() > 0:
                        m_xy = _element_center(
                            page, '[data-testid="visualization-more"]', (960.0, 56.0)
                        )
                        writer.move_pointer(page, m_xy, 0.40, cam_full, bezel=True)
                        writer.click_ripple(
                            page,
                            m_xy,
                            cam_full,
                            bezel=True,
                            on_click=lambda: more_btn.click(timeout=2500),
                        )
                        page.wait_for_timeout(250)
                        code_item = page.locator('button:has-text("Code")').first
                        if code_item.count() > 0:
                            c_box = code_item.bounding_box(timeout=2000)
                            if c_box:
                                c_xy = (
                                    c_box["x"] + c_box["width"] * 0.5,
                                    c_box["y"] + c_box["height"] * 0.5,
                                )
                                writer.move_pointer(page, c_xy, 0.35, cam_full, bezel=True)
                                writer.click_ripple(
                                    page,
                                    c_xy,
                                    cam_full,
                                    bezel=True,
                                    on_click=lambda: code_item.click(timeout=2500),
                                )
                                writer.park_pointer(
                                    page, cam_full, dx=180.0, dy=110.0, duration_s=0.25, bezel=True
                                )
            writer.pad_to_duration(page, total_s, cam_full, bezel=True)
        _record_artifact(ctx, "scene_14_nodes_library", "scene_14", writer, bezel=True)
    finally:
        page.close()


def capture_scene_15(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_15: Docs (unclipped) -> Slides (Slide 2 + Presenter) -> Sheets (4->10 at 1.65x)."""
    total_s = ctx.durations_s["scene_15"]
    docs_s = 5.200
    slides_s = 5.500
    out = ctx.out_dir / "scene_15_nodes_edit.mp4"
    splash_sel = _boot_splash_selector(ctx.route_report)

    page = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=visualization",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["nodes-library", "nodes-type-row"],
        collapse_sidebar=True,
        splash_selector=splash_sel,
        settle_ms=1100,
    )
    try:
        cam_full = CameraState(1.0, 0.5, 0.5)
        # Safe 1.20x past 56px collapsed rail keeping heading & body text unclipped!
        cam_docs = CameraState(1.20, 0.52, 0.42)

        with DeterministicClipWriter(out, fps=ctx.fps) as writer:
            # 1. Docs native TipTap editor (5.2s)
            if _open_node_card(page, "Release 6.0 engineering notes"):
                from playwright.sync_api import Error as PlaywrightError
                from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

                _wait_node_chrome_settled(page, label="scene_15_docs")
                edit_btn = page.locator('[data-testid="visualization-edit"]').first
                if page.locator('[data-testid="docs-bold"]').count() == 0 and edit_btn.count() > 0:
                    edit_btn.click(timeout=3000)
                    _wait_node_chrome_settled(page, label="scene_15_docs_edit")
                try:
                    page.locator(".ProseMirror").filter(has_text="ROUND_HALF_UP").first.wait_for(
                        state="visible", timeout=10_000
                    )
                except (PlaywrightTimeoutError, PlaywrightError) as exc:
                    log.warning("scene_15_docs ProseMirror wait fallback: %s", exc)
                page.wait_for_timeout(250)
                doc_target = page.locator(".ProseMirror p:not([data-doc-summary])").first
                if doc_target.count() == 0:
                    doc_target = page.locator(
                        ".ProseMirror p[data-doc-summary], .ProseMirror"
                    ).first
                doc_box = doc_target.bounding_box(timeout=3000) if doc_target.count() > 0 else None
                doc_xy = (
                    (
                        doc_box["x"] + max(8.0, doc_box["width"] - 8.0),
                        doc_box["y"] + max(8.0, doc_box["height"] - 8.0),
                    )
                    if doc_box
                    else (1180.0, 358.0)
                )
                writer.hold(page, 0.85, cam_full, bezel=True)
                writer.glide_camera(page, cam_full, cam_docs, 0.45, bezel=True)
                writer.move_pointer(page, doc_xy, 0.45, cam_docs, bezel=False)

                def _focus_doc_end() -> None:
                    page.mouse.click(doc_xy[0], doc_xy[1])
                    page.wait_for_timeout(80)
                    page.evaluate(
                        """() => {
                          const p = document.querySelector('.ProseMirror p:not([data-doc-summary])')
                            || document.querySelector('.ProseMirror p[data-doc-summary]')
                            || document.querySelector('.ProseMirror');
                          if (!p) return;
                          const range = document.createRange();
                          range.selectNodeContents(p);
                          range.collapse(false);
                          const sel = window.getSelection();
                          if (sel) {
                            sel.removeAllRanges();
                            sel.addRange(range);
                          }
                        }"""
                    )
                    page.wait_for_timeout(50)

                writer.click_ripple(
                    page,
                    doc_xy,
                    cam_docs,
                    bezel=False,
                    on_click=_focus_doc_end,
                )
                writer.type_text(
                    page, " — verified offline", 1.40, cam_docs, bezel=False, hide_pointer=True
                )
                writer.pad_to_duration(page, docs_s, cam_docs, bezel=False)
                # Undo the demo text edit immediately so Docs stays clean across re-runs.
                try:
                    page.keyboard.press("Control+Z")
                    page.wait_for_timeout(200)
                except Exception as exc:  # noqa: BLE001
                    log.debug("Docs undo skipped: %s", exc)

            # 2. Slides 16:9 deck -> click Slide 2 (KPI stats) -> Slide 3 (bar chart) (5.5s)
            _return_to_nodes_library(page, ctx.base_url, splash_sel)
            if _open_node_card(page, "Q4 architecture & roadmap"):
                try:
                    page.locator('[data-testid="slides-editor"]').first.wait_for(
                        state="visible", timeout=10_000
                    )
                except Exception as exc:  # noqa: BLE001
                    log.debug("Slides editor wait fallback: %s", exc)
                page.wait_for_timeout(400)
                writer.hide_pointer()
                writer.hold(page, 1.25, cam_full, bezel=True)

                # Click Slide 2 thumbnail in left strip (Three numbers behind Dodaios 6.0)
                s2_loc = page.locator('[data-testid="slides-thumb-1"]').first
                s2_xy = _element_center(page, '[data-testid="slides-thumb-1"]', (165.0, 278.0))
                writer.move_pointer(page, s2_xy, 0.45, cam_full, bezel=True)

                def _click_s2() -> None:
                    if s2_loc.count() > 0:
                        s2_loc.click(timeout=3000)
                    else:
                        page.mouse.click(s2_xy[0], s2_xy[1])

                writer.click_ripple(
                    page,
                    s2_xy,
                    cam_full,
                    bezel=True,
                    on_click=_click_s2,
                )
                writer.park_pointer(page, cam_full, dx=160.0, dy=60.0, duration_s=0.25, bezel=True)
                page.wait_for_timeout(250)
                writer.hold(page, 1.35, cam_full, bezel=True)

                # Click Slide 3 thumbnail (Verified runs climbed every week bar chart)
                s3_loc = page.locator('[data-testid="slides-thumb-2"]').first
                s3_xy = _element_center(page, '[data-testid="slides-thumb-2"]', (165.0, 412.0))
                writer.move_pointer(page, s3_xy, 0.45, cam_full, bezel=True)

                def _click_s3() -> None:
                    if s3_loc.count() > 0:
                        s3_loc.click(timeout=3000)
                    else:
                        page.mouse.click(s3_xy[0], s3_xy[1])

                writer.click_ripple(
                    page,
                    s3_xy,
                    cam_full,
                    bezel=True,
                    on_click=_click_s3,
                )
                writer.park_pointer(page, cam_full, dx=160.0, dy=60.0, duration_s=0.25, bezel=True)
                page.wait_for_timeout(250)
                writer.pad_to_duration(page, docs_s + slides_s, cam_full, bezel=True)

            # 3. Sheets LAUNCH_BUDGET live edit: unclipped Item/Qty/Price/Amount + toolbar + chart!
            _return_to_nodes_library(page, ctx.base_url, splash_sel)
            if _open_node_card(page, "Launch budget"):
                from playwright.sync_api import Error as PlaywrightError
                from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

                _wait_node_chrome_settled(page, label="scene_15_sheets")
                edit_btn = page.locator('[data-testid="visualization-edit"]').first
                if page.locator('[data-testid="sheet-grid"]').count() == 0 and edit_btn.count() > 0:
                    edit_btn.click(timeout=3000)
                    _wait_node_chrome_settled(page, label="scene_15_sheets_edit")
                try:
                    page.locator('[data-testid="sheet-grid"]').first.wait_for(
                        state="visible", timeout=10_000
                    )
                    page.locator("td[data-cell]").filter(has_text="Landing page").first.wait_for(
                        state="visible", timeout=10_000
                    )
                    page.locator('td[data-cell][data-row="4"][data-col="1"]').first.wait_for(
                        state="visible", timeout=10_000
                    )
                except (PlaywrightTimeoutError, PlaywrightError) as exc:
                    log.warning("scene_15_sheets grid wait fallback: %s", exc)
                page.wait_for_timeout(300)
                writer.hide_pointer()
                # Full 1.00x with collapsed sidebar keeps bottom toolbar, grid, and bar chart clean!
                cam_sheets = CameraState(1.0, 0.5, 0.5)

                writer.hold(page, 1.80, cam_sheets, bezel=True)

                cell_sel = 'td[data-cell][data-row="4"][data-col="1"]'
                cell_xy = _element_center(page, cell_sel, (1640.0, 320.0))
                writer.move_pointer(page, cell_xy, 0.55, cam_sheets, bezel=True)

                def _edit_launch_ads() -> None:
                    cell = page.locator(cell_sel).first
                    if cell.count() > 0:
                        cell.dblclick(timeout=3000)
                    else:
                        page.mouse.dblclick(cell_xy[0], cell_xy[1])
                    page.wait_for_timeout(200)

                writer.click_ripple(
                    page, cell_xy, cam_sheets, bezel=True, on_click=_edit_launch_ads
                )
                # Replace 4 -> 10 (pointer hidden!) and press Enter so formulas & bar chart rise!
                page.keyboard.press("Control+A")
                writer.type_text(page, "10", 0.65, cam_sheets, bezel=True, hide_pointer=True)
                page.keyboard.press("Enter")
                page.wait_for_timeout(300)
                writer.capture_live(page, 1.60, cam_sheets, bezel=True, sample_fps=25)
                writer.hold(page, 2.65, cam_sheets, bezel=True)
                writer.pad_to_duration(page, total_s, cam_full, bezel=True)

                # Restore original qty=4 after capture for idempotent re-runs.
                try:
                    cell = page.locator(cell_sel).first
                    if cell.count() > 0:
                        cell.dblclick(timeout=2000)
                        page.keyboard.press("Control+A")
                        page.keyboard.type("4")
                        page.keyboard.press("Enter")
                        page.wait_for_timeout(400)
                except Exception as exc:  # noqa: BLE001
                    log.debug("Sheets restore skipped: %s", exc)
        _record_artifact(ctx, "scene_15_nodes_edit", "scene_15", writer, bezel=True)
    finally:
        page.close()


def capture_scene_16(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_16: Analytics (hover) -> Whiteboard (virtual-clock LiveBuild) -> Clips (1.00x)."""
    total_s = ctx.durations_s["scene_16"]
    data_s = 5.200
    wb_s = 8.200
    out = ctx.out_dir / "scene_16_nodes_visual.mp4"
    splash_sel = _boot_splash_selector(ctx.route_report)

    page = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=visualization",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["nodes-library", "nodes-type-row"],
        collapse_sidebar=True,
        splash_selector=splash_sel,
        settle_ms=1100,
    )
    try:
        cam_full = CameraState(1.0, 0.5, 0.5)
        cam_data = CameraState(1.0, 0.5, 0.5)
        cam_wb = CameraState(1.0, 0.5, 0.5)

        with DeterministicClipWriter(out, fps=ctx.fps) as writer:
            # 1. Analytics KPI dashboard (clean prose, unclipped Pause/x + hover sweep)
            if _open_node_card(page, "Q4 Revenue & Operations"):
                _wait_analytics_ready(page, label="scene_16_analytics", settle_ms=300)
                writer.hold(page, 1.25, cam_data, bezel=True)
                writer.move_pointer(page, (560.0, 560.0), 0.70, cam_data, bezel=True)
                writer.move_pointer(page, (980.0, 535.0), 1.40, cam_data, bezel=True)
                writer.move_pointer(page, (1320.0, 565.0), 1.25, cam_data, bezel=True)
                writer.hide_pointer()
                writer.pad_to_duration(page, data_s, cam_data, bezel=True)

            # 2. Excalidraw Whiteboard — REAL built-in LiveBuild + BoardPresence animated draw!
            #    Use a dedicated BrowserContext for Playwright's virtual clock (Clock is
            #    context-scoped) so CDP screenshot latency never compresses the 5,380ms
            #    native LiveBuild animation and ctx2x stays untouched for Clips & scene_17-20.
            wb_ctx = ctx2x.browser.new_context(
                viewport={"width": CANVAS_W, "height": CANVAS_H},
                color_scheme="dark",
                device_scale_factor=2,
            )
            page_wb: Any = None
            try:
                page_wb = _open_page(
                    wb_ctx,
                    ctx.base_url,
                    "?view=visualization",
                    remove_storage_keys=_clear_tiling(),
                    wait_testids=["nodes-library", "nodes-type-row"],
                    collapse_sidebar=True,
                    install_clock=True,
                    splash_selector=splash_sel,
                    settle_ms=800,
                )

                # Pause virtual clock BEFORE clicking card (while NodesLibrary is idle) so
                # pause_at() never races with Excalidraw mount JS and LiveBuild starts cleanly
                # at sim frame 0. CRITICAL: pass UTC datetime, NEVER raw milliseconds!
                t_pause_ms = int(page_wb.evaluate("Date.now()")) + 2000
                page_wb.clock.pause_at(datetime.fromtimestamp(t_pause_ms / 1000.0, tz=UTC))

                def _fresh_board_scene(route: Any) -> None:
                    if route.request.method != "GET":
                        route.continue_()
                        return
                    try:
                        resp = route.fetch()
                        payload = resp.json()
                        scene_obj = payload.get("scene") if isinstance(payload, dict) else None
                        if isinstance(scene_obj, dict) and isinstance(
                            scene_obj.get("elements"), list
                        ):
                            for elem in scene_obj["elements"]:
                                if isinstance(elem, dict) and not elem.get("isDeleted"):
                                    custom = elem.get("customData")
                                    if isinstance(custom, dict) and custom.get("by") == "assistant":
                                        elem["updated"] = t_pause_ms - 500
                        route.fulfill(
                            status=resp.status,
                            content_type="application/json",
                            body=json.dumps(payload),
                        )
                    except Exception as exc:  # noqa: BLE001 - broad-except: route fetch fallback
                        log.debug("Whiteboard scene timestamp refresh skipped: %s", exc)
                        route.continue_()

                page_wb.route("**/api/nodes/*/scene*", _fresh_board_scene)

                card = (
                    page_wb.locator('[data-testid="node-card"]')
                    .filter(has_text="Local-first system diagram")
                    .first
                )
                card.scroll_into_view_if_needed()
                card.evaluate("el => el.click()")

                # Pump virtual clock until Whiteboard mounts, fetches /scene, loads fonts,
                # and activates native LiveBuild + BoardPresence.
                live_wait_steps = 0
                for step_i in range(1, 201):
                    page_wb.clock.run_for(50)
                    time.sleep(0.025)
                    if (
                        page_wb.locator('[data-testid="live-presence"][data-visible="true"]').count()
                        > 0
                    ):
                        live_wait_steps = step_i
                        break
                log.info(
                    "  scene_16 Whiteboard LiveBuild presence detected at wait step %d",
                    live_wait_steps,
                )

                # Deterministic 20fps capture (stride=3 @ 60fps = 50ms video/step, 492 frames):
                # 36ms virtual clock / 50ms video step = 0.72x cadence (all 13 pieces draw
                # across 0.00..7.47s + 0.73s crisp hold, < 600ms THINKING_AFTER_MS).
                writer.hide_pointer()
                total_wb_frames = round(wb_s * ctx.fps)
                stride = 3
                emitted = 0
                while emitted < total_wb_frames:
                    chunk = min(stride, total_wb_frames - emitted)
                    writer.write_snapshot(page_wb, cam_wb, bezel=True, repeat=chunk)
                    emitted += chunk
                    if emitted < total_wb_frames:
                        page_wb.clock.run_for(36)
                writer.pad_to_duration(page_wb, data_s + wb_s, cam_wb, bezel=True)
            finally:
                if page_wb is not None:
                    page_wb.close()
                wb_ctx.close()

            # 3. Clips multi-scene timeline at FULL 1.00x (ZERO skeleton, live Q4 playback!)
            _return_to_nodes_library(page, ctx.base_url, splash_sel)
            if _open_node_card(page, "Q4 release highlights"):
                play_btn = page.locator('[data-testid="motion-play"]').first
                try:
                    play_btn.wait_for(state="visible", timeout=15_000)
                except Exception as exc:  # noqa: BLE001
                    log.debug("Motion play button wait fallback: %s", exc)
                page.wait_for_timeout(600)
                writer.hide_pointer()
                writer.hold(page, 0.50, cam_full, bezel=True)
                if play_btn.count() > 0:
                    play_xy = _element_center(page, '[data-testid="motion-play"]', (420.0, 680.0))
                    writer.move_pointer(page, play_xy, 0.35, cam_full, bezel=True)
                    writer.click_ripple(
                        page,
                        play_xy,
                        cam_full,
                        bezel=True,
                        on_click=lambda: play_btn.click(timeout=2500),
                    )
                    writer.hide_pointer()
                    rem_clips = max(2.0, total_s - writer.seconds_written())
                    writer.capture_live(page, rem_clips, cam_full, bezel=True, sample_fps=25)
                    stop_btn = page.locator('[data-testid="motion-stop"]').first
                    if stop_btn.count() > 0:
                        stop_btn.click(timeout=2000)
                writer.pad_to_duration(page, total_s, cam_full, bezel=True)
        _record_artifact(ctx, "scene_16_nodes_visual", "scene_16", writer, bezel=True)
    finally:
        page.close()


def capture_scene_17(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_17: Unclipped Pin Comments -> Send 2 comments -> Active UpkeepBar + Undo menu."""
    total_s = ctx.durations_s["scene_17"]
    out = ctx.out_dir / "scene_17_node_pins.mp4"

    page = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=visualization",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["nodes-library", "nodes-type-row"],
        collapse_sidebar=True,
        splash_selector=_boot_splash_selector(ctx.route_report),
        settle_ms=1100,
    )
    # Zero-spend safety: intercept POST /api/nodes/*/comments so clicking Send never calls an LLM.
    page.route(
        "**/api/nodes/*/comments*",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"ok": True, "queued": 2}),
        ),
    )

    try:
        # Full 1.00x with collapsed sidebar keeps title, pins, Pause, and UpkeepBar 100% unclipped!
        cam_stage = CameraState(1.0, 0.5, 0.5)
        cam_bar = CameraState(1.0, 0.5, 0.5)

        if _open_node_card(page, "Q4 Revenue & Operations"):
            from playwright.sync_api import Error as PlaywrightError
            from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

            _wait_analytics_ready(page, label="scene_17_pins_open", settle_ms=250)
            # Switch to rendered page if opened in native Analytics editor.
            view_page_btn = page.locator('[data-testid="data-view-page"]').first
            if (
                page.locator('[data-testid="visualization-frame"]').count() == 0
                and view_page_btn.count() > 0
            ):
                view_page_btn.click(timeout=3000)
                try:
                    page.locator('[data-testid="node-preview-frame"]').first.wait_for(
                        state="visible", timeout=10_000
                    )
                    page.frame_locator('[data-testid="node-preview-frame"]').get_by_text(
                        "48.2k", exact=False
                    ).first.wait_for(state="visible", timeout=10_000)
                except (PlaywrightTimeoutError, PlaywrightError) as exc:
                    log.warning("scene_17 preview-frame wait fallback: %s", exc)
                page.wait_for_timeout(300)

        with DeterministicClipWriter(out, fps=ctx.fps) as writer:
            writer.hold(page, 1.75, cam_stage, bezel=True)

            # 1. Toggle Comment mode ON in NodeBar.
            comment_xy = _element_center(
                page, '[data-testid="visualization-comment"]', (1120.0, 980.0)
            )
            writer.move_pointer(page, comment_xy, 0.40, cam_stage, bezel=True)

            def _toggle_comment() -> None:
                btn = page.locator('[data-testid="visualization-comment"]').first
                if btn.count() > 0:
                    btn.click(timeout=3000)

            writer.click_ripple(page, comment_xy, cam_stage, bezel=True, on_click=_toggle_comment)
            from playwright.sync_api import Error as PlaywrightError
            from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

            try:
                page.locator('[data-testid="visualization-frame"]').first.wait_for(
                    state="visible", timeout=8_000
                )
                page.frame_locator('[data-testid="visualization-frame"]').get_by_text(
                    "48.2k", exact=False
                ).first.wait_for(state="visible", timeout=8_000)
            except (PlaywrightTimeoutError, PlaywrightError) as exc:
                log.warning("scene_17 comment-frame wait fallback: %s", exc)
            page.wait_for_timeout(250)

            # 2. Drop Pin #1 & Pin #2 onto rendered node iframe (pointer hidden while typing!).
            frame_box = None
            frame_loc = page.locator('[data-testid="visualization-frame"]').first
            if frame_loc.count() > 0:
                frame_box = frame_loc.bounding_box(timeout=3000)
            pin1_xy = (
                (
                    frame_box["x"] + frame_box["width"] * 0.36,
                    frame_box["y"] + frame_box["height"] * 0.28,
                )
                if frame_box
                else (780.0, 340.0)
            )
            pin2_xy = (
                (
                    frame_box["x"] + frame_box["width"] * 0.62,
                    frame_box["y"] + frame_box["height"] * 0.52,
                )
                if frame_box
                else (1120.0, 540.0)
            )

            for pin_xy, note_text in (
                (pin1_xy, "Break out EU vs US revenue"),
                (pin2_xy, "Highlight Q4 margin delta"),
            ):
                writer.move_pointer(page, pin_xy, 0.40, cam_stage, bezel=True)
                writer.click_ripple(
                    page,
                    pin_xy,
                    cam_stage,
                    bezel=True,
                    on_click=lambda pt=pin_xy: page.mouse.click(pt[0], pt[1]),
                )
                page.wait_for_timeout(220)
                writer.type_text(page, note_text, 1.05, cam_stage, bezel=True, hide_pointer=True)
                page.keyboard.press("Enter")
                page.wait_for_timeout(220)

            # 3. Click "Send 2 comments" cleanly and park pointer immediately.
            send_xy = _element_center(
                page, '[data-testid="visualization-comments-send"]', (1060.0, 980.0)
            )
            writer.move_pointer(page, send_xy, 0.40, cam_stage, bezel=True)

            def _click_send() -> None:
                btn = page.locator('[data-testid="visualization-comments-send"]').first
                if btn.count() > 0:
                    btn.click(timeout=3000)

            writer.click_ripple(page, send_xy, cam_stage, bezel=True, on_click=_click_send)
            writer.park_pointer(page, cam_stage, dx=160.0, dy=-90.0, duration_s=0.25, bezel=True)
            writer.hold(page, 0.80, cam_stage, bezel=True)

            # 4. Highlight active NodeUpkeepBar ("Kept current · Every 3 hours") & Undo menu!
            writer.hold(page, 1.45, cam_bar, bezel=True)
            more_xy = _element_center(page, '[data-testid="visualization-more"]', (960.0, 44.0))
            writer.move_pointer(page, more_xy, 0.40, cam_bar, bezel=True)

            def _open_more() -> None:
                btn = page.locator('[data-testid="visualization-more"]').first
                if btn.count() > 0:
                    btn.click(timeout=3000)

            writer.click_ripple(page, more_xy, cam_bar, bezel=True, on_click=_open_more)
            writer.park_pointer(page, cam_bar, dx=180.0, dy=95.0, duration_s=0.25, bezel=True)
            writer.pad_to_duration(page, total_s, cam_bar, bezel=True)
        _record_artifact(ctx, "scene_17_node_pins", "scene_17", writer, bezel=True)
    finally:
        page.close()


def capture_scene_18(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_18 (TourCard UI, sidebar collapsed): Tiling Stage gutter drag -> Folio diff."""
    total_s = ctx.durations_s["scene_18"]
    tiling_s = float(TOUR_CARD_TIMING["scene_18"]["tiling_s"])
    out = ctx.out_dir / "scene_18_tour_ui.mp4"
    splash_sel = _boot_splash_selector(ctx.route_report)

    repos = ctx.seed_manifest.get("repos", {})
    sids = ctx.seed_manifest.get("chats", {}).get("ide_session_ids", [""])
    tiling_storage = {
        KEY_TILING_LAYOUT: {
            "tree": {
                "kind": "split",
                "dir": "row",
                "ratio": 0.54,
                "a": {"kind": "leaf", "section": "agentic-ide"},
                "b": {"kind": "leaf", "section": "visualization"},
            },
            "focused": 0,
        },
        KEY_IDE_SELECTION: {
            "projectId": repos.get("ledger_project_id", ""),
            "sessionId": sids[0] if sids else "",
        },
        KEY_IDE_SPLIT: {"split": [], "mainAt": 0},
    }
    page_tile = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=agentic-ide",
        local_storage=tiling_storage,
        wait_testids=["tiling-stage", "igentic-ide", "nodes-library"],
        guard_seeded_sessions=True,
        collapse_sidebar=True,
        splash_selector=splash_sel,
        settle_ms=1200,
    )
    page_folio = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=folio",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["folio-view", "folio-status", "folio-pane"],
        collapse_sidebar=True,
        splash_selector=splash_sel,
        settle_ms=1200,
    )
    try:
        # Unclipped 1.00x inside TourCard (1312x738) keeps top Layout bar & Folio title intact!
        cam_tile = CameraState(1.0, 0.5, 0.5)
        cam_folio = CameraState(1.0, 0.5, 0.5)
        with DeterministicClipWriter(out, fps=ctx.fps) as writer:
            # Part 1: Tiling stage with smooth animated center gutter drag.
            writer.hold(page_tile, 1.5, cam_tile, bezel=False)
            sep_xy = _element_center(page_tile, '[role="separator"]', (1020.0, 540.0))
            writer.move_pointer(page_tile, sep_xy, 0.50, cam_tile, bezel=False)
            page_tile.mouse.move(sep_xy[0], sep_xy[1])
            page_tile.mouse.down()
            for step in range(1, 13):
                nx = sep_xy[0] - step * 14.0
                page_tile.mouse.move(nx, sep_xy[1])
                writer.write_snapshot(
                    page_tile, cam_tile, bezel=False, repeat=3, pointer=(nx, sep_xy[1])
                )
            page_tile.mouse.up()
            writer.hide_pointer()
            writer.pad_to_duration(page_tile, tiling_s, cam_tile, bezel=False)

            # Part 2: Folio proposals & local VAT rounding diff (3 finished runs counted!).
            writer.hold(page_folio, 1.8, cam_folio, bezel=False)
            vat_loc = page_folio.get_by_text("Fix per-line VAT rounding", exact=False).first
            if vat_loc.count() > 0:
                box = vat_loc.bounding_box(timeout=2000)
                xy = (
                    (box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5)
                    if box
                    else (620.0, 360.0)
                )
                writer.move_pointer(page_folio, xy, 0.50, cam_folio, bezel=False)
                writer.click_ripple(
                    page_folio,
                    xy,
                    cam_folio,
                    bezel=False,
                    on_click=lambda: vat_loc.click(timeout=3000),
                )
                writer.park_pointer(
                    page_folio, cam_folio, dx=160.0, dy=95.0, duration_s=0.25, bezel=False
                )
                page_folio.wait_for_timeout(500)
            writer.pad_to_duration(page_folio, total_s, cam_folio, bezel=False)
        _record_artifact(ctx, "scene_18_tour_ui", "scene_18", writer, bezel=False)
    finally:
        page_tile.close()
        page_folio.close()


def capture_scene_19(ctx: CaptureContext, ctx2x: Any, _ctx1x: Any) -> None:
    """scene_19 (TourCard UI, sidebar collapsed): Trust & Privacy -> Healthy Voice Hub."""
    total_s = ctx.durations_s["scene_19"]
    trust_s = float(TOUR_CARD_TIMING["scene_19"]["trust_s"])
    out = ctx.out_dir / "scene_19_tour_ui.mp4"
    splash_sel = _boot_splash_selector(ctx.route_report)

    page_trust = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=trust",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["trust-view"],
        collapse_sidebar=True,
        splash_selector=splash_sel,
        settle_ms=1000,
    )
    page_voice = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=dictation",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["voice-tab-content"],
        healthy_dictation=True,
        collapse_sidebar=True,
        splash_selector=splash_sel,
        settle_ms=1000,
    )
    try:
        # Content-focused 1.24x zooms crop off the left Settings rail so every row is >=14px!
        cam_trust = CameraState(1.24, 0.56, 0.44)
        cam_voice = CameraState(1.24, 0.56, 0.46)
        with DeterministicClipWriter(out, fps=ctx.fps) as writer:
            # Part 1: Trust standing rules -> Activity log (clean, ZERO raw i18n keys!).
            writer.hold(page_trust, 8.60, cam_trust, bezel=False)
            act_btn = page_trust.get_by_role("button", name=re.compile(r"Activity log", re.I)).first
            if act_btn.count() == 0:
                act_btn = page_trust.get_by_role(
                    "tab", name=re.compile(r"Activity log", re.I)
                ).first
            if act_btn.count() > 0:
                box = act_btn.bounding_box(timeout=2000)
                xy = (
                    (box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5)
                    if box
                    else (660.0, 140.0)
                )
                writer.move_pointer(page_trust, xy, 0.45, cam_trust, bezel=False)
                writer.click_ripple(
                    page_trust,
                    xy,
                    cam_trust,
                    bezel=False,
                    on_click=lambda: act_btn.click(timeout=3000),
                )
                writer.park_pointer(
                    page_trust, cam_trust, dx=160.0, dy=95.0, duration_s=0.25, bezel=False
                )
                page_trust.wait_for_timeout(400)
            writer.pad_to_duration(page_trust, trust_s, cam_trust, bezel=False)

            # Part 2: Voice Hub (no setup warning; 6 staggered rows -> Dictionary tab)
            voice_rem = max(1.0, total_s - trust_s)
            writer.hold(page_voice, voice_rem * 0.44, cam_voice, bezel=False)
            dict_btn = page_voice.get_by_role("button", name=re.compile(r"Dictionary", re.I)).first
            if dict_btn.count() == 0:
                dict_btn = page_voice.get_by_role("tab", name=re.compile(r"Dictionary", re.I)).first
            if dict_btn.count() > 0:
                d_box = dict_btn.bounding_box(timeout=2000)
                d_xy = (
                    (d_box["x"] + d_box["width"] * 0.5, d_box["y"] + d_box["height"] * 0.5)
                    if d_box
                    else (520.0, 140.0)
                )
                writer.move_pointer(page_voice, d_xy, 0.45, cam_voice, bezel=False)
                writer.click_ripple(
                    page_voice,
                    d_xy,
                    cam_voice,
                    bezel=False,
                    on_click=lambda: dict_btn.click(timeout=3000),
                )
                writer.park_pointer(
                    page_voice, cam_voice, dx=160.0, dy=95.0, duration_s=0.25, bezel=False
                )
                page_voice.wait_for_timeout(400)
            writer.pad_to_duration(page_voice, total_s, cam_voice, bezel=False)
        _record_artifact(ctx, "scene_19_tour_ui", "scene_19", writer, bezel=False)
    finally:
        page_trust.close()
        page_voice.close()


def capture_scene_20(ctx: CaptureContext, ctx2x: Any, ctx1x: Any) -> None:
    """scene_20: Emit scene_20_tour_ui_part1 (11.80s) + optional live Factory clip (5.35s)."""
    t20 = TOUR_CARD_TIMING["scene_20"]
    part1_s = float(t20["part1_s"])
    plugins_s = float(t20["plugins_s"])
    factory_s = float(t20["factory_s"])
    use_live_factory = ctx.factory_verdict == "render-ok"
    splash_sel = _boot_splash_selector(ctx.route_report)

    out_part1 = ctx.out_dir / "scene_20_tour_ui_part1.mp4"
    out_factory = ctx.out_dir / "scene_20_factory_live.mp4"

    page_plug = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=plugins",
        remove_storage_keys=_clear_tiling(),
        wait_texts=["GitHub", "Plugins"],
        collapse_sidebar=True,
        splash_selector=splash_sel,
        settle_ms=1100,
    )
    page_mkt = _open_page(
        ctx2x,
        ctx.base_url,
        "?view=marketplace",
        remove_storage_keys=_clear_tiling(),
        wait_testids=["marketplace-publish"],
        collapse_sidebar=True,
        splash_selector=splash_sel,
        settle_ms=1100,
    )
    try:
        # Clear ExtensionsSidebar (x=399.4px) by +20.6px; keep Marketplace Publish cleanly inset.
        cam_plug = CameraState(1.28, 0.61, 0.44)
        cam_mkt = CameraState(1.0, 0.5, 0.5)
        with DeterministicClipWriter(out_part1, fps=ctx.fps) as writer:
            # 1. Extensions / Plugins catalog -> click a Preview plugin (e.g. Figma/Notion) to show
            #    genuine Preview badge detail clearly!
            writer.hold(page_plug, 2.50, cam_plug, bezel=False)
            preview_target = page_plug.locator(
                'button:has-text("Figma"), button:has-text("Notion"), button:has-text("Slack")'
            ).first
            if preview_target.count() > 0:
                pbox = preview_target.bounding_box(timeout=2000)
                if pbox:
                    p_xy = (pbox["x"] + pbox["width"] * 0.5, pbox["y"] + pbox["height"] * 0.5)
                    writer.move_pointer(page_plug, p_xy, 0.45, cam_plug, bezel=False)
                    writer.click_ripple(
                        page_plug,
                        p_xy,
                        cam_plug,
                        bezel=False,
                        on_click=lambda: preview_target.click(timeout=2500),
                    )
                    writer.park_pointer(
                        page_plug, cam_plug, dx=160.0, dy=95.0, duration_s=0.25, bezel=False
                    )
                    page_plug.wait_for_timeout(350)
            writer.pad_to_duration(page_plug, plugins_s, cam_plug, bezel=False)

            # 2. Marketplace showcase.
            writer.hide_pointer()
            writer.hold(page_mkt, part1_s - plugins_s, cam_mkt, bezel=False)
            writer.pad_to_duration(page_mkt, part1_s, cam_mkt, bezel=False)
        _record_artifact(
            ctx,
            "scene_20_tour_ui_part1",
            "scene_20",
            writer,
            bezel=False,
            notes=f"Plugins (Preview detail) + Marketplace; factory_verdict={ctx.factory_verdict}",
        )
    finally:
        page_plug.close()
        page_mkt.close()

    # Optional Clip 20B: scene_20_factory_live.mp4 (6.86s) only if WebGL renders real 3D.
    if use_live_factory:
        factory_storage = {
            KEY_TILING_LAYOUT: "",
            "dodaios.factory.settings.v1": {"quality": "reduced", "calm": False},
        }
        page_fac = _open_page(
            ctx1x,
            ctx.base_url,
            "?view=factory&factoryFixture=1",
            local_storage=factory_storage,
            wait_testids=["factory-view", "factory-world"],
            collapse_sidebar=True,
            splash_selector=splash_sel,
            settle_ms=2500,
        )
        try:
            has_fallback = page_fac.locator('[data-testid="factory-fallback"]').count() > 0
            if has_fallback:
                log.warning(
                    "Factory fell back to non-WebGL view during capture; marking use-fallback"
                )
                ctx.factory_verdict = "use-fallback"
                out_factory.unlink(missing_ok=True)
            else:
                cam_fac = CameraState(1.04, 0.51, 0.50)
                with DeterministicClipWriter(out_factory, fps=ctx.fps) as w_fac:
                    w_fac.capture_live(page_fac, factory_s, cam_fac, bezel=False, sample_fps=12)
                    w_fac.pad_to_duration(page_fac, factory_s, cam_fac, bezel=False)
                _record_artifact(
                    ctx,
                    "scene_20_factory_live",
                    "scene_20",
                    w_fac,
                    bezel=False,
                    notes="Live deterministic SwiftShader 3D Factory BETA capture",
                )
        finally:
            page_fac.close()
    else:
        out_factory.unlink(missing_ok=True)


SCENE_HANDLERS: dict[str, Callable[[CaptureContext, Any, Any], None]] = {
    "scene_01": capture_scene_01,
    "scene_02": capture_scene_02,
    "scene_03": capture_scene_03,
    "scene_06": capture_scene_06,
    "scene_07": capture_scene_07,
    "scene_08": capture_scene_08,
    "scene_10": capture_scene_10,
    "scene_13": capture_scene_13,
    "scene_14": capture_scene_14,
    "scene_15": capture_scene_15,
    "scene_16": capture_scene_16,
    "scene_17": capture_scene_17,
    "scene_18": capture_scene_18,
    "scene_19": capture_scene_19,
    "scene_20": capture_scene_20,
}

SCENE_PLANNED_OUTPUTS: dict[str, list[tuple[str, str]]] = {
    "scene_01": [
        ("scene_01_cold_open.mp4", "?view=chats (clean composer typing)"),
        ("scene_01_real_reveal.mp4", "?view=chats (calm live workspace reveal)"),
    ],
    "scene_02": [
        ("scene_02_workspace_part1.mp4", "?view=chats (rail sweep)"),
        ("scene_02_apikeys.mp4", "?view=apikeys (unclipped providers + local models)"),
    ],
    "scene_03": [
        ("scene_03_pan.mp4", "?view=chats"),
        ("scene_03_p1_ide.mp4", "?view=agentic-ide"),
        ("scene_03_p3_memory.mp4", "?view=memory"),
        ("scene_03_p4_si.mp4", "?view=self-improvement"),
        ("scene_03_p5_nodes.mp4", "?view=visualization"),
    ],
    "scene_06": [("scene_06_handoff.mp4", "?view=chats (fresh) -> ?view=agentic-ide")],
    "scene_07": [
        ("scene_07_part1_intro.mp4", "?view=agentic-ide (3 real worktree columns)"),
        ("scene_07_part2_ramp_raw.mp4", "?view=agentic-ide (live tool/diff/terminal 3x source)"),
        ("scene_07_part3_green.mp4", "?view=agentic-ide (9 passed lock)"),
    ],
    "scene_08": [("scene_08_team_room.mp4", "?view=agentic-ide (Team Room AR/BU/RE, 4/90 min)")],
    "scene_10": [
        ("scene_10_memory.mp4", "?view=memory (FTS5, History, real 60s Undo, How it works)")
    ],
    "scene_13": [
        ("scene_13_si.mp4", "?view=self-improvement (+11.1 pts multi-day curve)"),
        ("scene_13_build.mp4", "?view=self-build (Skill + Routine + Memory + Noticed)"),
    ],
    "scene_14": [
        ("scene_14_nodes_library.mp4", "?view=visualization (8-card 4x2 grid + Code view)")
    ],
    "scene_15": [
        ("scene_15_nodes_edit.mp4", "?view=visualization (Docs/Slides Presenter/Sheets 4->10)")
    ],
    "scene_16": [
        ("scene_16_nodes_visual.mp4", "?view=visualization (Analytics/Whiteboard LiveBuild/Clips)")
    ],
    "scene_17": [("scene_17_node_pins.mp4", "?view=visualization (Pins, Send, active UpkeepBar)")],
    "scene_18": [("scene_18_tour_ui.mp4", "tiling-stage -> ?view=folio (TourCard)")],
    "scene_19": [("scene_19_tour_ui.mp4", "?view=trust -> ?view=dictation healthy (TourCard)")],
    "scene_20": [
        ("scene_20_tour_ui_part1.mp4", "?view=plugins (Preview) -> ?view=marketplace (TourCard)"),
        ("scene_20_factory_live.mp4", "?view=factory&factoryFixture=1 (only if render-ok)"),
    ],
}


# ---------------------------------------------------------------------------
# Dry-Run Validator & Main Entrypoint
# ---------------------------------------------------------------------------


def _check_server_health(base_url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url}/api/health", timeout=3.0) as resp:  # noqa: S310
            return resp.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def run_dry_run(ctx: CaptureContext, selected: list[str], report_path: Path) -> int:
    """Validate manifests, routes, timings, and planned clip outputs without Chromium."""
    plan_entries: list[dict[str, Any]] = []
    for sid in selected:
        dur = ctx.durations_s.get(sid, 0.0)
        outputs = []
        for fname, route_desc in SCENE_PLANNED_OUTPUTS[sid]:
            if fname == "scene_20_factory_live.mp4" and ctx.factory_verdict != "render-ok":
                continue
            outputs.append({"file": str(ctx.out_dir / fname), "route": route_desc})
        plan_entries.append(
            {
                "scene_id": sid,
                "duration_s": dur,
                "frames": round(dur * ctx.fps),
                "outputs": outputs,
            }
        )

    summary = {
        "mode": "dry-run",
        "base_url": ctx.base_url,
        "fps": ctx.fps,
        "out_dir": str(ctx.out_dir),
        "seed_manifest_present": bool(ctx.seed_manifest),
        "route_report_path": str(report_path),
        "route_report_present": bool(ctx.route_report),
        "factory_verdict": ctx.factory_verdict,
        "selected_scenes": len(selected),
        "planned_clips": sum(len(e["outputs"]) for e in plan_entries),
        "scenes": plan_entries,
    }
    print(json.dumps(summary, indent=2))
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Deterministic 1080p/60fps live UI capture for the Dodaios demo video."
    )
    parser.add_argument("--all", action="store_true", help="Capture all live UI scenes.")
    parser.add_argument(
        "--only",
        nargs="+",
        metavar="SCENE_ID",
        help="Capture only specified scenes (e.g. --only scene_06 scene_15).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate manifests, timings, routes, and output paths without launching Chromium.",
    )
    parser.add_argument(
        "--auto-server",
        action="store_true",
        help="Start and stop the zero-spend DemoServer automatically around capture.",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_AUDIO_MANIFEST)
    parser.add_argument("--storyboard", type=Path, default=DEFAULT_STORYBOARD)
    parser.add_argument("--seed-manifest", type=Path, default=DEMO_MANIFEST)
    parser.add_argument("--route-report", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument(
        "--factory-verdict",
        choices=("auto", "render-ok", "use-fallback"),
        default="auto",
        help="Override Factory BETA WebGL verdict (default: read from route-report.json).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force overwrite of existing UI clips (clips are always overwritten).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.only:
        unknown = [s for s in args.only if s not in SCENE_HANDLERS]
        if unknown:
            raise ValueError(
                f"Unknown or non-UI scene IDs: {unknown}. Valid UI scenes: {list(UI_SCENE_IDS)}"
            )
        selected = list(dict.fromkeys(args.only))
    else:
        selected = list(UI_SCENE_IDS)

    durations = load_scene_durations(args.manifest, args.storyboard)
    seed_manifest = load_json_optional(args.seed_manifest)
    report_path, route_report = resolve_route_report(args.route_report)
    factory_verdict = resolve_factory_verdict(args.factory_verdict, route_report)

    ctx = CaptureContext(
        base_url=f"http://127.0.0.1:{args.port}",
        fps=args.fps,
        out_dir=args.out_dir,
        durations_s=durations,
        seed_manifest=seed_manifest,
        route_report=route_report,
        factory_verdict=factory_verdict,
    )

    if args.dry_run:
        return run_dry_run(ctx, selected, report_path)

    if not seed_manifest:
        raise FileNotFoundError(
            f"Missing seed manifest at {args.seed_manifest}; run seed_demo_instance.py first."
        )

    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = PLAYWRIGHT_BROWSERS_PATH
    from playwright.sync_api import sync_playwright

    ctx.out_dir.mkdir(parents=True, exist_ok=True)
    server: DemoServer | None = None
    if args.auto_server:
        server = DemoServer(port=args.port, with_fake_llm=True)
        server.start(timeout_s=90.0)
    elif not _check_server_health(ctx.base_url):
        raise RuntimeError(
            f"Demo server is not reachable at {ctx.base_url}/api/health. "
            "Start it via demo_server.py start --with-fake-llm or pass --auto-server."
        )

    try:
        with sync_playwright() as pw:
            chromium_args = [
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--font-render-hinting=none",
                "--disable-gpu-sandbox",
            ]
            if ctx.factory_verdict == "render-ok" and "scene_20" in selected:
                chromium_args.extend(
                    [
                        "--use-gl=angle",
                        "--use-angle=swiftshader",
                        "--enable-webgl",
                        "--ignore-gpu-blocklist",
                    ]
                )
            browser = pw.chromium.launch(headless=True, args=chromium_args)
            ctx2x = browser.new_context(
                viewport={"width": CANVAS_W, "height": CANVAS_H},
                color_scheme="dark",
                device_scale_factor=2,
            )
            ctx1x = browser.new_context(
                viewport={"width": CANVAS_W, "height": CANVAS_H},
                color_scheme="dark",
                device_scale_factor=1,
            )
            try:
                for sid in selected:
                    t0 = time.perf_counter()
                    log.info(
                        "Capturing %s (target %.2fs, factory_verdict=%s)...",
                        sid,
                        ctx.durations_s[sid],
                        ctx.factory_verdict,
                    )
                    SCENE_HANDLERS[sid](ctx, ctx2x, ctx1x)
                    log.info("Finished %s in %.1fs", sid, time.perf_counter() - t0)
            finally:
                ctx2x.close()
                ctx1x.close()
                browser.close()
    finally:
        if server is not None:
            server.stop()

    manifest_path = ctx.out_dir / "ui-manifest.json"
    existing_clips: dict[str, dict[str, Any]] = {}
    if manifest_path.is_file():
        prev = load_json_optional(manifest_path)
        for item in prev.get("clips", []):
            if isinstance(item, dict) and isinstance(item.get("clip_id"), str):
                existing_clips[item["clip_id"]] = item
    for art in ctx.artifacts:
        existing_clips[art.clip_id] = asdict(art)

    manifest_payload = {
        "schema_version": "1.0",
        "fps": ctx.fps,
        "factory_verdict": ctx.factory_verdict,
        "clips": sorted(existing_clips.values(), key=lambda c: (c["scene_id"], c["clip_id"])),
    }
    manifest_path.write_text(json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8")
    log.info("UI capture manifest updated: %s (%d clips)", manifest_path, len(existing_clips))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
