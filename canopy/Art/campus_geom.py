"""Small metre-based architectural modelling vocabulary for the Canopy pavilion."""

from __future__ import annotations

from collections import defaultdict
from math import cos, pi, sin, tau

import bpy
from mathutils import Vector

from campus_finish import FIBRE, shade

UP = Vector((0, 0, 1))
X = Vector((1, 0, 0))
Y = Vector((0, 1, 0))


def p(x, y, z=0.0):
    return Vector((x, y, z))


def flat_right(t):
    return p(t.y, -t.x).normalized()


def arc(center, r, a, b, steps):
    return [
        center + p(cos(q), sin(q)) * r
        for q in (a + (b - a) * k / steps for k in range(steps + 1))
    ]


def rounded(w, d, r=0, steps=3):
    """CCW section, starting on the left end of its south face."""
    a, b = 0.5 * w, 0.5 * d
    r = min(a - 0.00005, b - 0.00005, r)
    if r <= 0:
        return [(-a, -b), (a, -b), (a, b), (-a, b)]
    corners = (
        (-a + r, -b + r, -pi),
        (a - r, -b + r, -0.5 * pi),
        (a - r, b - r, 0),
        (-a + r, b - r, 0.5 * pi),
    )
    return [
        (x + r * cos(t), y + r * sin(t))
        for x, y, start in corners
        for t in (start + (pi / 2) * k / steps for k in range(steps + 1))
    ]


def circle(r, n=12):
    return [(r * cos(tau * i / n), r * sin(tau * i / n)) for i in range(n)]


def offset_path(points, distance=0, lift=0, loop=False):
    """Mitered planar offset. A positive offset is on the right when walking."""
    out = []
    for i, v in enumerate(points):
        a = flat_right(v - points[i - 1]) if i or loop else None
        b = (
            flat_right(points[(i + 1) % len(points)] - v)
            if i + 1 < len(points) or loop
            else None
        )
        if a is None:
            r = b
        elif b is None:
            r = a
        else:
            r = (a + b) / max(0.25, 1 + a.dot(b))
        out.append(v + r * distance + UP * lift)
    return out


def bez(a, b, c, d, n=16):
    return [
        a * (1 - t) ** 3
        + b * (3 * t * (1 - t) ** 2)
        + c * (3 * t * t * (1 - t))
        + d * t**3
        for t in (i / n for i in range(n + 1))
    ]


def chain(*curves):
    return list(curves[0]) + [v for segment in curves[1:] for v in segment[1:]]


def samples(points, count):
    """Return count evenly spaced intervals with both original endpoints."""
    lengths = [0.0]
    for a, b in zip(points, points[1:]):
        lengths.append(lengths[-1] + (b - a).length)
    result = [points[0]]
    j = 0
    for i in range(1, count):
        s = lengths[-1] * i / count
        while lengths[j + 1] < s:
            j += 1
        result.append(
            points[j].lerp(
                points[j + 1], (s - lengths[j]) / (lengths[j + 1] - lengths[j])
            )
        )
    return result + [points[-1]]


def ringskin(mesh, rings, loop=False, smooth=False, reverse=False, open_profile=False):
    """Join aligned rings. By default orient station faces along travel x section."""
    vertices, faces, smoothing = mesh
    start, n, k = len(vertices), len(rings[0]), len(rings)
    vertices.extend(tuple(v) for ring in rings for v in ring)
    for i in range(k if loop else k - 1):
        a = start + i * n
        b = start + (i + 1) % k * n
        for j in range(n - 1 if open_profile else n):
            h = (j + 1) % n
            face = (a + j, b + j, b + h, a + h)
            if smooth:
                smoothing.append(len(faces))
            faces.append(face[::-1] if reverse else face)
    if not loop and not open_profile:
        low = tuple(range(start, start + n))
        high = tuple(range(start + (k - 1) * n, start + k * n))
        faces.extend((low[::-1], high) if reverse else (low, high[::-1]))


def material(label, rgb, kind="paint", rough=0.48, metal=0, alpha=1.0, glow=0.0):
    """Share the physical swatch with the runtime geometry exporter."""
    m = bpy.data.materials.new("Pavilion | " + label)
    m.diffuse_color = (*rgb, alpha)
    m.roughness, m.metallic = rough, metal
    m["cp_kind"] = kind
    m.use_nodes = True
    nodes = m.node_tree.nodes
    surface = nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = (*rgb, 1)
    surface.inputs["Roughness"].default_value = rough
    surface.inputs["Metallic"].default_value = metal
    if glow:
        m["cp_glow"] = float(glow)
        surface.inputs["Emission Color"].default_value = (*rgb, 1)
        surface.inputs["Emission Strength"].default_value = glow
    if alpha < 1:
        # Transparent architectural film without a second, coincident glass face.
        m.surface_render_method = "BLENDED"
        mix = nodes.new("ShaderNodeMixShader")
        clear = nodes.new("ShaderNodeBsdfTransparent")
        geom = nodes.new("ShaderNodeNewGeometry")
        dot = nodes.new("ShaderNodeVectorMath")
        dot.operation = "DOT_PRODUCT"
        absolute = nodes.new("ShaderNodeMath")
        absolute.operation = "ABSOLUTE"
        tint = nodes.new("ShaderNodeMath")
        tint.operation = "MULTIPLY_ADD"
        tint.inputs[1].default_value = -0.23
        tint.inputs[2].default_value = alpha * 0.68 + 0.23
        links = m.node_tree.links
        links.new(geom.outputs["Normal"], dot.inputs[0])
        links.new(geom.outputs["Incoming"], dot.inputs[1])
        links.new(dot.outputs["Value"], absolute.inputs[0])
        links.new(absolute.outputs[0], tint.inputs[0])
        links.new(tint.outputs[0], mix.inputs[0])
        links.new(clear.outputs[0], mix.inputs[1])
        links.new(surface.outputs[0], mix.inputs[2])
        links.new(mix.outputs[0], nodes.get("Material Output").inputs[0])
    shade(m, kind, surface, rgb)
    return m


class Studio:
    """Collect mesh batches by architectural assembly and physical finish."""

    def __init__(self):
        self.data = defaultdict(lambda: ([], [], []))
        self.palette = {}
        self.fibres = defaultdict(dict)
        self.group = "Pavilion"

    def finish(self, key, rgb, kind="paint", rough=0.48, metal=0, alpha=1.0, glow=0.0):
        self.palette[key] = material(key, rgb, kind, rough, metal, alpha, glow)

    def mesh(self, m):
        return self.data[(self.group, m)]

    def orient(self, m, rings, u, v, t):
        """Store local saw-cut coordinates independently of instance position."""
        if m not in self.palette or self.palette[m]["cp_kind"] != "wood":
            return
        coords = self.fibres[self.group, m]
        index = len(self.mesh(m)[0]) - len(rings) * len(rings[0])
        seed = (index % 193) * 0.331
        for ring in rings:
            for q in ring:
                coords[index] = (q.dot(u) + seed, q.dot(v), q.dot(t))
                index += 1

    def emit(self):
        for (family, key), (verts, faces, smoothing) in self.data.items():
            name = "CP " + family + " - " + key
            mesh = bpy.data.meshes.new(name)
            mesh.from_pydata(verts, [], faces)
            if smoothing:
                flags = [False] * len(faces)
                for i in smoothing:
                    flags[i] = True
                mesh.polygons.foreach_set("use_smooth", flags)
            if self.palette[key]["cp_kind"] == "wood":
                ids = self.fibres[family, key]
                attr = mesh.attributes.new(FIBRE, "FLOAT_VECTOR", "POINT")
                attr.data.foreach_set(
                    "vector", [n for i, q in enumerate(verts) for n in ids.get(i, q)]
                )
            mesh.materials.append(self.palette[key])
            mesh.update()
            obj = bpy.data.objects.new(name, mesh)
            bpy.context.collection.objects.link(obj)
        self.data.clear()
        self.fibres.clear()

    def polygon(self, vs, m):
        verts, faces, _ = self.mesh(m)
        start = len(verts)
        verts.extend(tuple(v) for v in vs)
        faces.append(tuple(range(start, start + len(vs))))

    def solid(self, bottom, top, m, smooth=False):
        ringskin(self.mesh(m), [bottom, top], smooth=smooth, reverse=True)

    def prism(self, outline, height, m, smooth=False):
        self.solid(outline, [v + UP * height for v in outline], m, smooth)

    def box(self, at, w, d, h, m, yaw=0.0, r=0.0, bevel=0.0, steps=3):
        a = p(cos(yaw), sin(yaw))
        b = p(-sin(yaw), cos(yaw))
        lip = min(w * 0.35, d * 0.35, h * 0.35, bevel)
        rings = []
        for dz, inset in (
            [(-h / 2, lip), (-h / 2 + lip, 0), (h / 2 - lip, 0), (h / 2, lip)]
            if lip > 0
            else [(-h / 2, 0), (h / 2, 0)]
        ):
            n = max(0.0001, r - inset) if r else 0
            edges = rounded(w - 2 * inset, d - 2 * inset, n, steps)
            rings.append([at + a * x + b * y + UP * dz for x, y in edges])
        ringskin(self.mesh(m), rings, reverse=True)
        axes = (a, b, UP) if h >= max(w, d) else (b, UP, a) if w >= d else (a, UP, b)
        self.orient(m, rings, *axes)

    def rod(self, a, b, radius, m, n=10, r2=None, smooth=True):
        t = (b - a).normalized()
        u = flat_right(t) if abs(t.z) < 0.999 else t.cross(Y).normalized()
        v = u.cross(t)
        rings = [
            [q + x * u + y * v for x, y in circle(r, n)]
            for q, r in ((a, radius), (b, radius if r2 is None else r2))
        ]
        ringskin(self.mesh(m), rings, smooth=smooth)
        self.orient(m, rings, *((u, v, t) if (b - a).length > radius else (v, t, u)))

    def disc(self, at, r, height, m, n=24, r2=None):
        self.rod(at - UP * (height * 0.5), at + UP * (height * 0.5), r, m, n, r2)

    def beam(self, a, b, w, h, m, bevel=0.0, endcut=0.0):
        t = (b - a).normalized()
        u = flat_right(t) if abs(t.z) < 0.999 else t.cross(Y).normalized()
        v = u.cross(t)
        shape = rounded(w, h, bevel, 1)
        rings = [
            [q + x * u + y * v for x, y in shape]
            for q in (a + t * endcut, b - t * endcut)
        ]
        ringskin(self.mesh(m), rings)
        self.orient(m, rings, u, v, t)

    def sweep(
        self,
        path,
        shape,
        m,
        dx=0.0,
        dz=0.0,
        loop=False,
        smooth=False,
        open_profile=False,
    ):
        sides = offset_path(path, 1.0, loop=loop)
        rings = [
            [v + (s - v) * (u + dx) + UP * (w + dz) for u, w in shape]
            for v, s in zip(path, sides)
        ]
        ringskin(
            self.mesh(m), rings, loop=loop, smooth=smooth, open_profile=open_profile
        )
        if not loop and m in self.palette and self.palette[m]["cp_kind"] == "wood":
            coords = self.fibres[self.group, m]
            index = len(self.mesh(m)[0]) - len(path) * len(shape)
            distance = (index % 193) * 0.331
            for i, base in enumerate(path):
                if i:
                    distance += (base - path[i - 1]).length
                for u, v in shape:
                    coords[index] = (u + dx, v + dz, distance)
                    index += 1

    def band(self, path, w, h, m, dx=0.0, dz=0.0, bevel=0.0, loop=False):
        self.sweep(path, rounded(w, h, bevel, 1), m, dx, dz, loop)

    def film(self, path, z1, z2, m, loop=False):
        rings = [[q + UP * z1, q + UP * z2] for q in path]
        ringskin(self.mesh(m), rings, loop=loop, open_profile=True)
