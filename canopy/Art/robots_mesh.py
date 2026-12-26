"""Solid millimetre-scale parts for Canopy workers. No scene operators or external assets."""

from math import cos, sin, tau, pi, copysign, radians
from functools import lru_cache

import bpy
from mathutils import Matrix, Vector


def material(label, color, roughness, metal=0.0, kind="paint", glow=0.0, coat=0.0):
    """Match the exported linear tint with the hero look-development shader."""
    m = bpy.data.materials.new("Worker | " + label)
    m.diffuse_color = (*color, 1.0)
    m.metallic, m.roughness = metal, roughness
    m["cp_kind"] = kind
    m.use_nodes = True
    p = m.node_tree.nodes.get("Principled BSDF").inputs
    p["Base Color"].default_value = (*color, 1.0)
    p["Metallic"].default_value = metal
    p["Roughness"].default_value = roughness
    p["Coat Weight"].default_value = coat
    p["Coat Roughness"].default_value = 0.17
    if glow:
        p["Emission Color"].default_value = (*color, 1.0)
        p["Emission Strength"].default_value = m["cp_glow"] = glow
    return m


X, Y, Z = Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))
ORIGIN = Vector((0, 0, 0))
UNIT = Matrix.Identity(3)
FRONT = Matrix.Rotation(pi / 2, 3, "X")
RIGHT = Matrix.Rotation(pi / 2, 3, "Y")


def rot(axis, angle):
    return Matrix.Rotation(radians(angle), 3, axis)


def joint(name, parent, pivot, *, head=False):
    """Rest frames are translations only. A head selector is not a motion joint."""
    ob = bpy.data.objects.new(("Badge | " if head else "Worker | ") + name, None)
    ob["cp_head" if head else "cp_joint"] = name
    ob.empty_display_size = 0.012
    ob.parent = parent
    ob.location = Vector(pivot) * 0.001
    bpy.context.collection.objects.link(ob)
    return ob


def signed(v, p):
    return copysign(abs(v) ** p, v)


@lru_cache(maxsize=256)
def section(n, power):
    # Equal angle intervals with cardinal vertices. Squared sections preserve
    # their flats even on the smallest removable panels.
    return tuple(
        (signed(cos(tau * i / n), power), signed(sin(tau * i / n), power))
        for i in range(n)
    )


class Parts:
    """Accumulate the castings, soft parts and fasteners as a single joint mesh."""

    def __init__(self, parent):
        self.parent = parent
        self.pts, self.faces, self.shading, self.indices = [], [], [], []
        self.slots = {}

    def emit(self):
        if not self.faces:
            return
        data = bpy.data.meshes.new(self.parent.name + " | surfaces")
        data.from_pydata(self.pts, [], self.faces)
        for mat in self.slots:
            data.materials.append(mat)
        data.polygons.foreach_set("material_index", self.indices)
        data.update()
        data.set_sharp_from_angle(angle=radians(61))
        # Blender 5 clears per-face flags when deriving sharp edges.
        data.polygons.foreach_set("use_smooth", self.shading)
        data.update()
        obj = bpy.data.objects.new(data.name, data)
        obj.parent = self.parent
        bpy.context.collection.objects.link(obj)
        return obj

    def add(self, pts):
        base = len(self.pts)
        self.pts.extend((v.x * 0.001, v.y * 0.001, v.z * 0.001) for v in pts)
        return list(range(base, len(self.pts)))

    def face(self, mat, verts, smooth=True):
        self.faces.append(verts)
        self.shading.append(smooth)
        self.indices.append(self.slots.setdefault(mat, len(self.slots)))

    def bridge(self, mat, a, b, smooth=True):
        for i in range(len(a)):
            self.face(mat, (a[i - 1], a[i], b[i], b[i - 1]), smooth)

    def skin(self, mat, rings, *, smooth=True, caps=True):
        """Join closed, CCW cross sections. Optionally select finish per section."""
        prev = None
        for i, vs in enumerate(rings):
            ring = self.add(vs)
            finish = mat[max(0, i - 1)] if isinstance(mat, (list, tuple)) else mat
            if prev is None:
                if caps:
                    self.face(finish, ring[::-1], False)
            else:
                self.bridge(finish, prev, ring, smooth)
            prev = ring
        if caps:
            self.face(finish, ring, False)

    def loft(
        self,
        mat,
        levels,
        center=ORIGIN,
        *,
        n=20,
        power=1.0,
        frame=UNIT,
        warp=None,
        smooth=True,
    ):
        """Levels carry z, x-radius, y-radius, optional y-offset and x-offset."""
        center = Vector(center)
        profile = section(n, power)

        def ring(i, level):
            z, rx, ry = level[:3]
            y0, x0 = (level[3:] + (0.0, 0.0))[:2]
            for u, v in profile:
                pt = Vector((u * rx + x0, v * ry + y0, z))
                if warp:
                    pt = warp(pt, u, v, i)
                yield center + frame @ pt

        self.skin(
            mat, (ring(i, level) for i, level in enumerate(levels)), smooth=smooth
        )

    def block(self, mat, center, size, fillet, *, power=0.36, n=12, frame=UNIT):
        a, b, c = (v / 2 for v in size)
        f = min(fillet, 0.85 * min(a, b, c))
        self.loft(
            mat,
            ((-c, a - f, b - f), (-c + f, a, b), (c - f, a, b), (c, a - f, b - f)),
            center,
            n=n,
            power=power,
            frame=frame,
        )

    def spin(self, mat, center, levels, *, frame=UNIT, n=20):
        self.loft(mat, [(z, r, r) for z, r in levels], center, n=n, frame=frame)

    def rod(self, mat, start, end, radius, *, n=12, bevel=0.0):
        a, b = Vector(start), Vector(end)
        v = b - a
        basis = Z.rotation_difference(v.normalized()).to_matrix()
        h, r = v.length, radius
        f = min(bevel, h * 0.49, r * 0.8)
        levels = ((0, r - f), (f, r), (h - f, r), (h, r - f)) if f else ((0, r), (h, r))
        self.spin(mat, a, levels, frame=basis, n=n)

    def ball(self, mat, center, size, *, n=20, rows=10):
        a, b, c = size
        # A tiny circular pole instead of duplicated vertices at the ends.
        self.loft(
            mat,
            [
                (c * sin(t), a * cos(t), b * cos(t))
                for t in (
                    pi * (i / (rows + 0.16) - 0.5)
                    for i in (idx + 0.08 for idx in range(rows + 1))
                )
            ],
            center,
            n=n,
        )

    def tube(self, mat, points, radius, *, n=8, side=X, power=1.0, closed=False):
        """Sweep a filleted section along a pre-sampled path."""
        points = list(map(Vector, points))
        rx, ry = (radius, radius) if isinstance(radius, (int, float)) else radius
        rings = []
        for i, pt in enumerate(points):
            a = points[i - 1] if i or closed else pt
            b = points[(i + 1) % len(points)] if closed or i < len(points) - 1 else pt
            axis = (b - a).normalized()
            across = axis.cross(side)
            if across.length < 0.02:
                across = axis.cross(Y if abs(axis.y) < 0.99 else Z)
            across.normalize()
            along = side if closed else across.cross(axis)
            rings.append(
                [
                    pt + along * (x * rx) + across * (y * ry)
                    for x, y in section(n, power)
                ]
            )
        if not closed:
            self.skin(mat, rings)
            return
        refs = [self.add(r) for r in rings]
        for i, ref in enumerate(refs):
            self.bridge(mat, refs[i - 1], ref)


def curve(a, b, c, d, steps):
    """Cubic rail; use [:-1] to share endpoints with the next segment."""
    a, b, c, d = map(Vector, (a, b, c, d))
    return [
        (1 - t) ** 3 * a + 3 * t * (1 - t) ** 2 * b + 3 * (1 - t) * t * t * c + t**3 * d
        for t in (i / steps for i in range(steps + 1))
    ]
