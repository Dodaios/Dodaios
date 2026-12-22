"""Planting bands along the viaduct, woodland roads and tidal waterline."""

from math import cos, sin, tau
from random import Random

from mathutils import Matrix

from redwood_blocks import avenue
from redwood_estuary import banks
from redwood_land import shade, v, UP
from redwood_survey import QUARTER, SAMPLES, TIDE, elevation, rail_point
from stations_kit import xf

PALETTE = {
    "Salal shade": (0.017, 0.048, 0.016),
    "Salal": (0.042, 0.101, 0.031),
    "Salal light": (0.092, 0.166, 0.043),
    "Cedar tips": (0.147, 0.206, 0.063),
    "Lichen": (0.186, 0.248, 0.118),
    "Sage": (0.101, 0.158, 0.068),
    "Seed husk": (0.384, 0.294, 0.105),
    "Oat straw": (0.261, 0.249, 0.096),
    "Yarrow": (0.659, 0.527, 0.278),
}


def offset(theta):
    return v(cos(theta), sin(theta))


def scrub(b, seed):
    """Upright salal shoots fork just above a dark basal rosette."""
    r = Random(1981 + seed * 79)
    for j in range(7):
        x = (j - 3) * 0.286 + r.uniform(-0.075, 0.075)
        root = v(x, r.uniform(-0.223, 0.223), -0.23)
        h = r.uniform(0.716, 1.083) - 0.091 * abs(j - 3)
        tip = root + v(x * 0.149, r.uniform(-0.15, 0.151), h)
        b.add(
            [root - v(0.018, 0), root + v(0.018, 0), tip, root + v(0, 0.026)],
            [(0, 1, 2), (1, 3, 2), (3, 0, 2)],
            "slat",
        )
        for i in range(7):
            a = 2.4 * i + 1.93 * j + seed
            d = offset(a)
            p = tip.lerp(root, 0.077 * i)
            q = p + d * r.uniform(0.233, 0.452) + UP * (0.206 - 0.026 * i)
            arc = UP.cross(d) * r.uniform(0.083, 0.175)
            mid = p.lerp(q, 0.484) + UP * 0.127
            mat = r.choice(
                ("Salal", "Salal light", "Cedar tips" if i < 2 else "Salal shade")
            )
            b.add([p, mid - arc, q, mid + arc], [(0, 1, 2), (0, 2, 3)], mat)


def ferns(b, seed):
    """Long, upturned fronds with paired spurs on the outside of each fan."""
    r = Random(22641 + seed * 71)
    for k in range(3):
        root = v((k - 1) * 0.719, r.uniform(-0.19, 0.19), -0.23)
        for i in range(7):
            d = offset(i * 2.4 + k * 0.93 + seed)
            wing = UP.cross(d)
            h = r.uniform(0.579, 0.951) - 0.036 * i
            q = root + d * (0.328 + 0.042 * i) + UP * (h * 0.759)
            mid = root.lerp(q, 0.46) + UP * (h * 0.48)
            edge = wing * r.uniform(0.06, 0.099)
            key = r.choice(
                ("Salal light", "Sage", "Cedar tips", "Lichen" if seed else "Salal")
            )
            b.add(
                (root, mid - edge, mid + UP * 0.074, mid + edge, q),
                ((0, 1, 2), (0, 2, 3), (1, 4, 2), (2, 4, 3)),
                key,
            )
            if i % 2 == 0:
                for s in (-1, 1):
                    p = mid + edge * s * 0.83
                    tip = p + d * 0.127 + edge * s * 1.14
                    b.add(
                        [p - d * 0.048, tip + UP * 0.048, p + d * 0.136],
                        [(0, 1, 2)],
                        key,
                    )


def grass(b, seed):
    """Short meadow clumps and taller stems carrying warm oat panicles."""
    r = Random(6361 + seed * 41)
    for j in range(6):
        base = v((j - 2.5) * 0.341, r.uniform(-0.273, 0.274), -0.23)
        for i in range(6):
            d = offset(i * 2.4 + r.random())
            side = UP.cross(d)
            root = base + d * 0.061
            h = r.uniform(0.358, 0.829)
            length = r.uniform(0.111, 0.432)
            mid = root + UP * (h * 0.714) + d * length * 0.4
            edge = side * r.uniform(0.024, 0.051)
            tip = root + d * length + UP * h
            mat = r.choice(
                ("Salal light", "Sage", "Oat straw" if seed else "Cedar tips", "Lichen")
            )
            b.add(
                [root - edge, root + edge, mid + edge * 0.77, mid - edge * 0.77, tip],
                [(0, 1, 2, 3), (3, 2, 4)],
                mat,
            )
        if j % 2 == seed:
            q = base + UP * r.uniform(0.776, 1.031) + d * 0.154
            b.add(
                [base - side * 0.009, base + side * 0.009, q], [(0, 1, 2)], "Oat straw"
            )
            b.add(
                [
                    q - UP * 0.047,
                    q + side * 0.041,
                    q + UP * 0.118 + side * 0.063,
                    q - side * 0.036,
                ],
                [(0, 1, 2), (0, 2, 3)],
                "Seed husk" if seed else "Yarrow",
            )


class _Bed:
    """Survey the original shoots so both resolutions share roots and tips."""

    def __init__(self, plant, seed):
        self.parts = []
        plant(self, seed)
        points = [p for vertices, _ in self.parts for p in vertices]
        self.bounds = [(min(axis), max(axis)) for axis in zip(*points)]

    def add(self, verts, faces, mat):
        self.parts.append((verts, mat))

    def reach(self, origin, delta):
        # Shorten a lateral leaflet along its vein at the surveyed boundary.
        # Neither the centerline nor the angle of emergence needs to move.
        scale = 1.0
        for p, d, (low, high) in zip(origin, delta, self.bounds):
            if abs(d) > 1e-7:
                scale = min(scale, ((high if d > 0 else low) - p) / d)
        return origin + delta * max(0.0, scale)


def smooth_patch(b, points, faces, material):
    """Blend incident face normals at the vertices of a small patch."""
    normals = [v(0, 0) for _ in points]
    for i, j, k in faces:
        a = points[i]
        n = (points[j] - a).cross(points[k] - a).normalized()
        for index in (i, j, k):
            normals[index] += n
    b.add(points, faces, material, normals)


def _stem(b, ring, tip, material):
    """Keep side normals at the tapered apex, where their sum cancels."""
    normals = [
        (ring[(j + 1) % 3] - p).cross(tip - p).normalized() for j, p in enumerate(ring)
    ]
    rim = [normal + normals[j - 1] for j, normal in enumerate(normals)]
    faces = [(j, (j + 1) % 3, 3 + j) for j in range(3)]
    b.add(ring + [tip] * 3, faces, material, rim + normals)


def _strip(points):
    """Connect successive left/right pairs to a narrow terminal point."""
    last = len(points) - 3
    faces = []
    for i in range(0, last, 2):
        faces.extend(((i, i + 1, i + 2), (i + 2, i + 1, i + 3)))
    faces.append((last, last + 1, last + 2))
    return faces


def scrub_near(b, seed):
    """Leathery oval leaves with a raised midrib, rolled rim and hooked tip."""
    bed = _Bed(scrub, seed)
    r = Random(878 + seed * 91)
    for vertices, material in bed.parts:
        if material == "slat":
            a, c, tip, d = vertices
            _stem(b, [a, c, d], tip, material)
            continue
        p, right, q, left = vertices
        mid = right.lerp(left, 0.5)
        wing = (left - right) * 0.5
        twist = r.uniform(-0.15, 0.15)
        points = [p]
        # Three arched cross-sections share a distinct center vein. Retain
        # the original peak rather than lifting a flat leaf above the bed.
        for end, f, breadth in ((p, 0.61, 0.58), (p, 0, 0.89), (q, 0.59, 0.71)):
            spine = mid.lerp(end, f) + UP * ((mid.z - end.z) * f * (1 - f))
            bank = twist * (0.25 + 0.75 * f)
            for s in (-1, 0, 1):
                fall = wing.length * (abs(s) * 0.21 + s * bank)
                span = wing * (s * breadth * r.uniform(0.93, 1.06)) - UP * fall
                points.append(bed.reach(spine, span))
        points.append(q)
        faces = [(0, 1, 2), (0, 2, 3), (7, 10, 8), (8, 10, 9)]
        for j in (1, 2, 4, 5):
            faces.extend(((j, j + 3, j + 1), (j + 1, j + 3, j + 4)))
        smooth_patch(b, points, faces, material)


def ferns_near(b, seed):
    """Five pairs of tapered, swept pinnae follow a curved central rachis."""
    bed = _Bed(ferns, seed)
    r = Random(4661 + seed * 47)
    for vertices, material in bed.parts:
        if len(vertices) != 5:
            continue  # Lateral spurs are replaced by the full set of leaflets.
        root, right, crest, left, tip = vertices
        wing = (left - right) * 0.5
        points = [root]
        faces = [(0, 1, 2)]
        for t in (0.18, 0.32, 0.46, 0.63, 0.81):
            end = root if t < 0.46 else tip
            f = abs(t - 0.46) / (0.46 if t < 0.46 else 0.54)
            center = crest.lerp(end, f) + UP * ((crest.z - end.z) * f * (1 - f))
            axis = wing * (0.139 - 0.081 * t)
            points.extend((center - axis, center + axis))
        points.append(tip)
        faces.extend((a + 1, d + 1, c + 1) for a, c, d in _strip(points[1:]))
        for n, length in enumerate((0.69, 1.15, 1.43, 1.13, 0.69)):
            for side in (-1, 1):
                a = 1 + 2 * n + int(side > 0)
                c = min(a + 2, 11)
                p, q = points[a], points[c]
                width = wing * (side * length * r.uniform(0.86, 1.07))
                heel = bed.reach(p.lerp(q, 0.16), width * 0.55 - UP * 0.011)
                edge = bed.reach(p.lerp(q, r.uniform(0.79, 0.96)), width - UP * 0.024)
                j = len(points)
                points.extend((heel, edge))
                if side < 0:
                    faces.extend(((a, j, c), (c, j, j + 1)))
                else:
                    faces.extend(((a, c, j), (c, j + 1, j)))
        smooth_patch(b, points, faces, material)


def grass_near(b, seed):
    """Pairs of twisted blades and branched seed spikes on the taller stems."""
    bed = _Bed(grass, seed)
    r = Random(7403 + seed * 123)
    for vertices, material in bed.parts:
        if len(vertices) == 3:
            p, q, tip = vertices
            mid = p.lerp(q, 0.5)
            ring = [p, q, mid + UP.cross(q - p) * 0.41 + UP * 0.021]
            _stem(b, ring, tip, material)
        elif len(vertices) == 4:
            p, side, tip, _ = vertices
            root = p + UP * 0.047
            width = (side - root).normalized()
            along = UP.cross(width)
            points = []
            for j in range(4):
                t = j / 4
                center = root.lerp(tip, t) + UP * (0.054 * t * (1 - t))
                points.extend((center + along * 0.002, center - along * 0.002))
            points.append(tip)
            smooth_patch(b, points, _strip(points), "Oat straw")
            for j in range(7):
                start = points[j]
                drift = width * (0.033 if j % 2 else -0.029) + along * r.uniform(
                    -0.027, 0.027
                )
                finish = bed.reach(start, drift + UP * (0.043 - j * 0.002))
                hub = start.lerp(finish, 0.56)
                side = UP.cross(drift).normalized() * 0.007
                keel = hub + drift * 0.17
                smooth_patch(
                    b,
                    [start, hub - side, keel, hub + side, finish],
                    [(0, 1, 2), (0, 2, 3), (1, 4, 2), (2, 4, 3)],
                    material,
                )
        else:
            p, q, _, _, tip = vertices
            root = p.lerp(q, 0.5)
            edge = (q - p) * 0.5
            for primary in (True, False):
                end = (
                    tip
                    if primary
                    else bed.reach(root, (tip - root) * 0.73 + edge * 2.71)
                )
                twist = r.uniform(-0.88, 0.88)
                points = [q, p] if primary else []
                for t in (0.24, 0.49, 0.73, 0.91) if primary else (0.09, 0.39, 0.73):
                    h = (end.z - root.z) * t * (1 - t)
                    center = root.lerp(end, t) + UP * (0.79 * h)
                    curl = (edge + UP.cross(edge) * (t * twist)) * (1 - t * t)
                    span = curl * (0.71 if primary else 0.37)
                    points.extend((bed.reach(center, span), bed.reach(center, -span)))
                points.append(end)
                smooth_patch(b, points, _strip(points), material)


def placement(x, y, direction, length, width, height):
    """Align the linked bed to the local slope and bury each basal stem."""
    z = elevation(x, y)
    if z < TIDE + 0.234:
        return None
    dx = elevation(x - 0.6, y) - elevation(x + 0.6, y)
    dy = elevation(x, y - 0.6) - elevation(x, y + 0.6)
    normal = v(dx, dy, 1.2).normalized()
    if normal.z < 0.721:
        return None
    across = normal.cross(direction).normalized()
    along = across.cross(normal)
    at = xf(
        (x, y, z), Matrix((along, across, normal)).transposed(), (length, width, height)
    )
    # A bent bank can cut across several survey triangles inside a bed. Skip
    # convex crests where either outer root would stand above the soil.
    for a in (-1.0, 0.0, 1.0):
        for c in (-0.31, 0.31):
            foot = at @ v(a, c, -0.19)
            if foot.z > elevation(foot.x, foot.y):
                return None
    return at


def planting(site, plan):
    r = Random(53781)
    for key, rgb in PALETTE.items():
        site.palette[key] = shade(key, rgb, "leaf", 0.691)

    def put(x, y, along, plant, scale=1.0):
        if abs(x) < 46.9 and abs(y) < 34.71:
            return
        if ((x - 55.94) / 11.64) ** 2 + ((y - 15.43) / 17.22) ** 2 < 1:
            return
        length = r.uniform(0.713, 1.261) * scale
        width = r.uniform(0.743, 1.174) * scale
        height = r.uniform(0.76, 1.437) * scale
        for sign in (-1, 0, 1):
            u = x + sign * length * 0.99 * along.x
            t = y + sign * length * 0.99 * along.y
            if not plan.clear(u, t, 0.803 * width, low=True):
                return
        at = placement(x, y, along, length, width, height)
        if at is None:
            return
        seed = r.randrange(2)
        site.instance(
            f"Ground flora {plant.__name__} {seed}", at, lambda b: plant(b, seed)
        )

    # A broken ribbon of low hedges runs between the support shoes. The station
    # entrances, lift landings and paving use the same setbacks as the trees.
    site.section("Garden beneath the viaduct")
    for j in range(5, SAMPLES, 10):
        plan.reserve(*rail_point(j * 4 * QUARTER / SAMPLES), 0.804)
    for j in range(362):
        distance = j * 4 * QUARTER / 362
        along = (
            v(*rail_point(distance + 0.1)) - v(*rail_point(distance - 0.1))
        ).normalized()
        across = UP.cross(along)
        for band in (-4.37, -2.91, -1.36, 0.538, 2.42, 4.71):
            patch = sin(0.146 * distance + 0.46 * band) + 0.41 * cos(
                0.239 * distance - 0.93 * band
            )
            if r.random() > 0.793 + 0.21 * patch:
                continue
            p = v(*rail_point(distance + r.uniform(-0.71, 0.71))) + across * (
                band + 0.487 * patch + r.uniform(-0.387, 0.341)
            )
            plant = (
                r.choice((ferns, grass, grass))
                if abs(band) > 3
                else r.choice((scrub, scrub, ferns, grass))
            )
            put(p.x, p.y, along, plant, 1.147 + 0.137 * patch)

    site.section("Meadow verges")
    for outer in (False, True):
        for j in range(320):
            p = v(*avenue(j, outer))
            along = (
                v(*avenue(j + 0.5, outer)) - v(*avenue(j - 0.5, outer))
            ).normalized()
            for s in (-1, 1):
                if r.random() > 0.541 + 0.32 * sin(j * 0.158 + s):
                    continue
                q = p + UP.cross(along) * s * (
                    (1.64 if outer else 2.12) + r.uniform(1.16, 2.51)
                )
                put(q.x, q.y, along, r.choice((ferns, grass, grass, scrub)), 0.931)
    for x, y, size in site.trees:
        for i in range(3):
            d = offset(tau * (i + r.uniform(0.1, 0.89)) / 3)
            p = v(x, y) + d * r.uniform(1.08, 1.97) * size
            put(p.x, p.y, UP.cross(d), r.choice((ferns, scrub, ferns)), 1.099)

    site.section("Upper bank thickets")
    for x, y in banks():
        if not (-159 < x < 183 and -202 < y < 166):
            continue
        inland = v(
            elevation(x + 1, y) - elevation(x - 1, y),
            elevation(x, y + 1) - elevation(x, y - 1),
        ).normalized()
        if inland.length < 0.51:
            continue
        along = UP.cross(inland)
        for d in (2.43, 4.64, 6.85, 9.12):
            density = 0.76 if (-122 < x < 127 and -163 < y < -76) else 0.43
            if r.random() > density + 0.26 * sin(0.157 * x + 0.091 * y):
                continue
            q = (
                v(x, y)
                + inland * (d + r.uniform(-0.661, 0.63))
                + along * r.uniform(-0.893, 0.893)
            )
            plant = (
                r.choice((grass, grass, ferns))
                if d < 4
                else r.choice((scrub, ferns, grass, scrub))
            )
            put(q.x, q.y, along, plant, 1.19)
