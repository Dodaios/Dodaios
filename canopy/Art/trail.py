"""Close-range woodland geometry for the public footpaths and railway.

The district continues to own all placement, growth variation and shadows.
Near meshes follow the same seeded forks as their distant counterparts.
Only one level at a time is attached to each root.
"""

from functools import partial
from random import Random

import bpy

from redwood_canopy import NEEDLES, fir, maple, tone
from redwood_land import BASE, UP, shade
from redwood_quarters import CIVIC
from redwood_understory import PALETTE, ferns_near, grass_near, scrub_near
from stations_kit import Parts, xf


def blade(b, p, q, width, lift, mat, broad):
    """Continuous curled lamina, with a folded midrib and softer edge normals."""
    direction = (q - p).normalized()
    normal = direction.cross(width).normalized()
    if normal.z < 0:
        normal.negate()
        width = -width
    side = normal.cross(direction)
    if broad:
        low = p.lerp(q, 0.271) + normal * (lift * 0.49)
        mid = p.lerp(q, 0.497) + normal * lift
        high = p.lerp(q, 0.744) + normal * (lift * 0.79)
        verts = (
            p,
            low - width * 0.873,
            mid - width,
            high - width * 0.621,
            q,
            high + width * 0.744,
            mid + width * 0.961,
            low + width * 0.651,
            mid + normal * (lift * 0.173),
        )
        faces = [(i, (i + 1) % 8, 8) for i in range(8)]
        normals = [
            normal - direction * 0.32,
            normal - side * 0.47 - direction * 0.17,
            normal - side * 0.42,
            normal - side * 0.39 + direction * 0.21,
            normal + direction * 0.47,
            normal + side * 0.46 + direction * 0.19,
            normal + side * 0.44,
            normal + side * 0.38 - direction * 0.23,
            normal,
        ]
    else:
        mid = p.lerp(q, 0.438) + normal * lift
        verts = (
            p,
            mid - width,
            mid + normal * (lift * 0.37),
            mid + width + (q - p) * 0.081,
            q,
        )
        faces = [(0, 1, 2), (0, 2, 3), (1, 4, 2), (2, 4, 3)]
        normals = (
            normal - direction * 0.31,
            normal - side * 0.567,
            normal,
            normal + side * 0.54,
            normal + direction * 0.37,
        )
    b.add(verts, faces, mat, normals)
    return (verts[8], 0.497) if broad else (verts[2], 0.438)


class Branches:
    """Replace each distant folded spray by individual shoots on the same axis."""

    def __init__(self, variant, broad):
        self.r = Random(8789 + 1913 * variant + 419 * int(broad))
        self.broad = broad

    def __call__(self, b, p, q, wing, rise, hue):
        r = self.r
        axis = q - p
        w = wing.length
        side = axis.normalized().cross(wing).normalized().cross(axis.normalized())
        hub, joint = blade(
            b,
            p,
            q,
            side * w * (0.328 if self.broad else 0.226),
            rise * 0.44,
            tone(hue),
            self.broad,
        )
        # Leaves are staggered along the rib. The outward pair keeps the old
        # edge while the distal buds taper and turn towards the light.
        for j in range(6):
            sign = 1 if j % 2 else -1
            base = (0.096, 0.275, 0.499)[j // 2] + r.uniform(-0.027, 0.027)
            t = (0.445, 0.554, 0.768)[j // 2] + r.uniform(-0.036, 0.041)
            reach = (0.606, 1.0, 0.557)[j // 2]
            attach = (
                p.lerp(hub, base / joint)
                if base < joint
                else hub.lerp(q, (base - joint) / (1.0 - joint))
            )
            end = (
                p
                + axis * t
                + wing * (reach * sign)
                + UP * (rise * r.uniform(-0.417, 0.948))
            )
            width = UP.cross(end - attach).normalized()
            width *= min((end - attach).length * 0.284, w * r.uniform(0.223, 0.368))
            width += UP * (width.length * r.uniform(-0.51, 0.527))
            blade(
                b,
                attach,
                end,
                width,
                width.length * r.uniform(0.217, 0.443),
                tone(hue + r.choice((-1, 0, 0, 0, 1)) + int(j == 5)),
                self.broad,
            )


def tree(b, seed, kind):
    """The bark and every primary branch stay in place across level changes."""
    broad = kind != "fir"
    method = (
        partial(maple, j=seed, close=kind == "walk") if broad else partial(fir, j=seed)
    )
    far = Parts()
    method(far)
    method(b, sprayer=Branches(seed, broad))
    # Bound only leaf vertices, leaving all woody structure and roots intact.
    # Preserve the extrema the engine uses to choose the level per instance.
    ids = {
        ix
        for face, mat in zip(b.faces, b.ids)
        if mat != b.slot["fir bark"]
        for ix in face
    }
    for axis in range(3):
        for bound in (min, max):
            target = bound(p[axis] for p in far.pos)
            if bound(p[axis] for p in b.pos) == target:
                continue
            index = bound(ids, key=lambda i: b.pos[i][axis])
            deviation = b.pos[index][axis] - target
            if abs(deviation) < 1e-6:
                continue
            # Ease in a small correction around one extremity. No flattening
            # of the other branches and no shift to the tree's centre line.
            limit = b.pos[index][axis]
            for i in ids:
                weight = max(
                    0.0,
                    1.0 - abs(limit - b.pos[i][axis]) / (3.0 * abs(deviation) + 0.1),
                )
                if weight:
                    b.pos[i][axis] -= deviation * weight**2


def generators():
    from bank_growth import carpet_near, small_tree_near, thicket_near

    lookup = {}
    for family, count, kind in (
        ("Douglas fir", 8, "fir"),
        ("Bay maple walk", 8, "walk"),
        ("Bay maple slope", 4, "slope"),
    ):
        for i in range(count):
            lookup[f"{family} {i}"] = partial(tree, seed=i, kind=kind)
    for family, count, method in (
        ("Bay sapling", 3, small_tree_near),
        ("Groundcover", 4, carpet_near),
        ("Wild bramble", 4, thicket_near),
        ("Ground flora scrub", 2, scrub_near),
        ("Ground flora grass", 2, grass_near),
        ("Ground flora ferns", 2, ferns_near),
    ):
        for i in range(count):
            lookup[f"{family} {i}"] = partial(method, seed=i)
    return lookup


def palette():
    colors = {
        key: shade(key, *BASE[key])
        for key in ("heart", "leaf", "leaf1", "leaf2", "leaf3", "grass", "grass1")
    }
    colors["slat"] = shade("slat", *CIVIC["slat"])
    for key, rgb in PALETTE.items():
        colors[key] = shade(key, rgb, "leaf", 0.691)
    for i, rgb in enumerate(NEEDLES):
        colors[tone(i)] = shade(f"Coast fir {i}", rgb, "leaf", 0.781)
    colors["fir bark"] = shade("Hemlock trunk", (0.099, 0.045, 0.021), "bark", 0.914)
    return colors


def mesh(name, make, colors):
    b = Parts()
    make(b)
    return b.mesh(name, colors)


def build():
    colors = palette()
    for i, (name, make) in enumerate(generators().items()):
        obj = bpy.data.objects.new(name, mesh(name, make, colors))
        bpy.context.scene.collection.objects.link(obj)
        obj.matrix_world = xf(((i % 8) * 16.0, (i // 8) * 16.0, 0.0))
