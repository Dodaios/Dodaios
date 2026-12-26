"""Rebuild native Landscape samples from the licensed Norwegian coastal DEM.

Run with a GLO-30 tile as argument. Uses Pillow, numpy, scipy. Positive Y
runs down the valley towards the fjord. Distances below are Unreal metres.
"""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt, map_coordinates

SAMPLES = 1009
GRID_METRES = 3
ORIGIN = -(SAMPLES - 1) * GRID_METRES / 2
PADS = {"Summit": (-150, -130), "Valley": (-275, 210), "Harbor": (-350, 460)}
LAKE = (-63, -218)
TILE_SHA256 = "df033dc4226b28dfc2331c2cfefeb23efa02822c98624d922d0bf6a842eec553"


def transition(lo, hi, x):
    t = np.clip((x - lo) / (hi - lo), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def author(tile_path):
    if hashlib.sha256(tile_path.read_bytes()).hexdigest() != TILE_SHA256:
        raise ValueError("Unexpected revision of Copernicus N67/E013 source tile")
    heights = np.asarray(Image.open(tile_path))
    axis = np.arange(SAMPLES) * GRID_METRES + ORIGIN
    x, y = np.meshgrid(axis, axis)
    lat = 67.963 - y / (111320 * 0.60)
    lon = 13.072 + x / (111320 * np.cos(np.radians(67.963)) * 0.60)
    indices = ((68 - lat) * 3600, (lon - 13) * 1800)
    relief = map_coordinates(heights, indices, order=3, mode="nearest").clip(min=0) * 0.66
    # The source records the sea surface. Give the flooded contours a seabed
    # so shorelines intersect the water at an angle instead of coplanar faces.
    sea = map_coordinates(heights, indices, order=1, mode="nearest") < 0.16
    relief -= np.minimum(50, distance_transform_edt(sea) * GRID_METRES * 0.35)
    relief += transition(2, 45, relief) * (
        0.7 * np.sin(x * 0.080 + np.sin(y * 0.017)) * np.sin(y * 0.051)
        + 0.41 * np.sin(y * 0.19 + x * 0.081)
    )

    def at(x_m, y_m):
        return float(
            map_coordinates(
                relief, [[(y_m - ORIGIN) / GRID_METRES], [(x_m - ORIGIN) / GRID_METRES]], order=1
            )[0]
        )

    lake_level = round(at(*LAKE) - 5)
    dx, dy = (x - LAKE[0]) / 42, (y - LAKE[1]) / 72
    radius = np.hypot(dx + 0.23 * dy, dy)
    angle = np.arctan2(dy, dx)
    radius *= 1 + 0.10 * np.cos(3 * angle) + 0.05 * np.sin(5 * angle)
    shoreline = lake_level + (radius - 1) * 22
    weight = 1 - transition(1.05, 1.7, radius)
    relief = relief * (1 - weight) + shoreline * weight

    anchors = {}
    for district, (px, py) in PADS.items():
        level = max(3.2, at(px, py))
        # Wide cut benches accept a 23 m cable station and two 24 m build pads.
        half_x, half_y = (49, 26) if district == "Summit" else (42, 22)
        dx, dy = np.maximum(abs(x - px) - half_x, 0), np.maximum(abs(y - py) - half_y, 0)
        blend = transition(0, 32, np.hypot(dx, dy))
        relief = level * (1 - blend) + relief * blend
        anchors[district] = [px * 100, py * 100, round(level * 100)]
    # Unreal height encoding: 128 integer steps per actor Z-scale in centimetres.
    z_scale = 300
    encoded = np.rint(32768 + relief * 100 * 128 / z_scale)
    if encoded.min() < 0 or encoded.max() > 65535:
        raise ValueError("Landscape height range overflow")
    raw = encoded.astype("<u2").tobytes()
    root = Path(__file__).parent
    (root / "FjordBasin.r16").write_bytes(raw)
    water_z = np.where(radius < 1.12, lake_level, 0)
    depth = np.clip((water_z - relief) / 45.0, 0, 1)
    Image.fromarray(np.rint(depth * 255).astype("uint8")).save(root / "T_Bathymetry.png")
    metadata = {
        "samples": SAMPLES,
        "xy_scale_cm": GRID_METRES * 100,
        "z_scale": z_scale,
        "origin_cm": int(ORIGIN * 100),
        "sites_cm": anchors,
        "lake_cm": [LAKE[0] * 100, LAKE[1] * 100, lake_level * 100],
        "height_sha256": hashlib.sha256(raw).hexdigest(),
    }
    (root / "basin.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    author(Path(sys.argv[1]))
