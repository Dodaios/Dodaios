"""Shared survey, pavement and hillside geometry for the two outdoor campus settings."""

from math import atan2, cos, sin, tau, floor
from random import Random

import bpy
from mathutils import Vector

from stations_kit import Shop, xf
from redwood_survey import SOIL as SOIL, WALK as WALK, elevation, grade


UP = Vector((0.0, 0.0, 1.0))
NORTH = Vector((0, 1, 0))
EAST = Vector((1, 0, 0))
DAY = {
    "cloud": "Sky stone",
    "chalk": "Limestone",
    "dune": "Warm granite",
    "slate": "Basalt",
    "bronze": "Blackened bronze",
    "gold": "Sun brass",
    "wood": "Red cedar",
    "heart": "Heartwood",
    "beam": "Pale fir",
    "glow": "Lantern",
    "glass": "Pavilion glazing",
    "earth": "Fir duff",
    "leaf": "California bay",
    "leaf1": "Manzanita",
    "leaf2": "Sword fern",
    "leaf3": "New frond",
    "grass": "Wild rye",
    "grass1": "Deergrass",
    "flower": "Buckwheat",
    "poppy": "Poppy",
    "water": "Creek",
    "pond": "Still water",
    "turf": "Meadow",
    "slope": "Foothill",
    "haze": "Distant haze",
    "ridge": "Marine layer",
    "stone0": "Granodiorite",
    "stone1": "Serpentine",
    "stone2": "Greywacke",
    "stone3": "Quartzite",
    "stone4": "Basalt cobble",
    "stone5": "Weathered granite",
}
BASE = {
    "ink": ((0.012, 0.011, 0.010), "rubber", 0.68),
    "cloud": ((0.544, 0.532, 0.477), "stone", 0.568),
    "chalk": ((0.667, 0.582, 0.444), "stone", 0.468),
    "dune": ((0.496, 0.425, 0.324), "stone", 0.562),
    "slate": ((0.108, 0.102, 0.091), "stone", 0.623),
    "bronze": ((0.065, 0.056, 0.045), "metal", 0.34, 0.73),
    "gold": ((0.667, 0.368, 0.109), "metal", 0.281, 0.78),
    "wood": ((0.477, 0.224, 0.082), "wood", 0.395),
    "heart": ((0.240, 0.087, 0.031), "wood", 0.381),
    "beam": ((0.654, 0.348, 0.142), "wood", 0.397),
    "glow": ((1.0, 0.582, 0.226), "glow", 0.38, 0, 3.8),
    "glass": ((0.291, 0.401, 0.374), "glass", 0.165, 0.28),
    "earth": ((0.091, 0.054, 0.021), "stone", 0.972),
    "leaf": ((0.024, 0.066, 0.013), "leaf", 0.618),
    "leaf1": ((0.053, 0.124, 0.021), "leaf", 0.524),
    "leaf2": ((0.126, 0.217, 0.024), "leaf", 0.479),
    "leaf3": ((0.215, 0.331, 0.052), "leaf", 0.440),
    "grass": ((0.179, 0.227, 0.072), "leaf", 0.673),
    "grass1": ((0.396, 0.367, 0.115), "leaf", 0.682),
    "flower": ((0.823, 0.702, 0.407), "leaf", 0.788),
    "poppy": ((1.0, 0.223, 0.009), "leaf", 0.732),
    "water": ((0.031, 0.083, 0.086), "water", 0.094, 0.364),
    "pond": ((0.032, 0.073, 0.064), "water", 0.070, 0.377),
    "turf": ((0.116, 0.138, 0.047), "turf", 0.884),
    "slope": ((0.126, 0.165, 0.099), "turf", 0.881),
    "haze": ((0.163, 0.226, 0.199), "turf", 0.918),
    "ridge": ((0.276, 0.335, 0.366), "turf", 0.926),
    "stone0": ((0.346, 0.313, 0.263), "stone", 0.646),
    "stone1": ((0.125, 0.141, 0.129), "stone", 0.682),
    "stone2": ((0.227, 0.214, 0.193), "stone", 0.742),
    "stone3": ((0.427, 0.391, 0.334), "stone", 0.649),
    "stone4": ((0.087, 0.078, 0.073), "stone", 0.683),
    "stone5": ((0.304, 0.253, 0.199), "stone", 0.730),
}


def v(x, y, z=0.0):
    return Vector((x, y, z))


def clamp(x):
    return min(1.0, max(0.0, x))


def ramp(a, b, x):
    f = clamp((x - a) / (b - a))
    return f * f * (3 - 2 * f)


def shade(key, rgb, kind, rough, metal=0.0, glow=0.0, wet=False):
    """Object-space mineral mottling and a separate high-frequency relief layer."""
    name = ("Laguna | " if wet else "Arroyo | ") + DAY.get(key, key)
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(name)
    if wet and kind in ("stone", "wood", "turf", "metal", "paint"):
        rough = max(0.16, rough * 0.65)
        rgb = tuple(c * 0.82 for c in rgb)
    mat.diffuse_color = (*rgb, 0.235 if kind == "glass" else 1.0)
    mat.roughness = rough
    mat.metallic = metal
    mat["cp_kind"] = kind
    mat["cp_glow"] = float(glow)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    wire = mat.node_tree.links.new
    shader = nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*rgb, 1.0)
    shader.inputs["Roughness"].default_value = rough
    shader.inputs["Metallic"].default_value = metal

    def node(t, x, y):
        n = nodes.new("ShaderNode" + t)
        n.location = x, y
        return n

    if glow:
        shader.inputs["Emission Color"].default_value = (*rgb, 1.0)
        shader.inputs["Emission Strength"].default_value = glow
    if kind == "glass":
        shader.inputs["Alpha"].default_value = 0.235
        shader.inputs["Coat Weight"].default_value = 0.39
        return mat
    if kind in ("glow", "rubber", "paint"):
        return mat
    if kind in ("water", "asphalt"):
        shader.inputs["Coat Weight"].default_value = 0.69 if kind == "water" else 0.31
        shader.inputs["Coat Roughness"].default_value = 0.072
        shader.inputs["IOR"].default_value = 1.333 if kind == "water" else 1.55
    # A low frequency cloud modulates the glaze independently of the fine noise.
    values = {
        "water": ((1.0, 0.44, 1.0), 0.491, 12.4, 0.131, 0.089, 0.009),
        "turf": ((1.0, 1.0, 1.0), 0.21, 86.0, 0.514, 0.335, 0.021),
        "leaf": ((1.0, 1.0, 1.0), 6.3, 96.0, 0.22, 0.11, 0.0015),
        "asphalt": ((1.0, 1.0, 1.0), 0.66, 247.0, 0.572, 0.23, 0.0047),
        "stone": ((1.0, 1.0, 1.0), 5.12, 157.0, 0.279, 0.325, 0.0021),
        "wood": ((0.074, 1.0, 1.0), 17.0, 200.0, 0.312, 0.140, 0.0009),
        "metal": ((0.05, 1.0, 1.0), 141.0, 427.0, 0.032, 0.033, 0.000064),
    }
    dim, scale, freq, color, strength, distance = values.get(kind, values["stone"])
    if key in ("slope", "haze", "ridge"):
        color = 0.154 if key == "slope" else 0.052
        strength = 0.038
        if key != "slope":
            shader.inputs["Emission Color"].default_value = (*rgb, 1.0)
            shader.inputs["Emission Strength"].default_value = (
                0.225 if key == "haze" else 0.365
            )
    if key.startswith("stone"):
        color = 0.582
        strength = 0.537
        distance = 0.0089
    if key == "pond":
        strength = 0.032
    if key == "earth":
        color = 0.586
        strength = 0.45
        distance = 0.024
    coord = node("TexCoord", -1250, 155)
    stretch = node("VectorMath", -1050, 155)
    stretch.operation = "MULTIPLY"
    stretch.inputs[1].default_value = dim
    wire(coord.outputs["Object"], stretch.inputs[0])

    def noise(s, y, degree):
        f = node("TexNoise", -815, y)
        f.inputs["Scale"].default_value = s
        f.inputs["Detail"].default_value = degree
        f.inputs["Roughness"].default_value = 0.643
        f.inputs["Distortion"].default_value = 0.18
        wire(stretch.outputs[0], f.inputs["Vector"])
        return f

    cloud = noise(scale, 352, 5.0)
    fine = noise(freq, -136, 2.4)
    colors = node("ValToRGB", -510, 315)
    a, b = colors.color_ramp.elements
    a.position = 0.29
    b.position = 0.69
    a.color = (*(c * (1.0 - color) for c in rgb), 1.0)
    b.color = (*(c * (1.0 + color) for c in rgb), 1.0)
    wire(cloud.outputs[0], colors.inputs[0])
    if key == "turf":
        radius = node("VectorMath", -789, 748)
        radius.operation = "LENGTH"
        wire(coord.outputs["Object"], radius.inputs[0])
        distance_blend = node("MapRange", -546, 752)
        distance_blend.inputs[1].default_value = 92.0
        distance_blend.inputs[2].default_value = 238.0
        distance_blend.inputs[3].default_value = 0.0
        distance_blend.inputs[4].default_value = 0.793
        wire(radius.outputs["Value"], distance_blend.inputs[0])
        mist = node("MixRGB", -186, 453)
        mist.inputs[2].default_value = (0.181, 0.239, 0.21, 1)
        wire(distance_blend.outputs[0], mist.inputs[0])
        wire(colors.outputs[0], mist.inputs[1])
        wire(mist.outputs[0], shader.inputs["Base Color"])
    else:
        wire(colors.outputs[0], shader.inputs["Base Color"])
    bump = node("Bump", -275, -110)
    bump.inputs["Strength"].default_value = strength
    bump.inputs["Distance"].default_value = distance
    wire(fine.outputs[0], bump.inputs["Height"])
    wire(bump.outputs[0], shader.inputs["Normal"])
    if kind == "asphalt" or key.startswith("stone"):
        breakup = node("Bump", -490, -180)
        breakup.inputs["Strength"].default_value = 0.32 if kind == "stone" else 0.062
        breakup.inputs["Distance"].default_value = 0.071 if kind == "stone" else 0.023
        wire(cloud.outputs[0], breakup.inputs["Height"])
        wire(breakup.outputs[0], bump.inputs["Normal"])
    if kind in ("asphalt", "water"):
        wetness = node("ValToRGB", -519, 604)
        a, b = wetness.color_ramp.elements
        a.position = 0.366
        b.position = 0.624
        a.color = (0.066, 0.066, 0.066, 1)
        b.color = (
            (0.391, 0.391, 0.391, 1) if kind == "asphalt" else (0.146, 0.146, 0.146, 1)
        )
        wire(cloud.outputs[0], wetness.inputs[0])
        wire(wetness.outputs[0], shader.inputs["Roughness"])
    return mat


class Site(Shop):
    """New scene-local linked geometry with the same metre conventions as the hall."""

    def __init__(self, wet=False, extra=None):
        self.wet = wet
        self.prototypes = {}
        self.collections = {}
        self.collection = None
        self.palette = {
            key: shade(key, *spec, wet=wet)
            for key, spec in {**BASE, **(extra or {})}.items()
        }
        self.rng = Random(673145 if not wet else 89204)
        self.trees = []

    def section(self, name):
        if name not in self.collections:
            label = "Damp circuit" if self.wet else "Arroyo"
            self.collections[name] = bpy.data.collections.new(label + " | " + name)
            bpy.context.scene.collection.children.link(self.collections[name])
        self.collection = self.collections[name]

    def tree(self, x, y, size):
        z = terrain_at(x, y, self.wet)
        self.anchor(
            f"Tree_{len(self.trees):03}", xf((x, y, z), self.rng.random() * tau, size)
        )
        self.trees.append((x, y, size))


def terrain(x, y, wet):
    if wet:
        from redwood_park import park_grade

        return park_grade(x, y)
    return grade(x, y)


GRID = 4
EXTENT = 252


def terrain_at(x, y, wet=False):
    """Interpolate the very triangles in the assembled site at a tree root."""
    if not wet:
        return elevation(x, y)
    a = floor(x / GRID) * GRID
    b = floor(y / GRID) * GRID
    u = (x - a) / GRID
    t = (y - b) / GRID
    if u + t > 1:
        return (
            (u + t - 1) * terrain(a + GRID, b + GRID, wet)
            + (1 - u) * terrain(a, b + GRID, wet)
            + (1 - t) * terrain(a + GRID, b, wet)
        )
    return (
        (1 - u - t) * terrain(a, b, wet)
        + u * terrain(a + GRID, b, wet)
        + t * terrain(a, b + GRID, wet)
    )


def terrain_mesh(b, wet):
    if not wet:
        from redwood_estuary import land

        return land(b)
    pts = []
    normals = []
    faces = []
    axis = range(-EXTENT, EXTENT + 1, GRID)
    n = len(axis)
    for j, y in enumerate(axis):
        for i, x in enumerate(axis):
            z = terrain(x, y, wet)
            pts.append((x, y, z))
            normals.append(
                (
                    terrain(x - 1, y, wet) - terrain(x + 1, y, wet),
                    terrain(x, y - 1, wet) - terrain(x, y + 1, wet),
                    2.0,
                )
            )
            if i + 1 < n and j + 1 < n:
                k = j * n + i
                faces.extend(((k, k + 1, k + n), (k + 1, k + 1 + n, k + n)))
    b.add(pts, faces, "turf", normals)
    # A layered high ridge prevents an abrupt horizon in eye-level camera angles.
    for layer in (0, 1):
        rings = []
        for i in range(337):
            angle = tau * i / 336
            peak = (
                51
                + layer * 19
                + 8 * cos(5 * angle + layer * 3)
                + 6 * sin(angle * 11 + layer)
                + 2 * sin(29 * angle)
                + 0.81 * cos(81 * angle)
                + 0.38 * sin(133 * angle)
            )
            if wet:
                peak = -19 + (peak + 19) * ramp(-0.744, -0.172, sin(angle))
            rings.append(
                [
                    v(r * cos(angle), r * sin(angle), z)
                    for r, z in (
                        (218 + layer * 71, min(-3.0, peak - 9.5) if wet else -3.0),
                        (244 + layer * 71, peak * 0.54),
                        (293 + layer * 72, peak),
                    )
                ]
            )
        strip(b, rings, "haze" if layer == 0 else "ridge", open_loop=True)


def strip(b, rows, mat, *, open_loop=False, reverse=False, normals=None):
    """Open cross sections with triangles oriented across section then along path."""
    n = len(rows[0])
    end = len(rows)
    faces = []
    for i in range(end - 1 if open_loop else end):
        a = i * n
        c = ((i + 1) % end) * n
        for j in range(n - 1):
            f = (a + j, a + j + 1, c + j + 1, c + j)
            faces.append(f[::-1] if reverse else f)
    b.add(
        [v for row in rows for v in row],
        faces,
        mat,
        None if normals is None else [x for row in normals for x in row],
    )


def closed_curve(points, samples=10):
    """Interpolatory cubic with a continuous first derivative at the seam."""
    path = []
    for i, b in enumerate(points):
        a = points[i - 1]
        c = points[(i + 1) % len(points)]
        d = points[(i + 2) % len(points)]
        for j in range(samples):
            t = j / samples
            path.append(
                0.5
                * (
                    2 * b
                    + (-a + c) * t
                    + (2 * a - 5 * b + 4 * c - d) * t * t
                    + (-a + 3 * b - 3 * c + d) * t * t * t
                )
            )
    return path


def frames(path, loop=True):
    """Output positions, tangents and outward normals along a CCW alignment."""
    out = []
    for k, p in enumerate(path):
        a = path[k - 1] if loop or k else p
        c = path[(k + 1) % len(path)] if loop or k < len(path) - 1 else p
        t = (c - a).normalized()
        out.append((p, t, v(t.y, -t.x).normalized()))
    return out


def heading(t):
    return atan2(t.y, t.x)


def resample(path, n, loop=False):
    pts = path + [path[0]] if loop else path
    lengths = [0.0]
    for p, q in zip(pts, pts[1:]):
        lengths.append(lengths[-1] + (q - p).length)
    seg = 0
    out = []
    for i in range(n if loop else n + 1):
        d = i * lengths[-1] / n
        while seg + 1 < len(lengths) - 1 and d > lengths[seg + 1]:
            seg += 1
        out.append(
            pts[seg].lerp(
                pts[seg + 1], (d - lengths[seg]) / (lengths[seg + 1] - lengths[seg])
            )
        )
    return out
