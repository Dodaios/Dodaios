"""Shared metre-scale mesh primitives for the hand-directed planting assemblies."""

from __future__ import annotations

from math import cos, sin, tau

import bpy
from mathutils import Vector


def p(x=0.0, y=0.0, z=0.0):
    return Vector((x, y, z))


Z = p(0, 0, 1)
X = p(1, 0, 0)
Y = p(0, 1, 0)


def radial(a):
    return p(cos(a), sin(a))


def curve(a, b, c, d, steps):
    return [
        a * (1 - t) ** 3
        + b * (3 * t * (1 - t) ** 2)
        + c * (3 * t * t * (1 - t))
        + d * t**3
        for t in (i / steps for i in range(steps + 1))
    ]


def sample(line, u):
    q = max(0.0, min(1.0, u)) * (len(line) - 1)
    i = min(len(line) - 2, int(q))
    return line[i].lerp(line[i + 1], q - i)


def right(t):
    return t.cross(Z if abs(t.z) < 0.93 else Y).normalized()


def frame(line, i, u):
    axis = (line[min(i + 1, len(line) - 1)] - line[max(0, i - 1)]).normalized()
    if u is None or abs(u.dot(axis)) > 0.989:
        u = right(axis)
    else:
        u = (u - axis.dot(u) * axis).normalized()
    return u, axis.cross(u)


# Linear reflectances. Colors are intentionally organized from shaded to sunlit.
SEQUOIA = (
    (0.037, 0.014, 0.007),
    (0.072, 0.023, 0.011),
    (0.112, 0.044, 0.020),
    (0.165, 0.062, 0.032),
    (0.224, 0.088, 0.044),
    (0.284, 0.117, 0.059),
    (0.336, 0.163, 0.082),
)
NEEDLES = (
    (0.012, 0.028, 0.006),
    (0.023, 0.055, 0.012),
    (0.041, 0.084, 0.016),
    (0.078, 0.132, 0.025),
    (0.131, 0.186, 0.039),
    (0.185, 0.237, 0.054),
    (0.269, 0.315, 0.074),
)
CORK = (
    (0.045, 0.034, 0.022),
    (0.076, 0.056, 0.033),
    (0.124, 0.087, 0.048),
    (0.177, 0.133, 0.081),
    (0.263, 0.211, 0.143),
    (0.333, 0.282, 0.187),
    (0.417, 0.364, 0.26),
)
OLIVE = (
    (0.053, 0.071, 0.036),
    (0.098, 0.123, 0.062),
    (0.147, 0.183, 0.09),
    (0.209, 0.249, 0.127),
    (0.282, 0.317, 0.186),
    (0.359, 0.389, 0.24),
    (0.462, 0.483, 0.315),
    (0.573, 0.554, 0.386),
)
FERN = (
    (0.013, 0.039, 0.006),
    (0.031, 0.077, 0.009),
    (0.056, 0.118, 0.016),
    (0.086, 0.181, 0.02),
    (0.138, 0.234, 0.031),
    (0.221, 0.307, 0.045),
    (0.313, 0.37, 0.075),
    (0.429, 0.466, 0.103),
)
MOSS = (
    (0.024, 0.042, 0.006),
    (0.047, 0.075, 0.009),
    (0.066, 0.099, 0.011),
    (0.097, 0.131, 0.021),
    (0.142, 0.186, 0.029),
    (0.183, 0.232, 0.038),
    (0.245, 0.296, 0.056),
    (0.312, 0.347, 0.078),
)
SEDGE = (
    (0.037, 0.061, 0.012),
    (0.065, 0.092, 0.017),
    (0.105, 0.142, 0.025),
    (0.157, 0.2, 0.04),
    (0.224, 0.26, 0.061),
    (0.314, 0.337, 0.095),
    (0.454, 0.412, 0.153),
    (0.557, 0.421, 0.169),
)
GRANITE = (
    (0.066, 0.061, 0.048),
    (0.094, 0.091, 0.077),
    (0.128, 0.124, 0.105),
    (0.167, 0.162, 0.146),
    (0.226, 0.21, 0.181),
    (0.27, 0.243, 0.21),
    (0.31, 0.28, 0.237),
    (0.39, 0.362, 0.322),
)
PETAL = (
    (0.398, 0.216, 0.042),
    (0.731, 0.389, 0.053),
    (0.876, 0.625, 0.18),
    (0.911, 0.796, 0.47),
    (0.819, 0.815, 0.698),
    (0.731, 0.68, 0.562),
)


class Swatches:
    def __init__(self):
        self.items = {}

    def add(self, name, kind, tones, rough=0.78):
        palette = []
        for i, rgb in enumerate(tones):
            obj = bpy.data.materials.new(f"Canopy flora | {name} {i + 1}")
            obj.diffuse_color = (*rgb, 1.0)
            obj.metallic = 0.0
            obj.roughness = rough
            obj["cp_kind"] = kind
            obj.use_nodes = True
            bsdf = obj.node_tree.nodes.get("Principled BSDF")
            bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
            bsdf.inputs["Roughness"].default_value = rough
            if kind == "leaf":
                bsdf.inputs["Sheen Weight"].default_value = 0.069
                bsdf.inputs["Specular IOR Level"].default_value = 0.26
            palette.append(obj)
        self.items[name] = palette

    def timber(self):
        self.add("Redwood bark", "bark", SEQUOIA, 0.874)
        self.add("Redwood sprays", "leaf", NEEDLES, 0.686)
        return self

    def garden(self):
        self.timber()
        self.add("Olive bark", "bark", CORK, 0.852)
        self.add("Olive leaves", "leaf", OLIVE, 0.57)
        self.add("Sword fern", "leaf", FERN, 0.653)
        self.add("Feather moss", "leaf", MOSS, 0.885)
        self.add("Sedge", "leaf", SEDGE, 0.676)
        self.add("Fieldstone", "stone", GRANITE, 0.82)
        self.add("Wildflower", "leaf", PETAL, 0.631)
        self.add(
            "Duff",
            "bark",
            ((0.041, 0.019, 0.008), (0.063, 0.031, 0.011), (0.084, 0.046, 0.017)),
            0.955,
        )
        return self


class Mesh:
    """One indexed mesh per planting assembly, with per-face material assignments."""

    def __init__(self, swatches):
        self.palette = swatches.items
        self.slots = []
        self.colors = {}
        self.v = []
        self.f = []
        self.m = []
        self.s = []

    def tones(self, name):
        if name not in self.colors:
            base = len(self.slots)
            self.slots.extend(self.palette[name])
            self.colors[name] = tuple(range(base, len(self.slots)))
        return self.colors[name]

    def face(self, ids, mat, smooth=False):
        self.f.append(ids)
        self.m.append(mat)
        self.s.append(smooth)

    def push(self, xyz):
        index = len(self.v)
        self.v.extend(tuple(q) for q in xyz)
        return index

    def loft(self, rings, mat, smooth=True, caps=True):
        n = len(rings[0])
        base = len(self.v)
        for ring in rings:
            self.push(ring)
        fixed = isinstance(mat, int)
        for i in range(len(rings) - 1):
            start = base + i * n
            for j in range(n):
                a = start + j
                b = start + (j + 1) % n
                self.face((a, b, b + n, a + n), mat if fixed else mat(i, j), smooth)
        if caps:
            self.face(tuple(range(base, base + n))[::-1], mat if fixed else mat(0, 0))
            top = base + n * (len(rings) - 1)
            self.face(
                tuple(range(top, top + n)), mat if fixed else mat(len(rings) - 2, 0)
            )

    def tube(self, line, radii, mat, n=6, smooth=True, caps=True):
        rings = []
        u = None
        plane = [(cos(i * tau / n), sin(i * tau / n)) for i in range(n)]
        for i, q in enumerate(line):
            u, v = frame(line, i, u)
            r = radii[i]
            rings.append([q + u * (ax * r) + v * (ay * r) for ax, ay in plane])
        self.loft(rings, mat, smooth, caps)

    def leaf(self, base, span, across, lift, tone, split=None):
        """Four triangles around a raised midrib, allowing a distinct underside edge."""
        if span.cross(across).z < 0:
            across = -across
        middle = base + span * 0.454
        tip = base + span
        idx = self.push((base, middle - across, middle + lift, middle + across, tip))
        a, b, c, d, e = range(idx, idx + 5)
        other = tone if split is None else split
        self.face((a, b, c), tone)
        self.face((b, e, c), tone)
        self.face((a, c, d), other)
        self.face((c, e, d), other)

    def emit(self, name):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.v, [], self.f)
        for mat in self.slots:
            mesh.materials.append(mat)
        mesh.polygons.foreach_set("material_index", self.m)
        mesh.polygons.foreach_set("use_smooth", self.s)
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.collection.objects.link(obj)
        return obj


def flakes(mesh, rng, rings, palette, offset, density=1):
    """Raised scales aligned to irregular bark strips, rooted into the tube."""
    n = len(rings[0])
    for i, (base, top) in enumerate(zip(rings, rings[1:])):
        for j in range(n):
            a, b, c, d = base[j], base[(j + 1) % n], top[j], top[(j + 1) % n]
            normal = (b - a).cross(c - a).normalized()
            if (b - a).length < 0.011 or (c - a).length < 0.025:
                continue

            def point(u, v):
                return a.lerp(b, u).lerp(c.lerp(d, u), v)

            for _ in range(density):
                if rng.random() < 0.19:
                    continue
                u = rng.uniform(0.19, 0.807)
                width = rng.uniform(0.061, 0.211)
                h = rng.uniform(0.186, 0.771)
                lo = rng.uniform(0.037, 0.957 - h)
                foot = point(u, lo) - normal * 0.001
                peak = point(u + rng.uniform(-0.135, 0.135), lo + h) - normal * 0.001
                center = point(u, lo + h * 0.47) + normal * offset * rng.uniform(
                    0.523, 1.14
                )
                left = point(u - width, lo + h * 0.49) + normal * offset * 0.246
                right = point(u + width, lo + h * 0.41) + normal * offset * 0.315
                ix = mesh.push((foot, right, center, left, peak))
                shade = rng.choice((1, 2, 2, 3, 3, 3, 4, 4))
                mesh.face((ix, ix + 1, ix + 2), palette[shade])
                mesh.face((ix + 1, ix + 4, ix + 2), palette[max(0, shade - 1)])
                mesh.face((ix + 2, ix + 4, ix + 3), palette[min(6, shade + 1)])
                mesh.face((ix, ix + 2, ix + 3), palette[shade])
