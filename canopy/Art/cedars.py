"""Detailed, opaque counterparts of the thirty-two coast-range cedar meshes.

The distant meshes remain the source of the survey. Each crown keeps its
original bounding box and growth direction in both of the nearer libraries.
Only the inspection grid uses translations. The runtime supplies the trees'
actual placements from the outdoor scene.
"""

from collections import defaultdict
from math import atan2, pi, sin, tau
from random import Random

import bpy

from redwood_canopy import NEEDLES, PROFILES, cedar, radial
from redwood_land import UP, shade, v
from stations_kit import Parts, circle, xf

BARK = (
    (0.042, 0.018, 0.009),
    (0.066, 0.027, 0.014),
    (0.094, 0.043, 0.019),
    (0.131, 0.065, 0.031),
    (0.166, 0.081, 0.037),
)
GOLDEN_ANGLE = 2.39996323


def name(tier, variant):
    return f"Ridge cedar {tier} {variant}"


class Survey(Parts):
    """Measure the original crown, leader and major forks during construction."""

    def __init__(self, tier, variant):
        super().__init__()
        self.tier = tier
        self.variant = variant
        self.main = []
        self.needles = []
        self.bole = defaultdict(list)
        cedar(self, variant, tier)
        if len(self.main) < 8 or not self.bole:
            raise ValueError(f"No branch survey for {name(tier, variant)}")
        self.main.sort(key=lambda q: q[0])
        self.bottom = min(self.bole)
        self.top = max(self.bole)
        self.low = min(p.z for p in self.needles)
        self.high = max(p.z for p in self.needles)
        self.bounds = [
            (min(q[k] for q in self.pos), max(q[k] for q in self.pos)) for k in (0, 1)
        ]
        self.centers = {
            h: sum(ring, v(0, 0)) / len(ring) for h, ring in self.bole.items()
        }
        self.centers[0.0] = v(0, 0)
        self.heights = sorted(self.centers)

    def add(self, verts, faces, mat, normals=None):
        first = len(self.pos)
        super().add(verts, faces, mat, normals)
        points = self.pos[first:]
        if mat == "fir bark":
            for p in points:
                self.bole[p.z].append(p)
        else:
            self.needles.extend(points)
            # Each original branch starts at the bole, followed by its right
            # shoulder and terminal bud. Lateral sprays do not carry normals.
            if normals is not None and len(points) == (6 if self.tier < 2 else 5):
                root, _, end = points[:3]
                d = end - root
                self.main.append(
                    (root.z, atan2(d.y, d.x), d.xy.length, d.z, int(mat.split()[-1]))
                )

    def center(self, z):
        levels = self.heights
        for a, b in zip(levels, levels[1:]):
            if z <= b:
                p = self.centers[a].lerp(self.centers[b], (z - a) / (b - a))
                p.z = z
                return p
        p = self.centers[levels[-1]].copy()
        p.z = z
        return p

    def branches(self):
        """Keep existing leader attachments and fill the intervening whorls."""
        seed = 18347 + 397 * self.tier + 853 * self.variant
        r = Random(seed)
        count = 45 + self.variant % 3
        n = len(self.main)
        for i, (z, a, length, rise, tone) in enumerate(self.main):
            yield z, a, length, rise, tone
            extra = (i + 1) * count // n - i * count // n - 1
            q = (
                self.main[i + 1]
                if i + 1 < n
                else (self.top, 0.0, length * 0.28, 0.434, tone)
            )
            for k in range(extra):
                f = (k + r.uniform(0.49, 0.97)) / (extra + 0.48)
                u = (1 - f) * z + f * q[0]
                spread = ((1 - f) * length + f * q[2]) * r.uniform(0.684, 1.097)
                lift = ((1 - f) * rise + f * q[3]) + r.uniform(-0.136, 0.139) * spread
                yield (
                    u,
                    a + GOLDEN_ANGLE * (k + 1) + r.uniform(-0.36, 0.41),
                    spread,
                    lift,
                    tone,
                )

    def fit(self, b, first):
        """Preserve the trunk attachment while matching each crown extremum."""
        crown = b.pos[first:]
        # A downward facing branch can extend a little below its first spray.
        foliage = {
            slot for key, slot in b.slot.items() if key.startswith("Cedar spray ")
        }
        low = min(
            b.pos[i].z
            for face, slot in zip(b.faces, b.ids)
            if slot in foliage
            for i in face
        )
        high = max(p.z for p in crown)
        # On broad-topped crowns the very highest shoot can overhang the
        # wood. Keep all branch attachments on the shaft, then grow the tip.
        scale = (min(self.high, self.top - 0.067) - self.low) / (high - low)
        # Re-center each horizontal slice on the same leaning trunk. Separate
        # east/west and north/south factors preserve windward asymmetry.
        factors = [[float("inf")] * 2 for _ in range(2)]
        for p in crown:
            old = self.center(p.z)
            new = self.center(self.low + (p.z - low) * scale)
            p += new - old
            for k in (0, 1):
                d = p[k] - new[k]
                if abs(d) > 1.0e-6:
                    side = int(d > 0)
                    factors[k][side] = min(
                        factors[k][side], (self.bounds[k][side] - new[k]) / d
                    )
        for p in crown:
            center = self.center(p.z)
            for k in (0, 1):
                d = p[k] - center[k]
                p[k] = center[k] + d * factors[k][int(d > 0)]


def limb(b, path, widths, key, n=4):
    """A tapered swept branch, embedded at its base and capped at its tip."""
    rings = []
    for i, point in enumerate(path):
        axis = (path[min(i + 1, len(path) - 1)] - path[max(0, i - 1)]).normalized()
        normal = UP.cross(axis).normalized()
        tangent = axis.cross(normal)
        rings.append(
            [point + (normal * x + tangent * y) * widths[i] for x, y in circle(n)]
        )
    b.stack(rings, key, caps=False)
    b.add(rings[-1], [tuple(range(n))], key)


def bole(b, s, near):
    r = Random(169 + s.variant * 373 + s.tier * 457)
    n = 16 if near else 8
    phase = r.random() * tau
    flutes = [r.uniform(0.888, 1.12) for _ in range(n)]
    base = 0.309 if s.tier < 2 else 0.282
    levels = [(s.bottom, 0.47), (0, 0.438), (0.41, 0.364), (1.29, base)]
    for k in range(1, 10 if near else 5):
        f = k / (9 if near else 4)
        levels.append((1.29 + (s.top - 1.29) * f, base * (1 - f) ** 0.753 + 0.028))
    rings = []
    for z, radius in levels:
        p = s.center(z)
        twist = 0.029 * sin(z * 0.56)
        offsets = [
            radial(phase + i * tau / n + twist) * (radius * flutes[i]) for i in range(n)
        ]
        mean = sum(offsets, v(0, 0)) / n
        rings.append([p + d - mean for d in offsets])
    # Taper the vertical seams so highlights break at the foot of the tree.
    for i in range(n):
        strip = [q for ring in rings for q in (ring[i], ring[(i + 1) % n])]
        b.add(
            strip,
            [(j, j + 1, j + 3, j + 2) for j in range(0, len(strip) - 2, 2)],
            f"Cedar bark {r.choice((0, 1, 1, 2, 2, 3, 4))}",
        )
    b.add(rings[-1], [tuple(range(n))], "Cedar bark 2")
    b.add(rings[0], [tuple(reversed(range(n)))], "Cedar bark 0")
    for j in range(7 if near else 4):
        d = radial(phase + j * GOLDEN_ANGLE)
        side = UP.cross(d)
        foot = (
            d * r.uniform(0.795, 1.189)
            + side * r.uniform(-0.193, 0.197)
            - UP * r.uniform(0.168, 0.389)
        )
        a = UP * r.uniform(0.47, 1.17) + d * 0.192
        mid = d * 0.443 + UP * 0.167
        limb(
            b,
            (a, mid, foot),
            (0.109, 0.158, 0.041),
            f"Cedar bark {j % 4}",
            5 if near else 3,
        )
    if near:
        for i in range(7):
            p = s.center(s.low * r.uniform(0.313, 0.966))
            d = radial(phase + i * GOLDEN_ANGLE)
            t = p + d * r.uniform(0.343, 0.686) + UP * r.uniform(0.016, 0.338)
            limb(
                b,
                (p, p.lerp(t, 0.47) + UP * 0.061, t),
                (0.069, 0.048, 0.021),
                "Cedar bark 2",
                5,
            )


def fan(b, start, tip, wing, lift, key):
    """A folded spray with asymmetric edges and a raised central vein."""
    center = start.lerp(tip, 0.519)
    vein = tip - start
    lateral = vein * 0.081
    # Roll the shading across the leaf edges as the blade curls and tapers.
    # Shared normals retain a soft surface even on the smallest branch tips.
    axis = vein.normalized()
    canopy = axis.cross(wing).normalized()
    edge = canopy.cross(axis) * min(0.67, lift / wing.length)
    b.add(
        (start, center - wing - lateral, center + UP * lift, center + wing, tip),
        ((0, 1, 2), (0, 2, 3), (1, 4, 2), (2, 4, 3)),
        key,
        (
            canopy - axis * 0.21,
            canopy - edge,
            canopy,
            canopy + edge,
            canopy + axis * 0.27,
        ),
    )


def needle(hue):
    return f"Cedar spray {min(len(NEEDLES) - 1, max(0, hue))}"


def twig(b, seed, p, q, density, hue, near):
    r = Random(seed)
    axis = q - p
    length = axis.length
    d = axis.normalized()
    side = UP.cross(d).normalized()
    if not near:
        wing = side * (length * 0.387 * density) + UP * (
            length * r.uniform(-0.132, 0.131)
        )
        bud = q + d * (length * 0.204)
        fan(b, p, bud, wing, 0.147 * length, needle(hue))
        if (seed // 31) % 3 == 1:
            edge = p.lerp(bud, 0.519) + wing
            tip = q + wing * 1.173 - UP * (length * 0.106)
            b.add(
                (edge, edge.lerp(bud, 0.41) + UP * 0.093, tip, bud),
                [(0, 1, 2), (1, 3, 2)],
                needle(hue + 1),
            )
        return
    # Slender woody side shoot below two alternating rows of scale-like
    # sprays. The raised terminal leaf keeps the ends legible in backlight.
    limb(b, (p, q), (0.0128 * length, 0.0032 * length), "Cedar bark 1", 3)
    for k in range(6):
        sign = 1 if k % 2 else -1
        t = 0.047 + 0.131 * k
        root = p + axis * t
        if k == 5:
            blade = axis * 0.623 + UP * (length * 0.12)
        else:
            blade = (
                d * (0.344 + 0.33 * t)
                + side * sign * r.uniform(0.327, 0.546) * density
                + UP * r.uniform(-0.362, 0.247)
            ) * length
        width = (
            UP.cross(blade).normalized() * r.uniform(0.127, 0.219) * length * density
        )
        wing = width + UP * (length * r.uniform(-0.081, 0.088))
        fan(
            b,
            root,
            root + blade,
            wing,
            length * 0.052,
            needle(hue + r.choice((-1, 0, 0, 0, 1)) + int(k == 5)),
        )


def bough(b, s, fork, index, near):
    z, a, length, rise, tone = fork
    seed = 17627 + s.variant * 3987 + s.tier * 1019 + index * 681
    r = Random(seed)
    d = radial(a)
    side = UP.cross(d)
    f = z / s.top
    sweep = r.uniform(-0.217, 0.239)
    root = s.center(z)
    tip = root + d * (length * 0.854) + side * (sweep * length) + UP * rise
    elbow = (
        root.lerp(tip, 0.364) - side * (sweep * 0.217 * length) - UP * (0.039 * length)
    )
    bow = root.lerp(tip, 0.721) - UP * (r.uniform(0.063, 0.161) * length)
    path = [root, elbow, bow, tip]
    width = 0.016 + 0.019 * length * (1.119 - 0.43 * f)
    if near:
        limb(
            b,
            path,
            (width, width * 0.717, width * 0.427, width * 0.114),
            "Cedar bark 2",
        )
    else:
        limb(
            b, (root, bow, tip), (width, width * 0.53, width * 0.123), "Cedar bark 2", 3
        )
    broad = PROFILES[s.variant][2] < 0.4
    density = 1.054 if broad else 0.973
    for j in range(7):
        t = 0.219 + 0.714 * (j + r.uniform(-0.141, 0.163)) / 6
        step = int(3 * t)
        if near or step == 2:
            p = path[step].lerp(path[step + 1], 3 * t - step)
        else:
            p = root.lerp(bow, 1.5 * t)
        sign = 1 if j % 2 else -1
        fraction = 0.36 + 0.173 * sin(pi * t)
        span = max(0.234, length * fraction * r.uniform(0.74, 1.09))
        bearing = side * (sign * (0.94 - 0.334 * t)) + d * (0.298 + 0.584 * t)
        if j == 6:
            bearing = d + side * sweep
            span *= 0.745
        bend = r.uniform(-0.269, 0.157) + 0.278 * f
        q = p + (bearing.normalized() + UP * bend) * span
        twig(b, seed * 43 + j, p, q, density, tone + r.choice((-1, 0, 0, 1)), near)


def prototype(tier, variant, near):
    s = Survey(tier, variant)
    b = Parts()
    bole(b, s, near)
    first = len(b.pos)
    for i, fork in enumerate(s.branches()):
        bough(b, s, fork, i, near)
    s.fit(b, first)
    for j in range(7 if near else 4):
        # The highest shoot carries the original top elevation. This small
        # fan joins the timber, including variants with an overhanging crown.
        end = s.high - 0.108 * j
        start = min(s.top - 0.133, end - 0.436)
        axis = radial(j * GOLDEN_ANGLE + variant)
        tip = s.center(end) + axis * (0.118 + 0.066 * j)
        fan(b, s.center(start), tip, UP.cross(axis) * 0.126, 0.047, needle(3 + j % 3))
    return b


def palette():
    """Shared material slots for both resolutions and editable scenes."""
    colors = {}
    for i, rgb in enumerate(NEEDLES):
        key = needle(i)
        colors[key] = shade(key, rgb, "leaf", 0.723)
    for i, rgb in enumerate(BARK):
        key = f"Cedar bark {i}"
        colors[key] = shade(key, rgb, "bark", 0.91)
    return colors


def mesh(tier, variant, near, colors):
    """Build one object-local mesh. The caller owns all object placement."""
    return prototype(tier, variant, near).mesh(name(tier, variant), colors)


def library(near):
    colors = palette()
    for tier in range(4):
        for variant in range(8):
            key = name(tier, variant)
            obj = bpy.data.objects.new(key, mesh(tier, variant, near, colors))
            bpy.context.scene.collection.objects.link(obj)
            obj.matrix_world = xf((variant * 13.0, tier * 13.0, 0.0))


def build():
    library(True)
