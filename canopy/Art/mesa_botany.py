"""Mojave plant forms. Each species is built as a small library of linked meshes."""

from math import cos, sin, pi, tau, sqrt
from random import Random

from mesa_base import AXIS, CROSS, LOW, UP, v
from stations_kit import xf, bezier

GOLDEN = pi * (3.0 - sqrt(5.0))


def joshua_crown(b, rng, center, radius, axis):
    rot = UP.rotation_difference(axis.normalized())
    for i in range(126):
        a = i * GOLDEN
        u = 1.0 - 1.669 * (i + 0.54) / 126.0
        bend = sqrt(max(0.0, 1 - u * u))
        radial = rot @ v(cos(a), sin(a))
        across = rot @ v(-sin(a), cos(a))
        direction = (radial * bend + axis * u).normalized()
        length = radius * rng.uniform(0.651, 1.016)
        dry = i > 86
        width = radius * (0.056 if dry else 0.039)
        start = center + direction * (length * 0.051)
        end = (
            center
            + direction * length
            - UP * (0.343 * length if dry else length * 0.052)
        )
        if dry:
            end = center + radial * (length * 0.478) - UP * (length * 1.206)
        middle = center.lerp(end, 0.48) + radial * (length * (0.215 if dry else 0.081))
        crest = middle + UP * (width * 0.476)
        points = (start, middle - across * width, crest, middle + across * width, end)
        key = (
            rng.choice(("thatch", "cambium", "straw"))
            if dry
            else rng.choice(
                ("yucca", "yucca", "olive", "dustgreen", "spine" if i < 32 else "olive")
            )
        )
        b.add(points, [(0, 1, 2), (0, 2, 3), (1, 4, 2), (2, 4, 3)], key)


def joshua(b, seed):
    rng = Random(4640 + seed * 196)
    top = v(
        rng.uniform(-0.347, 0.369), rng.uniform(-0.369, 0.356), rng.uniform(1.59, 2.117)
    )
    trunk = bezier(
        (0, 0, -0.213), (0.134, -0.126, 0.412), (-0.116, 0.132, 1.261), top, 10
    )
    bark = []
    for i, p in enumerate(trunk):
        ring = []
        radius = 0.189 + 0.082 * (1.0 - i / 10.0) ** 2 + 0.03 * sin(i * 0.713)
        for k in range(13):
            a = tau * k / 13.0
            r = radius * rng.uniform(0.877, 1.172)
            ring.append(p + v(r * cos(a), r * sin(a), rng.uniform(-0.032, 0.032)))
        bark.append(ring)
    b.stack(bark, "bark")
    for k in range(11):
        a = k * tau / 11.0
        d = v(cos(a), sin(a))
        length = rng.randrange(5, 9)
        b.tube(
            [p + d * (0.222 - i * 0.0046) for i, p in enumerate(trunk[:length])],
            rng.uniform(0.013, 0.031),
            "cambium",
            n=4,
        )
    for branch in range(5):
        a = branch * GOLDEN + seed * 0.746
        d = v(cos(a), sin(a))
        lateral = UP.cross(d)
        base = trunk[10 - branch]
        high = rng.uniform(1.526, 2.426) if branch else 2.818
        spread = rng.uniform(0.726, 1.605) if branch else 0.379
        node = base + d * spread + UP * (high * 0.733)
        lower = bezier(
            base,
            base + d * (spread * 0.417) + UP * (high * 0.191),
            node - UP * (high * 0.621),
            node,
            6,
        )
        b.tube(lower, 0.144 if not branch else 0.103, "bark", n=8)
        # Set the inner core back from the outer bark's end grain.
        core = lower[3:-1] + [lower[-1].lerp(lower[-2], 0.063)]
        b.tube(core, 0.118 if not branch else 0.096, "cambium", n=8)
        for i in range(7):
            angle = GOLDEN * i
            radial = v(cos(angle), sin(angle))
            center = lower[3 + i % 3]
            width = UP.cross(radial) * 0.071
            b.add(
                (center - width, center + width, center + radial * 0.187 - UP * 0.214),
                [(0, 1, 2)],
                "thatch",
            )
        count = 2 if branch in (0, 1, 2) else 1
        for split in range(count):
            side = split * 2 - 1 if count > 1 else 0
            offset = lateral * side * rng.uniform(0.386, 0.741)
            head = node + UP * high * 0.341 + offset + d * rng.uniform(0.064, 0.285)
            axis = (UP + offset * 0.477 + d * 0.227).normalized()
            upper = bezier(
                node - UP * 0.182,
                node + offset * 0.622 + UP * 0.125,
                head - axis * 0.441,
                head,
                5,
            )
            b.tube(upper, 0.087, "cambium", n=7)
            joshua_crown(b, rng, head, rng.uniform(0.526, 0.698), axis)


def agave(b, seed):
    rng = Random(seed + 23754)
    count = 36
    for i in range(count):
        a = GOLDEN * i
        f = v(cos(a), sin(a))
        s = UP.cross(f)
        k = i / (count - 1)
        radius = (0.032 + 0.754 * k**0.69) * rng.uniform(0.934, 1.061)
        height = (0.809 - 0.433 * k) * rng.uniform(0.944, 1.114)
        bend = 0.44 * k * k
        row = []
        faces = []
        key = (
            rng.choice(("blue", "sage", "blue", "dustgreen", "olive"))
            if seed != 1
            else rng.choice(("olive", "yucca", "dustgreen", "spine"))
        )
        for j in range(7):
            t = j / 6.0
            width = (
                (0.017 + 0.102 * sin(pi * t) ** 0.82)
                * (1.0 - 0.917 * t**3)
                * (0.72 + 0.294 * k)
            )
            mid = f * (radius * t) + UP * (
                height * t * (1.207 - bend * t) - 0.107 * sin(t * pi) + 0.013
            )
            row.extend(
                (
                    mid - s * width + UP * width * 0.286,
                    mid - UP * width * 0.139,
                    mid + s * width + UP * width * 0.286,
                )
            )
            if j:
                p = (j - 1) * 3
                faces.extend(((p, p + 3, p + 4, p + 1), (p + 1, p + 4, p + 5, p + 2)))
        b.add(row, faces, key)
        for side in (-1, 1):
            idx = 0 if side < 0 else 2
            edge = []
            for j in range(7):
                pos = row[3 * j + idx]
                edge.extend((pos, pos + s * side * 0.006 + UP * 0.003))
            b.add(
                edge,
                [(k, k + 1, k + 3, k + 2) for k in range(0, 12, 2)],
                "straw" if seed != 1 else "spine",
            )
        tip = row[-2]
        b.rod(tip, tip + (UP * (1.0 - k) + f * k) * 0.043, 0.0041, "bark", n=4)


def ocotillo(b, seed):
    rng = Random(38173 + seed)
    for i in range(17):
        angle = i * GOLDEN
        f = v(cos(angle), sin(angle))
        d = UP.cross(f)
        height = rng.uniform(1.471, 2.884)
        radial = 0.217 + 0.831 * i / 17
        loose = rng.uniform(-0.332, 0.332)
        top = UP * height + f * radial + d * loose
        points = bezier(
            f * 0.087 - UP * 0.092,
            f * 0.114 + UP * 0.751,
            top - UP * 0.883 + f * 0.092,
            top,
            10,
        )
        b.tube(points, 0.012, "bark" if seed % 2 else "dustgreen", n=5)
        for j, p in enumerate(points[3:]):
            scale = rng.uniform(0.031, 0.088)
            direction = (f + d * ((j % 2) * 2 - 1)).normalized()
            b.add(
                (
                    p,
                    p - direction * scale * 0.41 + UP * 0.076,
                    p + direction * scale + UP * 0.081,
                ),
                [(0, 2, 1)],
                "lime" if j % 2 else "dustgreen",
            )
        stem = (points[-1] - points[-2]).normalized()
        b.rod(top, top + stem * 0.183, 0.013, "scarlet", n=5)
        for j in range(7):
            a = j * GOLDEN
            q = v(cos(a), sin(a))
            u = top + stem * (0.021 * j)
            y = u + q * 0.029 + stem * 0.041
            b.add(
                (u, y - d * 0.014, y + q * 0.042 + UP * 0.036, y + d * 0.014),
                [(0, 1, 2, 3)],
                "scarlet" if j < 5 else "poppy",
            )


def flower(b, center, size, color, n=6):
    for i in range(n):
        angle = tau * i / n
        f = v(cos(angle), sin(angle))
        s = UP.cross(f)
        p = center + f * (size * 0.591) + UP * (size * 0.201)
        b.add(
            (
                center,
                p - s * size * 0.354,
                p + f * size * 0.45 + UP * 0.32 * size,
                p + s * size * 0.354,
            ),
            [(0, 1, 2, 3)],
            color,
        )
    b.cyl(center + UP * size * 0.17, size * 0.254, size * 0.201, "golden", n=6)


def prickly_pear(b, seed):
    rng = Random(215 + seed * 18)
    for i in range(9):
        a = i * GOLDEN
        f = v(cos(a), sin(a))
        side = UP.cross(f)
        p = f * 0.122 - UP * 0.021
        segments = rng.randrange(2, 5)
        for j in range(segments):
            rise = (
                UP + f * (0.93 - j * 0.233) + side * rng.uniform(-0.51, 0.51)
            ).normalized()
            axis = (side - rise * side.dot(rise)).normalized()
            normal = rise.cross(axis)
            length = rng.uniform(0.179, 0.341)
            w = length * 0.264
            rings = []
            for t, scale in (
                (0, 0.194),
                (0.24, 0.817),
                (0.54, 1.0),
                (0.814, 0.844),
                (1.0, 0.254),
            ):
                q = p + rise * (t * length)
                rings.append(
                    [
                        q
                        + axis * (cos(tau * k / 9) * w * scale)
                        + normal * (sin(tau * k / 9) * w * 0.367 * scale)
                        for k in range(9)
                    ]
                )
            b.stack(rings, rng.choice(("sage", "dustgreen", "olive", "yucca")))
            for k in range(8):
                t = 0.264 + 0.486 * (k % 4) / 3.0
                u = (
                    p
                    + rise * (length * t)
                    + normal * w * 0.363
                    + axis * (w * (0.337 if k < 4 else -0.337))
                )
                b.add(
                    (
                        u - rise * 0.004,
                        u + rise * 0.004,
                        u + normal * 0.011 + rise * 0.014,
                    ),
                    [(0, 1, 2)],
                    "straw",
                )
            p = p + rise * (length * 0.912)
            if j == segments - 1:
                for offset in (-0.033, 0.036):
                    flower(
                        b,
                        p + axis * offset + rise * 0.022,
                        0.041,
                        "violet" if seed % 2 else "golden",
                    )


def desert_grass(b, seed):
    rng = Random(1647 + seed * 121)
    for i in range(63):
        a = i * GOLDEN
        f = v(cos(a), sin(a))
        side = UP.cross(f)
        length = rng.uniform(0.316, 0.513)
        spread = rng.uniform(0.078, 0.411)
        root = f * rng.uniform(0.03, 0.111) - UP * 0.014
        tip = root + f * spread + UP * (length - 0.61 * spread)
        mid = (root + tip) * 0.5 + UP * length * 0.339
        w = side * rng.uniform(0.006, 0.019)
        b.add(
            (root - w, root + w, mid + w * 0.79, mid - w * 0.79, tip),
            [(0, 1, 2, 3), (3, 2, 4)],
            rng.choice(("thatch", "straw", "straw", "dustgreen")),
        )
        if i % 12 == 1:
            b.rod(mid, tip + UP * 0.18, 0.003, "straw", n=4)


def creosote(b, seed):
    rng = Random(719 + seed * 872)
    for i in range(17):
        a = i * GOLDEN
        f = v(cos(a), sin(a))
        side = UP.cross(f)
        offset = f * rng.uniform(0.173, 0.649) + UP * rng.uniform(0.363, 0.914)
        arm = bezier(
            f * 0.141 - UP * 0.074,
            UP * 0.171 + f * 0.075,
            offset + side * 0.117 - UP * 0.414,
            offset,
            4,
        )
        b.tube(arm, 0.011, "bark", n=5)
        for j in range(3):
            p = arm[2 + j]
            rise = UP * 0.233 + side * 0.184 * (1 - j) + f * 0.121
            b.rod(p, p + rise, 0.006, "cambium", n=4)
            for k in range(9):
                angle = GOLDEN * k
                d = v(cos(angle), sin(angle))
                across = UP.cross(d)
                q = p + rise * (1 - k * 0.082)
                mid = q + d * 0.047 + UP * 0.044
                b.add(
                    (
                        q,
                        mid - across * 0.028,
                        mid + d * 0.062 - UP * 0.009,
                        mid + across * 0.028,
                    ),
                    [(0, 1, 2), (0, 2, 3)],
                    rng.choice(("olive", "dustgreen", "yucca", "sage")),
                )
            if i % 4 == j and seed:
                flower(b, p + rise, 0.031, "golden" if seed % 2 else "ivory", 5)


def gravel(b, seed):
    rng = Random(8621 + seed)
    for i in range(23):
        x = rng.uniform(-0.861, 0.861)
        y = rng.uniform(-0.437, 0.437)
        size = rng.uniform(0.022, 0.111)
        h = size * rng.uniform(0.361, 0.987)
        with b.at((x, y, -0.021), rng.random() * tau):
            b.lathe(
                (0, 0, 0),
                [(-0.013, size * 0.761), (0.008, size), (h, 0.473 * size)],
                rng.choice(("fossil", "baked", "silt", "shale", "apricot")),
                n=rng.randrange(4, 7),
                oval=0.847,
                smooth=False,
            )


def barrel(b, seed):
    """Pleated chlorophyll ribs and short radial spine clusters on a barrel cactus."""
    rng = Random(7180 + seed)
    flutes = 18 + seed
    phase = rng.random() * tau
    levels = (
        (-0.076, 0.164),
        (0.014, 0.22),
        (0.117, 0.254),
        (0.258, 0.268),
        (0.366, 0.258),
        (0.485, 0.227),
        (0.554, 0.179),
        (0.607, 0.099),
        (0.619, 0.059),
    )
    rings = []
    for j, (z, radius) in enumerate(levels):
        row = []
        for i in range(2 * flutes):
            angle = phase + tau * i / (2 * flutes) + 0.16 * z
            radial = radius * (0.882 if i % 2 else 1.0)
            q = v(cos(angle), sin(angle))
            p = q * radial + UP * z
            row.append(p)
            if not i % 2 and 0 < j < len(levels) - 1:
                across = UP.cross(q)
                for k in (-1, 0, 1):
                    end = (
                        p
                        + q * 0.029
                        + across * (0.041 * k)
                        + UP * (0.037 + (1 - abs(k)) * 0.037)
                    )
                    b.add(
                        (p - across * 0.006, p + across * 0.006, end),
                        [(0, 1, 2)],
                        "straw" if k else "thatch",
                    )
        rings.append(row)
    b.stack(rings, "dustgreen" if seed else "olive")
    for i in range(flutes):
        line = [row[i * 2] for row in rings]
        b.tube(line, 0.005, "yucca", n=4)
    for k in range(5):
        d = v(cos(k * tau / 5.0), sin(k * tau / 5.0))
        flower(b, d * 0.074 + UP * 0.617, 0.051, "scarlet" if seed else "golden")


SPECIES = {
    "Joshua": (joshua, 4),
    "Barrel": (barrel, 2),
    "Agave": (agave, 3),
    "Ocotillo": (ocotillo, 2),
    "Beavertail": (prickly_pear, 2),
    "Needlegrass": (desert_grass, 3),
    "Creosote": (creosote, 3),
    "Alluvium": (gravel, 4),
}


def plant(site, kind, p, size=1.0, seed=None):
    fn, count = SPECIES[kind]
    key = site.rand.randrange(count) if seed is None else seed % count
    site.instance(
        f"{kind} {key}", xf(p, site.rand.random() * tau, size), lambda b: fn(b, key)
    )


def scatter(site, canyon, walk, road):
    """Plant by exposure and grade, keeping the decks, stairs and road clear."""
    import bpy
    from mathutils.bvhtree import BVHTree
    from mathutils.kdtree import KDTree
    from mesa_canyon import stone
    from mesa_base import world

    site.section("Mojave flora")
    bpy.context.view_layer.update()
    props = []
    faces = []
    ignore = {"Canyon stratigraphy", "Basin and Range", "Suspension span"}
    for collection in site.collections.values():
        for obj in collection.objects:
            if obj.type != "MESH" or obj.name in ignore or obj.parent:
                continue
            offset = len(props)
            props.extend(obj.matrix_world @ q.co for q in obj.data.vertices)
            faces.extend(
                tuple(offset + k for k in f.vertices) for f in obj.data.polygons
            )
    blocked = BVHTree.FromPolygons(props, faces)

    def distances(path):
        tree = KDTree(len(path))
        for i, (p, t, n) in enumerate(path):
            tree.insert(p, i)
        tree.balance()
        return tree

    foot = LOW + AXIS * -13.71
    landing = v(foot.x * AXIS.x + foot.y * AXIS.y, foot.x * CROSS.x + foot.y * CROSS.y)
    path_distance = distances(walk)
    road_distance = distances(road)
    rng = site.rand
    diameters = {
        "Barrel": 0.307,
        "Joshua": 1.163,
        "Agave": 0.682,
        "Beavertail": 0.471,
        "Ocotillo": 0.712,
        "Creosote": 0.543,
        "Needlegrass": 0.353,
        "Stone": 0.864,
        "Alluvium": 0.321,
    }
    roots = {}

    def put(key, x, y, scale):
        radius = diameters[key] * scale
        px = max(0.0, abs(x) - 27.41)
        py = max(0.0, abs(y) - 15.42)
        shoulder = 8.424 + (1.49 * radius if key == "Joshua" else 0.61 * radius)
        if px * px + py * py < shoulder * shoulder:
            return False
        xy = v(x, y)
        if (
            path_distance.find(xy)[2] < 1.173 + radius * 0.862
            or road_distance.find(xy)[2] < 5.34 + radius
        ):
            return False
        if abs(x) < 4.03 + radius and -50.0 < y < -21.0:
            return False
        # The door threshold with its flares, and the drive to the solar gate.
        if abs(x) < 5.95 + radius and -28.8 < y < -23.6:
            return False
        if -106.0 < x < -76.8 + radius and -28.6 - radius < y < -20.0:
            return False
        if abs(v(x, y).dot(AXIS) - landing.x) < 3.5 + radius and (
            abs(v(x, y).dot(CROSS) - landing.y) < 3.2 + radius
        ):
            return False
        if (
            -100.89 - radius < x < -62.08 + radius
            and -21.76 - radius < y < 19.321 + radius
        ):
            return False
        if key == "Joshua" and y < -22 and abs(x) < 42.0:
            return False
        p, n = canyon.sample(x, y)
        if n.z < (0.471 if key == "Stone" else 0.748):
            return False
        if key != "Alluvium":
            a, b = int(x // 2), int(y // 2)
            for i in range(a - 1, a + 2):
                for j in range(b - 1, b + 2):
                    for ox, oy, r in roots.get((i, j), ()):
                        if (ox - x) ** 2 + (oy - y) ** 2 < (0.753 * (r + radius)) ** 2:
                            return False
        for offset in (
            (0, 0),
            (radius * 0.821, 0),
            (-radius * 0.821, 0),
            (0, radius * 0.821),
            (0, -radius * 0.821),
        ):
            origin = p + v(*offset, 0.012)
            hit, _, _, _ = blocked.ray_cast(origin, UP, 45.0)
            if hit is not None:
                return False
        if key != "Alluvium":
            roots.setdefault((int(x // 2), int(y // 2)), []).append((x, y, radius))
        if key == "Stone":
            stone(site, p, scale)
        else:
            plant(site, key, p, scale)
        return True

    # Distinct stands frame long east-west views while leaving the central entry open.
    for x, y, size in (
        (-42.0, -18.0, 1.142),
        (-42.82, 5.87, 1.22),
        (41.311, 4.92, 1.21),
        (42.113, 13.87, 1.12),
        (33.7, 28.239, 1.12),
        (-24.6, 30.912, 1.308),
        (-9.613, 30.053, 1.174),
        (21.714, 29.3, 1.116),
        (-31.172, -29.091, 1.067),
        (9.851, -25.271, 0.617),
        (-10.116, -25.341, 0.691),
    ):
        put("Joshua", x, y, size)
    # Species-rich planted band parallel to the office glazing.
    for i, (p, t, n) in enumerate(walk):
        for s in (-1, 1):
            q = p + n * s * rng.uniform(1.634, 2.214) + t * rng.uniform(-0.234, 0.216)
            key = rng.choice(
                (
                    "Agave",
                    "Agave",
                    "Stone",
                    "Beavertail",
                    "Needlegrass",
                    "Creosote",
                    "Needlegrass",
                    "Ocotillo" if i % 2 else "Agave",
                )
            )
            size = (
                rng.uniform(0.518, 1.058)
                if key != "Stone"
                else rng.uniform(0.194, 0.716)
            )
            put(key, q.x, q.y, size)
            q += t * 0.363
            if i % 2 == 0:
                put("Alluvium", q.x, q.y, rng.uniform(0.442, 0.897))
            if s == 1 and i % 3 == 0:
                q += n * rng.uniform(0.736, 1.377)
                put(
                    rng.choice(("Stone", "Agave", "Creosote")),
                    q.x,
                    q.y,
                    rng.uniform(0.721, 1.246),
                )
    for j, (p, t, n) in enumerate(walk[::4]):
        q = p + n * (1.526 if j % 2 else -1.571) + t * 0.389
        put("Barrel", q.x, q.y, rng.uniform(0.581, 1.128))
    # The wash has a denser belt of perennial vegetation where water collects.
    for _ in range(291):
        x = rng.uniform(-46.0, 46.0)
        y = rng.uniform(-47.0, -28.0)
        key = rng.choice(
            ("Stone", "Stone", "Creosote", "Needlegrass", "Alluvium", "Beavertail")
        )
        put(key, x, y, rng.uniform(0.513, 1.516))
    # Scattered alluvial fans, the desert-road verges and the crest.
    for i in range(664):
        x = rng.uniform(-144.0, 156.0)
        y = rng.uniform(-114.0, 141.0)
        if i % 14 == 1:
            put("Joshua", x, y, rng.uniform(0.727, 1.537))
        else:
            key = rng.choice(
                ("Stone", "Creosote", "Needlegrass", "Creosote", "Stone", "Ocotillo")
            )
            put(key, x, y, rng.uniform(0.879, 2.361))
    for k in range(251):
        q = world(rng.uniform(21.0, 148.0), rng.uniform(-91.0, 83.0), 0)
        put(
            rng.choice(("Stone", "Stone", "Creosote", "Needlegrass", "Alluvium")),
            q.x,
            q.y,
            rng.uniform(0.641, 1.841),
        )
    for p, t, n in road[::3]:
        q = p + n * rng.choice((-1, 1)) * rng.uniform(6.142, 10.981)
        put(
            rng.choice(("Creosote", "Ocotillo", "Needlegrass", "Stone")),
            q.x,
            q.y,
            rng.uniform(0.718, 1.591),
        )
    for k in range(101):
        q = world(rng.uniform(148.0, 184.0), rng.uniform(-13.0, 36.0), 0)
        put(
            rng.choice(
                ("Stone", "Joshua", "Creosote", "Agave", "Alluvium", "Needlegrass")
            ),
            q.x,
            q.y,
            rng.uniform(0.614, 1.172),
        )
