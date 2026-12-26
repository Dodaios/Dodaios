"""Folded sedimentary layers, tilted bedding planes and an eroded high-desert arroyo."""

from math import sin, cos, tau, pi
from collections import defaultdict
from random import Random
from mathutils.bvhtree import BVHTree

from mesa_base import GROUND, RIDGE, UP, YAW, ease, v, world
from stations_kit import xf


def wash_axis(x):
    return -36.1 + 1.52 * sin(0.08 * x) + 0.67 * sin(0.169 * x)


def lower_ground(x, y):
    # The developed terrace is planar. Outside it the fans fall towards dry washes.
    channel = abs(y - wash_axis(x))
    relief = ease(0.0, 1.0, (abs(x) - 142.0) / 38.0) + ease(95.0, 163.0, abs(y))
    w = 1.061 + 0.24 * sin(0.119 * x) + 0.082 * cos(0.259 * x)
    drain = (1.0 - ease(2.11 * w, 8.962 * w, channel)) * (1.0 - ease(35, 51, abs(x)))
    drain *= ease(28.872, 33.263, -y) * ease(-47.43, -42.51, y)
    bar = (1.0 - ease(3.0, 16.0, channel)) * ease(42.0, 68.0, abs(x))
    rough = (
        1.747 * sin(0.062 * x - 0.114 * y)
        + 1.037 * cos(x * 0.173 + y * 0.205)
        + 0.417 * sin(0.471 * x + 0.337 * y)
    )
    basin = (
        7.11 * sin(x * 0.023 + y * 0.031)
        + 4.22 * cos(x * 0.043 - y * 0.021)
        + rough
        + 9.0
    )
    return GROUND - 5.311 * drain + 0.892 * bar + relief * 0.532 * basin


def cross_section(d):
    """The cable runs from u=0 to u=150.86, across this stratigraphic section."""
    row = []

    def point(u, z, key):
        row.append((world(u, d, z), key))

    # A scalloped forewall on the campus side and a higher, sharper opposite lip.
    near = (
        34.42
        + 4.291 * sin(0.057 * d)
        + 2.349 * sin(0.163 * d)
        + 0.698 * sin(0.558 * d)
        + 0.093 * min(96, max(-45, d))
    )
    far = 150.041 + 0.426 * sin(0.293 * d) + 0.604 * cos(0.479 * d)
    far += ease(10, 38, abs(d)) * (
        9.733 * sin(0.041 * d) + 5.716 * sin(0.139 * d) + 1.997 * sin(0.572 * d)
    )
    slot = (near + far) * 0.5 + 7.13 * sin(0.093 * d) + 2.17 * cos(0.234 * d)
    far += 0.286 * sin(0.938 * d)
    slot = min(far - 42.0, max(near + 34.0, slot))
    for u in (*range(-384, -147, 8), *range(-147, 10, 2)):
        p = world(u, d, 0)
        point(u, lower_ground(p.x, p.y), "sand")
    q = world(near - 10, d, 0)
    top = lower_ground(q.x, q.y)
    fold = 0.381 * sin(0.24 * d) + 0.248 * cos(0.448 * d) + 0.799 * sin(0.055 * d)
    rib = sin(d * 0.931) * 0.317 + cos(d * 0.31) * 0.602
    for amount in (0.16, 0.35, 0.53, 0.74):
        u = 9 + (near - 9.0) * amount
        p = world(u, d, 0)
        point(
            u,
            lower_ground(p.x, p.y)
            + amount * fold * 0.43 * ease(41.0, 51.0, max(abs(p.x), abs(p.y) * 1.25)),
            "sand",
        )
    # Each step changes lithology. The undercuts are modelled in section.
    profile = (
        (-3.16, 0.184, "sand"),
        (-1.69, 0.048, "buff"),
        (-0.371, 0.104, "fossil"),
        (0.25, -0.248, "bluff"),
        (0.34, -1.147, "silt"),
        (0.01, -1.493, "shale"),
        (0.34, -1.672, "buff"),
        (0.58, -2.16, "apricot"),
        (0.747, -3.762, "baked"),
        (1.413, -4.961, "terra"),
        (3.43, -5.685, "buff"),
        (3.62, -6.313, "fossil"),
        (3.419, -6.701, "hematite"),
        (3.2, -7.549, "baked"),
        (3.83, -11.24, "bluff"),
        (4.883, -12.56, "terra"),
        (6.642, -13.66, "silt"),
        (8.168, -13.99, "buff"),
        (8.61, -15.10, "baked"),
        (8.26, -15.94, "varnish"),
        (9.702, -19.34, "hematite"),
        (11.64, -21.59, "baked"),
        (14.03, -22.66, "silt"),
        (16.46, -25.23, "terra"),
        (19.8, -27.39, "dust"),
        (24.61, -29.68, "dust"),
    )
    for k, (du, h, mat) in enumerate(profile):
        u = (
            near
            + du
            + rib * (0.743 + sin(k * 0.371) * 0.51)
            + 0.271 * sin(k * 1.371 + d * 0.549)
        )
        z = top + (h / 30.0) * (30.0 + top) + fold + 0.147 * sin(k * 0.921 + d * 0.396)
        point(u, z, mat)
    valley = -31.47 + 0.839 * sin(0.079 * d) + 0.317 * cos(0.358 * d)
    for dx, h, m in (
        (-7.5, 0.631, "dust"),
        (-3.331, 0.438, "sand"),
        (-2.346, 0.127, "wash"),
        (-1.172, -0.179, "wash"),
        (1.494, -0.083, "wash"),
        (2.931, 0.307, "sand"),
        (6.28, 1.176, "dust"),
    ):
        point(slot + dx, valley + h, m)
    # Opposite bedding stack, from scree toe to the summit station.
    profile = (
        (-34.7, -29.141, "dust"),
        (-29.5, -25.628, "silt"),
        (-26.1, -21.741, "baked"),
        (-24.5, -17.167, "hematite"),
        (-24.4, -12.186, "terra"),
        (-23.6, -10.776, "buff"),
        (-22.1, -9.843, "silt"),
        (-20.2, -9.41, "shale"),
        (-20.72, -8.325, "baked"),
        (-20.32, -5.171, "terra"),
        (-19.1, -4.324, "bluff"),
        (-17.7, -3.51, "silt"),
        (-15.36, -0.23, "baked"),
        (-14.76, 0.333, "fossil"),
        (-14.95, 1.691, "buff"),
        (-14.65, 2.671, "terra"),
        (-13.73, 3.892, "baked"),
        (-13.42, 10.369, "bluff"),
        (-12.81, 15.284, "baked"),
        (-12.31, 15.891, "silt"),
        (-9.71, 16.627, "buff"),
        (-8.01, 17.446, "apricot"),
        (-6.34, 18.897, "baked"),
        (-6.08, 19.496, "hematite"),
        (-6.35, 21.762, "varnish"),
        (-6.71, 23.341, "baked"),
        (-6.43, 29.67, "terra"),
        (-5.85, 32.378, "bluff"),
        (-4.39, 34.354, "apricot"),
        (-3.116, 34.663, "silt"),
        (-2.533, 34.936, "fossil"),
        (-2.141, 36.73, "baked"),
        (-2.413, 38.662, "hematite"),
        (-1.883, 40.196, "terra"),
        (-1.18, 42.014, "apricot"),
        (-1.641, 43.142, "bluff"),
        (-1.286, 43.87, "fossil"),
        (-0.243, 44.761, "buff"),
        (0.271, 45.21, "silt"),
        (1.202, RIDGE, "sand"),
    )
    for k, (du, z, mat) in enumerate(profile):
        fade = 1 - ease(32.0, 45.0, z)
        u = (
            far
            + du
            + fade
            * (
                rib * 1.53
                + sin(0.58 * k + 0.319 * d) * 0.914
                + 0.327 * sin(k + d * 0.76)
            )
        )
        h = z + fade * (fold * 2.16 + 0.174 * sin(k * 0.83 + 0.717 * d))
        point(u, h, mat)
    for i in range(1, 9):
        u = far + 1.202 + i * (184.0 - far - 1.202) / 8
        side = ease(12.0, 57.0, abs(d))
        point(
            u,
            RIDGE
            + side
            * (1.16 * sin(u * 0.07 + d * 0.14) + 0.871 * cos(d * 0.137 - u * 0.241)),
            "sand",
        )
    for u in range(188, 387, 6):
        lift = ease(182.0, 232.0, u)
        h = lift * (
            11.7 + 14.3 * sin(0.039 * u + 0.063 * d) + 8.7 * cos(0.047 * u - 0.091 * d)
        )
        h += lift * 2.62 * sin(0.159 * u + 0.126 * d)
        point(u, RIDGE + h, "sand")
    return row


class Canyon:
    """Triangle-accurate foundations, including the wash and opposite shelf."""

    def __init__(self):
        sections = (*range(-376, -147, 6), *range(-147, 157, 2), *range(157, 378, 6))
        rows = [cross_section(d) for d in sections]
        n = len(rows[0])
        self.pts = [p for row in rows for p, _ in row]
        self.groups = defaultdict(list)
        self.norms = []
        all_faces = []
        for i, row in enumerate(rows):
            jlo = max(0, i - 1)
            jhi = min(i + 1, len(rows) - 1)
            for k, (p, m) in enumerate(row):
                across = row[min(k + 1, n - 1)][0] - row[max(0, k - 1)][0]
                along = rows[jhi][k][0] - rows[jlo][k][0]
                self.norms.append(across.cross(along).normalized())
                if k + 1 < n and i + 1 < len(rows):
                    a = i * n + k
                    cells = ((a, a + 1, a + n), (a + 1, a + n + 1, a + n))
                    self.groups[m].extend(cells)
                    all_faces.extend(cells)
        self.cast = BVHTree.FromPolygons(self.pts, all_faces, all_triangles=True)

    def mesh(self, b):
        for key, faces in self.groups.items():
            vertices = list(dict.fromkeys(i for f in faces for i in f))
            lut = {index: k for k, index in enumerate(vertices)}
            b.add(
                [self.pts[i] for i in vertices],
                [tuple(lut[k] for k in f) for f in faces],
                key,
                [self.norms[i] for i in vertices],
            )

    def sample(self, x, y):
        p, n, _, _ = self.cast.ray_cast(v(x, y, 180), -UP, 400.0)
        if p is None:
            raise ValueError(f"Outside the survey {x} {y}")
        return p, n

    def ground(self, x, y):
        return self.sample(x, y)[0]


def annulus(b):
    for layer, (radius, baseline, relief, mat) in enumerate(
        (
            (332.0, 76.0, 31.0, "ridge"),
            (446.0, 103.0, 39.0, "haze"),
            (588.0, 136.0, 46.0, "horizon"),
        )
    ):
        n = 257
        rows = []
        for i in range(n):
            angle = tau * i / n
            a = angle + layer * 2.537
            r = radius + 23.06 * sin(5 * a) + 7.004 * sin(14 * a) + 1.056 * cos(39 * a)
            f = (
                0.686 * sin(4 * a)
                + 0.346 * cos(9 * a)
                + 0.272 * sin(16 * a)
                + 0.081 * sin(34 * a)
                + 0.048 * sin(137 * a)
            )
            h = baseline + relief * f
            rows.append(
                [
                    v(d * cos(angle), d * sin(angle), height)
                    for d, height in (
                        (r * 0.627, -72.0),
                        (r * 0.728, -32.0),
                        (r * 0.768, h * 0.073),
                        (r * 0.861, h * 0.381),
                        (r * 0.938, h * 0.783),
                        (r, h),
                        (r + 42, h * 0.887),
                    )
                ]
            )
        ncols = len(rows[0])
        verts = [p for row in rows for p in row]
        faces = []
        normals = []
        for j, row in enumerate(rows):
            for i, p in enumerate(row):
                rad = row[min(i + 1, ncols - 1)] - row[max(i - 1, 0)]
                walk = rows[(j + 1) % n][i] - rows[j - 1][i]
                normals.append(rad.cross(walk).normalized())
                if i + 1 < ncols:
                    k = j * ncols + i
                    other = ((j + 1) % n) * ncols + i
                    faces.append((k, k + 1, other + 1, other))
        b.add(verts, faces, mat, normals)


def stack(b, seed):
    """Erosion removes softer beds ahead of the resistant, pale capstone."""
    rng = Random(4641 + seed * 79)
    count = 29 if seed % 3 else 37
    phase = rng.random() * tau
    tilt = rng.uniform(-0.041, 0.039)
    bulk = rng.uniform(0.591, 0.793)
    choice = rng.choice(("bluff", "terra", "baked", "silt"))
    tone = rng.choice(("apricot", "fossil", "buff"))
    levels = (
        (-0.828, 1.372, "silt"),
        (-0.016, 1.162, "bluff"),
        (0.068, 1.079, "silt"),
        (0.137, 0.943, "terra"),
        (0.189, 0.864, "baked"),
        (0.270, 0.844, "hematite"),
        (0.312, 0.828, "bluff"),
        (0.347, 0.806, "fossil"),
        (0.365, 0.819, "buff"),
        (0.373, 0.709, "silt"),
        (0.411, 0.658, "baked"),
        (0.59, 0.64, choice),
        (0.663, 0.605, "silt"),
        (0.694, 0.588, "baked"),
        (0.706, 0.596, "apricot"),
        (0.712, 0.557, "silt"),
        (0.743, 0.492, "hematite"),
        (0.891, 0.461, choice),
        (0.929, 0.451, "baked"),
        (0.951, 0.489, tone),
        (0.974, 0.476, "buff"),
        (0.992, 0.421, "silt"),
        (1.0, 0.343, "sand"),
        (1.004, 0.149, "sand"),
    )
    rows = []
    # The different families expose their resistant beds at different heights.
    uplift = (-0.097, 0.143, 0.071, -0.051)[seed % 4]
    lean = rng.uniform(-0.234, 0.279)
    mesa = (0.149, 0.287, -0.061, 0.193)[seed % 4]
    for i, (z, radius, _) in enumerate(levels):
        if z > 0:
            z += uplift * sin(pi * z)
            radius += mesa * ease(0.08, 0.889, z) + 0.043 * sin(phase + 18.0 * z)
        row = []
        for j in range(count):
            angle = tau * j / count
            a = angle + phase
            slot = (
                max(0.0, cos((3 + seed % 5) * a + 0.227 * z)) ** 10 * 0.217
                + max(0.0, sin(11 * a + 0.461 * z)) ** 6 * 0.087
            )
            edge = (
                1
                + 0.123 * sin(3 * a + 0.017 * i)
                + 0.099 * cos(7 * a + 0.043 * i)
                + 0.059 * sin(9 * a)
            )
            radius2 = (radius + z * (bulk - 0.68)) * (edge - slot) + rng.uniform(
                -0.021, 0.021
            )
            u, w = cos(angle), sin(angle)
            x = (1 if u >= 0 else -1.0) * abs(u) ** bulk * radius2
            y = (1 if w >= 0 else -1.0) * abs(w) ** bulk * radius2
            h = (
                z
                + tilt * x
                + sin(2 * a) * 0.012 * radius
                + sin(7 * a + i * 0.06) * 0.0096 * radius
                + rng.uniform(-0.0038, 0.0038)
            )
            row.append(v(x + lean * z, y - 0.149 * z, h))
        rows.append(row)
    for i, (r0, r1) in enumerate(zip(rows, rows[1:])):
        key = levels[i][2]
        if seed % 3 == 1:
            key = {
                "fossil": "bluff",
                "hematite": "terra",
                "sand": "apricot",
                "buff": "silt",
            }.get(key, key)
        elif seed % 3 == 2:
            key = {
                "buff": "terra",
                "bluff": "baked",
                "fossil": "apricot",
                "sand": "silt",
            }.get(key, key)
        pts = r0 + r1
        faces = []
        normals = []
        for j in range(count):
            k = (j + 1) % count
            faces.extend(((j, k, j + count), (j + count, k, k + count)))
        for row_idx, ring in enumerate((r0, r1)):
            for j in range(count):
                tangent = ring[(j + 1) % count] - ring[j - 1]
                slope = r1[j] - r0[j]
                normal = tangent.cross(slope).normalized()
                soft = (
                    rows[min(len(rows) - 1, i + row_idx + 1)][j]
                    - rows[max(0, i + row_idx - 1)][j]
                )
                normals.append(
                    (normal + 0.269 * tangent.cross(soft).normalized()).normalized()
                )
        b.add(pts, faces, key, normals)
    b.add(rows[-1], [tuple(range(count))], "sand")
    b.add(rows[0], [tuple(reversed(range(count)))], "silt")


def outcrop(b, seed):
    rng = Random(328 + seed * 36)
    angle = rng.random() * tau
    slope = rng.uniform(-0.113, 0.104)
    n = 14
    rings = []
    for i, (r, z) in enumerate(
        (
            (0.853, -0.332),
            (1.0, -0.021),
            (0.941, 0.294),
            (0.787, 0.626),
            (0.692, 0.718),
            (0.473, 0.776),
        )
    ):
        row = []
        for j in range(n):
            a = tau * j / n
            phase = angle + a
            rad = r * (
                1.0
                + 0.139 * sin(3 * phase)
                + 0.068 * cos(7 * phase + i * 0.29)
                + rng.uniform(-0.068, 0.068)
            )
            x = (1.0 if cos(a) > 0 else -1.0) * abs(cos(a)) ** 0.683 * rad
            y = (1.0 if sin(a) > 0 else -1.0) * abs(sin(a)) ** 0.766 * rad
            row.append(
                (
                    x + 0.167 * z,
                    y,
                    z + slope * x + 0.106 * y + rng.uniform(-0.047, 0.048),
                )
            )
        rings.append(row)
    for i, key in enumerate(
        (
            "silt",
            "baked",
            "terra" if seed % 2 else "apricot",
            "fossil" if seed % 3 else "bluff",
            "buff",
        )
    ):
        b.stack(rings[i : i + 2], key, caps=False)
    b.add(rings[-1], [tuple(range(n))], "apricot" if seed % 3 else "buff")
    b.add(rings[0], [tuple(reversed(range(n)))], "silt")


def arch(b):
    """An actual opening beneath a double-layer lintel, with separate sandstone abutments."""
    # Closed cross sections in the local YZ plane.
    rings = []
    for i in range(63):
        a = pi * (i / 62.0 - 0.5)
        x = 22.0 * sin(a)
        r = 4.818 + 1.317 * cos(2 * a) + 0.84 * sin(4 * a) + 0.311 * cos(13 * a)
        bottom = -29.6 + 27.1 * cos(a) ** 0.74 + 1.03 * sin(5 * a) + 0.26 * sin(17 * a)
        top = (
            5.634 + 1.751 * sin(a * 2.7) + 0.524 * cos(a * 8.0) + 0.127 * sin(a * 41.0)
        )
        skew = 0.072 * sin(15 * a)
        row = []
        for idx, (dy, weight) in enumerate(
            (
                (-0.674, 0.0),
                (0.645, 0.011),
                (0.883, 0.12),
                (0.924, 0.25),
                (1.041, 0.37),
                (0.974, 0.53),
                (0.962, 0.78),
                (1.091, 0.883),
                (0.941, 0.983),
                (0.624, 1.0),
                (-0.53, 1.0),
                (-0.886, 0.964),
                (-1.026, 0.885),
                (-0.957, 0.737),
                (-0.86, 0.664),
                (-0.943, 0.437),
                (-1.018, 0.283),
                (-0.876, 0.129),
            )
        ):
            y = r * dy + 1.312 * sin(a * 2.2) + 0.133 * sin(27 * a + idx)
            z = bottom + (top - bottom) * weight + skew * y
            row.append(v(x, y, z))
        rings.append(row)
    keys = (
        "varnish",
        "baked",
        "terra",
        "bluff",
        "silt",
        "terra",
        "baked",
        "buff",
        "fossil",
        "apricot",
        "buff",
        "fossil",
        "baked",
        "bluff",
        "silt",
        "terra",
        "baked",
        "hematite",
    )
    for j, key in enumerate(keys):
        verts = []
        normals = []
        faces = []
        k = (j + 1) % len(keys)
        for i, row in enumerate(rings):
            for m in (j, k):
                along = rings[min(i + 1, 62)][m] - rings[max(0, i - 1)][m]
                across = row[k] - row[j]
                normals.append(across.cross(along).normalized())
                verts.append(row[m])
            if i:
                a = (i - 1) * 2
                faces.append((a, a + 1, a + 3, a + 2))
        b.add(verts, faces, key, normals)
    b.add(rings[0], [tuple(reversed(range(len(keys))))], "silt")
    b.add(rings[-1], [tuple(range(len(keys)))], "silt")


def formation(site, p, w, d, h, seed, yaw=0.0):
    return site.instance(
        f"Caliche tower {seed}", xf(p, yaw, (w, d, h)), lambda b: stack(b, seed)
    )


def stone(site, p, r, seed=None):
    rng = site.rand
    seed = rng.randrange(7) if seed is None else seed
    size = (r, r * rng.uniform(0.623, 1.04), r * rng.uniform(0.536, 1.146))
    site.instance(
        f"Pool sandstone {seed}",
        xf(p, rng.random() * tau, size),
        lambda b: outcrop(b, seed),
    )


def formations(site, canyon):
    site.section("The window")
    site.instance("Desert arch", xf(world(82.0, -33.0, 0), YAW), arch)
    rng = site.rand
    for side in (-1, 1):
        for j in range(4):
            q = world(82 + side * (21.34 + j * 2.449), -33.0 + j * 2.144, 0)
            p = canyon.ground(q.x, q.y)
            formation(
                site,
                p,
                9.174 - j * 0.864,
                10.926 - j * 0.437,
                8.48 - p.z - j * 2.04,
                (3 * j + side + 2) % 8,
                YAW + j * 0.261,
            )
    # Large isolated stacks and mesa fragments form the upper and lower horizons.
    site.section("Red beds")
    groups = (
        (-49.187, -6.6, 5.72, 7.36, 8.17),
        (-51.127, 15.0, 6.113, 8.112, 11.38),
        (-47.8, 31.72, 8.66, 6.11, 9.64),
        (12.0, 38.3, 10.5, 6.4, 10.1),
        (-159.0, -23.0, 11.0, 14.0, 21.0),
        (-173.0, -12.0, 10.0, 11.0, 17.54),
        (59.0, -44.12, 12.0, 8.34, 11.07),
        (75.0, -24.0, 14.0, 10.0, 13.75),
        (-64.5, 81.7, 22.0, 19.0, 42.1),
        (-31.0, 97.0, 30.0, 18.0, 46.0),
        (-150.0, 65.0, 16.8, 23.0, 37.0),
        (193.0, -28.0, 23.0, 32.0, 57.0),
        (-104.0, -107.0, 32.0, 24.0, 51.0),
        (108.0, -143.0, 34.0, 20.0, 39.32),
        (41.0, -163.0, 17.0, 31.0, 27.0),
        (-192.0, 24.0, 38.0, 28.0, 64.0),
    )
    for k, (x, y, w, d, h) in enumerate(groups):
        q = canyon.ground(x, y)
        formation(site, q, w, d, h, k % 8, rng.random() * tau)
        if k < 4:
            continue
        for j in range(3):
            angle = j * 2.4 + rng.random() * 0.866
            u = x + w * 0.907 * cos(angle)
            a = y + d * 1.107 * sin(angle)
            loc = canyon.ground(u, a)
            formation(
                site,
                loc,
                w * rng.uniform(0.449, 0.731),
                d * rng.uniform(0.429, 0.758),
                h * rng.uniform(0.418, 0.847),
                (k + j + 3) % 8,
                angle,
            )
    for j in range(43):
        d = rng.uniform(-146.0, 148.0)
        if abs(d) < 17.0 or -44.0 < d < -18.0:
            continue
        u = rng.choice((rng.uniform(37.0, 53.0), rng.uniform(105.0, 135.0)))
        q = world(u, d, 0)
        loc = canyon.ground(q.x, q.y)
        radius = rng.uniform(3.127, 9.51)
        formation(
            site,
            loc,
            radius,
            radius * rng.uniform(0.82, 1.43),
            radius * rng.uniform(1.41, 3.98),
            rng.randrange(8),
            rng.random() * tau,
        )
    for j in range(127):
        d = rng.uniform(-111, 127)
        u = rng.uniform(49.0, 122.0)
        q = world(u, d, 0)
        loc = canyon.ground(q.x, q.y)
        stone(site, loc, rng.uniform(0.23, 2.69))
