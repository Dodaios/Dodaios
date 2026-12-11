"""Generate the 16.1 x 16.1 km dark war-industry continent heightfield and manifest.

Produces a native Unreal 2017x2017 (32x32 63-quad components) 16-bit heightfield
at 8 m/vertex (16,128 m per side), a bathymetry mask, a shaded tactical minimap
texture, and basin.json with all 12 strategic sectors and inter-sector supply routes.
"""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt, gaussian_filter, map_coordinates

SAMPLES = 2017
GRID_METRES = 8
SIZE_METRES = (SAMPLES - 1) * GRID_METRES  # 16,128 m (~16.1 km)
ORIGIN = -SIZE_METRES / 2  # -8,064 m
Z_SCALE = 600  # 128 integer steps per 600 cm -> covers -1536 m .. +1536 m cleanly

# 12 hand-authored strategic sectors across the full 16x16 km continent (metres).
# Keeps summit, valley and harbor IDs for backward compatibility with saved placements.
SECTORS = {
    "bastion": {"pos": (-5200, -5400), "role": "fortress", "pad": (115, 85), "min_z": 360.0},
    "summit": {"pos": (-1200, -5800), "role": "citadel", "pad": (125, 90), "min_z": 460.0},
    "reactor": {"pos": (3800, -5200), "role": "reactor", "pad": (115, 85), "min_z": 290.0},
    "proving": {"pos": (-5800, -1600), "role": "proving", "pad": (120, 85), "min_z": 165.0},
    "foundry": {"pos": (-1400, -2000), "role": "foundry", "pad": (130, 95), "min_z": 245.0},
    "arsenal": {"pos": (3600, -1800), "role": "arsenal", "pad": (120, 85), "min_z": 215.0},
    "archive": {"pos": (6200, -600), "role": "archive", "pad": (110, 85), "min_z": 340.0},
    "depot": {"pos": (-5200, 2200), "role": "depot", "pad": (120, 85), "min_z": 85.0},
    "valley": {"pos": (-600, 1600), "role": "logistics", "pad": (130, 95), "min_z": 125.0},
    "refinery": {"pos": (3400, 2000), "role": "refinery", "pad": (120, 85), "min_z": 145.0},
    "harbor": {"pos": (-3800, 5400), "role": "harbor", "pad": (135, 90), "min_z": 11.0, "cap_z": 14.0},
    "shipyard": {"pos": (2600, 5200), "role": "shipyard", "pad": (135, 90), "min_z": 12.0, "cap_z": 15.0},
}

ROUTES = [
    ("bastion", "summit"),
    ("summit", "reactor"),
    ("bastion", "proving"),
    ("proving", "depot"),
    ("depot", "harbor"),
    ("summit", "foundry"),
    ("foundry", "valley"),
    ("valley", "harbor"),
    ("foundry", "proving"),
    ("foundry", "arsenal"),
    ("arsenal", "reactor"),
    ("arsenal", "archive"),
    ("arsenal", "refinery"),
    ("refinery", "shipyard"),
    ("shipyard", "harbor"),
    ("valley", "depot"),
    ("valley", "refinery"),
    ("valley", "shipyard"),
]

LAKE = (1350, -3700)  # Geothermal cooling caldera between summit, foundry and reactor


def smoothstep(lo, hi, x):
    t = np.clip((x - lo) / (hi - lo), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def value_noise_2d(x, y, freq, seed):
    """Fast deterministic smooth value noise over a 2D numpy meshgrid."""
    rng = np.random.default_rng(seed)
    gx = x * freq
    gy = y * freq
    ix = np.floor(gx).astype(np.int64)
    iy = np.floor(gy).astype(np.int64)
    fx = gx - ix
    fy = gy - iy
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)

    # Periodic permutation table of size 256 for fast vectorized lookup
    perm = rng.permutation(256).astype(np.int64)
    vals = rng.uniform(-1.0, 1.0, 256).astype(np.float32)

    def h(a, b):
        return vals[perm[(perm[a & 255] + (b & 255)) & 255]]

    n00 = h(ix, iy)
    n10 = h(ix + 1, iy)
    n01 = h(ix, iy + 1)
    n11 = h(ix + 1, iy + 1)
    nx0 = n00 + (n10 - n00) * ux
    nx1 = n01 + (n11 - n01) * ux
    return nx0 + (nx1 - nx0) * uy


def ridged_fbm(x, y, octaves, base_freq, seed):
    """Ridged multifractal noise for sharp volcanic/basalt mountain spines."""
    total = np.zeros_like(x, dtype=np.float32)
    amp = 1.0
    freq = base_freq
    norm = 0.0
    for i in range(octaves):
        n = value_noise_2d(x, y, freq, seed + i * 37)
        ridge = 1.0 - np.abs(n)
        ridge = ridge * ridge
        total += ridge * amp
        norm += amp
        freq *= 2.07
        amp *= 0.50
    return total / max(norm, 1e-6)


def fbm(x, y, octaves, base_freq, seed):
    total = np.zeros_like(x, dtype=np.float32)
    amp = 1.0
    freq = base_freq
    norm = 0.0
    for i in range(octaves):
        total += value_noise_2d(x, y, freq, seed + i * 53) * amp
        norm += amp
        freq *= 2.03
        amp *= 0.52
    return total / max(norm, 1e-6)


def author():
    axis = (np.arange(SAMPLES, dtype=np.float32) * GRID_METRES + ORIGIN)
    x, y = np.meshgrid(axis, axis)

    # 1. Macro continent slope: towering northern mountain citadel -> terraced midland
    #    plateaus -> deep southern industrial war-harbor fjord bay.
    north_mass = smoothstep(5200.0, -7200.0, y)
    east_ridge = smoothstep(-2000.0, 7400.0, x) * smoothstep(5200.0, -4500.0, y)
    west_escarpment = smoothstep(1000.0, -7200.0, x) * smoothstep(3500.0, -6000.0, y)

    # Domain warp for natural tectonic fractures
    wx = x + fbm(x, y, 3, 1.0 / 3400.0, 101) * 780.0
    wy = y + fbm(x, y, 3, 1.0 / 3400.0, 202) * 780.0

    macro_ridges = ridged_fbm(wx, wy, 5, 1.0 / 4200.0, 303)
    fine_crags = ridged_fbm(x, y, 4, 1.0 / 950.0, 404)
    broad_undulation = fbm(x, y, 4, 1.0 / 2600.0, 505)

    relief = (
        28.0
        + north_mass * 380.0
        + east_ridge * 165.0
        + west_escarpment * 145.0
        + macro_ridges * (95.0 + north_mass * 250.0)
        + fine_crags * (24.0 + north_mass * 48.0)
        + broad_undulation * 55.0
    )

    # 2. Carve deep southern fjord bay & shipping channel (south of y ~ 5300 m)
    coast_curve = (
        5550.0
        + 420.0 * np.sin(x / 1850.0)
        + 210.0 * np.cos(x / 720.0)
        - 520.0 * np.exp(-((x + 500.0) / 1400.0) ** 2)  # Deep central shipping inlet
    )
    sea_mask = smoothstep(coast_curve - 450.0, coast_curve + 550.0, y)
    relief = relief * (1.0 - sea_mask) + (-38.0 - 24.0 * smoothstep(coast_curve + 550.0, 7900.0, y)) * sea_mask

    # Central tactical canyon running N-S between foundry, valley and central inlet
    canyon_center_x = -650.0 + 380.0 * np.sin(y / 2100.0)
    canyon_dist = np.abs(x - canyon_center_x)
    canyon_cut = (1.0 - smoothstep(260.0, 1250.0, canyon_dist)) * smoothstep(-3500.0, 4800.0, y)
    relief -= canyon_cut * 65.0 * (1.0 - sea_mask)

    # Seabed depth smoothing for clean shoreline angles
    sea = relief < 0.2
    seabed = -np.minimum(72.0, distance_transform_edt(sea) * GRID_METRES * 0.14)
    relief = np.where(sea, np.minimum(relief, seabed), relief)

    def at(x_m, y_m):
        return float(
            map_coordinates(
                relief,
                [[(y_m - ORIGIN) / GRID_METRES], [(x_m - ORIGIN) / GRID_METRES]],
                order=1,
            )[0]
        )

    # 3. Geothermal cooling caldera lake in the northern highlands
    lake_level = round(max(190.0, at(*LAKE) - 18.0))
    ldx, ldy = (x - LAKE[0]) / 460.0, (y - LAKE[1]) / 340.0
    lrad = np.hypot(ldx + 0.18 * ldy, ldy)
    lang = np.arctan2(ldy, ldx)
    lrad *= 1.0 + 0.11 * np.cos(3.0 * lang) + 0.06 * np.sin(5.0 * lang)
    shore = lake_level + (lrad - 1.0) * 48.0
    lweight = 1.0 - smoothstep(1.02, 1.65, lrad)
    relief = relief * (1.0 - lweight) + shore * lweight

    # 4. Stamp all 12 fortified strategic sector plateaus into the relief
    anchors = {}
    sector_levels = {}
    for sector_id, spec in SECTORS.items():
        px, py = spec["pos"]
        half_x, half_y = spec["pad"]
        sampled = at(px, py)
        level = max(spec["min_z"], sampled)
        if "cap_z" in spec:
            level = min(spec["cap_z"], max(spec["min_z"], sampled))
        dx = np.maximum(np.abs(x - px) - half_x, 0.0)
        dy = np.maximum(np.abs(y - py) - half_y, 0.0)
        dist = np.hypot(dx, dy)
        # Stepped industrial terrace skirt (steep armored cut + outer blend)
        blend = smoothstep(0.0, 95.0, dist)
        relief = level * (1.0 - blend) + relief * blend
        anchors[sector_id] = [int(px * 100), int(py * 100), int(round(level * 100))]
        sector_levels[sector_id] = level

    # 5. Subtle graded supply highway corridors linking connected sectors
    for src, dst in ROUTES:
        ax, ay = SECTORS[src]["pos"]
        bx, by = SECTORS[dst]["pos"]
        az, bz = sector_levels[src], sector_levels[dst]
        vx, vy = bx - ax, by - ay
        seg_len_sq = max(1.0, float(vx * vx + vy * vy))
        t = np.clip(((x - ax) * vx + (y - ay) * vy) / seg_len_sq, 0.0, 1.0)
        proj_x = ax + t * vx
        proj_y = ay + t * vy
        dist = np.hypot(x - proj_x, y - proj_y)
        # Only flatten within 34 m of the route centerline, softly blending to 76 m
        corridor = 1.0 - smoothstep(26.0, 74.0, dist)
        # Do not carve underwater harbor crossings
        above_water = smoothstep(2.0, 10.0, relief)
        end_fade = smoothstep(0.03, 0.12, t) * smoothstep(0.97, 0.88, t)
        w = corridor * above_water * end_fade * 0.42
        # Smooth the terrain along the highway without destroying macro ridges
        smoothed = gaussian_filter(relief, sigma=2.2)
        target_z = np.maximum(6.0, smoothed * 0.85 + (az * (1.0 - t) + bz * t) * 0.15)
        relief = relief * (1.0 - w) + target_z * w

    # 6. Encode 16-bit Unreal R16 heightfield
    encoded = np.rint(32768.0 + relief * 100.0 * 128.0 / Z_SCALE)
    if encoded.min() < 0 or encoded.max() > 65535:
        raise ValueError(f"Landscape height range overflow: [{encoded.min()}, {encoded.max()}]")
    raw = encoded.astype("<u2").tobytes()

    root = Path(__file__).parent
    (root / "FjordBasin.r16").write_bytes(raw)

    # 7. Bathymetry mask
    water_z = np.where(lrad < 1.12, lake_level, 0.0)
    depth = np.clip((water_z - relief) / 60.0, 0.0, 1.0)
    Image.fromarray(np.rint(depth * 255.0).astype("uint8")).save(root / "T_Bathymetry.png")

    # 8. Shaded relief minimap preview (512x512 dark tactical radar aesthetic)
    mini = relief[::4, ::4]
    gy, gx = np.gradient(mini, GRID_METRES * 4)
    shade = np.clip(0.55 - gx * 0.9 - gy * 0.7, 0.12, 1.0)
    elev = np.clip(mini / 560.0, 0.0, 1.0)
    img = np.zeros((*mini.shape, 3), dtype=np.uint8)
    is_sea = mini < 0.5
    # Dark gunmetal / iron-slate tactical palette
    img[..., 0] = np.where(is_sea, 10, np.clip((26 + elev * 52) * shade, 12, 115)).astype(np.uint8)
    img[..., 1] = np.where(is_sea, 16, np.clip((31 + elev * 56) * shade, 15, 122)).astype(np.uint8)
    img[..., 2] = np.where(is_sea, 24, np.clip((36 + elev * 60) * shade, 18, 130)).astype(np.uint8)
    Image.fromarray(img).resize((512, 512), Image.Resampling.BILINEAR).save(root / "T_MinimapRelief.png")

    # 9. Manifest (basin.json)
    metadata = {
        "samples": SAMPLES,
        "xy_scale_cm": GRID_METRES * 100,
        "z_scale": Z_SCALE,
        "origin_cm": int(ORIGIN * 100),
        "size_cm": int(SIZE_METRES * 100),
        "sites_cm": anchors,
        "sector_roles": {k: v["role"] for k, v in SECTORS.items()},
        "routes": [list(pair) for pair in ROUTES],
        "lake_cm": [int(LAKE[0] * 100), int(LAKE[1] * 100), int(lake_level * 100)],
        "height_sha256": hashlib.sha256(raw).hexdigest(),
    }
    (root / "basin.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(
        f"Generated 16.1x16.1 km heightfield ({SAMPLES}x{SAMPLES} @ {GRID_METRES}m), "
        f"{len(anchors)} strategic sectors, {len(ROUTES)} supply routes."
    )


if __name__ == "__main__":
    author()
