"""Small mesh construction kit for Canopy millwork and shop machinery.

All measurements are in metres. Repeated assemblies share evaluated mesh data.
Profiles are authored directly, including fillets, to keep export deterministic.
"""

from contextlib import contextmanager
from math import cos, sin, pi, tau, radians
from functools import lru_cache

import bpy
from mathutils import Matrix, Vector, Euler

IDENTITY = Matrix.Identity(4)
X, Y, Z = Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))
RX = (pi / 2, 0, 0)
RY = (0, pi / 2, 0)
RYN = (0, -pi / 2, 0)
RXN = (-pi / 2, 0, 0)
RZ = (0, 0, pi / 2)
ORIGIN = (0, 0, 0)


def xf(p=ORIGIN, rot=None, scale=None):
    if rot is None:
        m = Matrix.Translation(p)
    else:
        if isinstance(rot, (int, float)):
            m = Matrix.Rotation(rot, 4, "Z")
        elif isinstance(rot, Matrix):
            m = rot.to_4x4()
        else:
            m = Euler(rot).to_matrix().to_4x4()
        m.translation = Vector(p)
    if scale is not None:
        if isinstance(scale, (int, float)):
            scale = (scale,) * 3
        m = m @ Matrix.Diagonal((*scale, 1.0))
    return m


def rz(deg):
    return radians(deg)


@lru_cache(maxsize=64)
def circle(n):
    return tuple((cos(i * tau / n), sin(i * tau / n)) for i in range(n))


@lru_cache(maxsize=64)
def corners(n):
    return tuple(
        (ix, iy, cos(pi * 0.5 * (corner + i / n)), sin(pi * 0.5 * (corner + i / n)))
        for corner, (ix, iy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1)))
        for i in range(n + 1)
    )


@lru_cache(maxsize=64)
def edge_steps(n):
    return tuple(
        (s, cos(a), sin(a))
        for s in (-1, 1)
        for i in range(n + 1)
        for a in ((pi * 0.5 * (i / n - (1 if s < 0 else 0))),)
    )


def bezier(a, b, c, d, n=8):
    a, b, c, d = map(Vector, (a, b, c, d))
    return [
        a * (1 - t) ** 3 + b * 3 * t * (1 - t) ** 2 + c * 3 * t**2 * (1 - t) + d * t**3
        for i in range(n + 1)
        for t in (i / n,)
    ]


def arc(center, e1, e2, a1=0, a2=pi / 2, n=8):
    center, e1, e2 = map(Vector, (center, e1, e2))
    return [
        center + e1 * cos(a) + e2 * sin(a)
        for i in range(n + 1)
        for a in (a1 + (a2 - a1) * i / n,)
    ]


class Shop:
    """Scene instance table, ensuring procedural assets remain linked on export."""

    def __init__(self):
        self.palette = palette()
        self.prototypes = {}
        self.collections = {}
        self.collection = None

    def section(self, name):
        if name not in self.collections:
            self.collections[name] = bpy.data.collections.new("Workshop | " + name)
            bpy.context.scene.collection.children.link(self.collections[name])
        self.collection = self.collections[name]

    def instance(self, name, matrix, factory, *, key=None):
        k = key or name
        if k not in self.prototypes:
            parts = Parts()
            factory(parts)
            self.prototypes[k] = parts.mesh(k, self.palette)
        obj = bpy.data.objects.new(name, self.prototypes[k])
        self.collection.objects.link(obj)
        obj.matrix_world = matrix
        return obj

    def anchor(self, name, matrix, width=None, height=None, **attributes):
        obj = bpy.data.objects.new(name, None)
        self.collection.objects.link(obj)
        obj.matrix_world = matrix
        obj.empty_display_type = "PLAIN_AXES"
        obj.empty_display_size = 0.12
        if width is not None:
            obj["cp_width"] = float(width)
        if height is not None:
            obj["cp_height"] = float(height)
        for k, v in attributes.items():
            obj["cp_" + k] = v
        return obj


class Parts:
    """Accumulate a pre-bevelled multi-material mesh in object-local space."""

    def __init__(self):
        self.pos, self.normals, self.faces, self.slot, self.ids = [], [], [], {}, []
        self.frame = IDENTITY

    @contextmanager
    def at(self, p=ORIGIN, rot=None, scale=None):
        parent = self.frame
        self.frame = parent @ xf(p, rot, scale)
        try:
            yield
        finally:
            self.frame = parent

    def add(self, verts, faces, mat, normals=None):
        offset = len(self.pos)
        m = self.frame
        self.pos.extend(m @ Vector(v) for v in verts)
        if normals is None:
            self.normals.extend([(0.0, 0.0, 0.0)] * len(verts))
        else:
            nmat = m.to_3x3().inverted().transposed()
            self.normals.extend((nmat @ Vector(n)).normalized() for n in normals)
        index = self.slot.setdefault(mat, len(self.slot))
        self.faces.extend(tuple(offset + i for i in f) for f in faces)
        self.ids.extend([index] * len(faces))

    def stack(self, rings, mat, normals=None, caps=True):
        n = len(rings[0])
        last = n * (len(rings) - 1)
        faces = [
            (j + i, j + (i + 1) % n, j + (i + 1) % n + n, j + i + n)
            for j in range(0, last, n)
            for i in range(n)
        ]
        if caps:
            faces.extend((tuple(reversed(range(n))), tuple(range(last, last + n))))
        self.add(
            [p for ring in rings for p in ring],
            faces,
            mat,
            None if normals is None else [v for ring in normals for v in ring],
        )

    def box(self, p, size, mat, r=0, b=0, *, rot=None, n=3, roll=1):
        """Rounded XY rectangle with a separate bevel on the top and bottom lips."""
        x, y, z = (s * 0.5 for s in size)
        if min(x, y, z) <= 0:
            raise ValueError(f"Bad size {mat} {p} {size}")
        with self.at(p, rot):
            if r <= 0 and b <= 0:
                self.stack(
                    [[(x, y, h), (-x, y, h), (-x, -y, h), (x, -y, h)] for h in (-z, z)],
                    mat,
                )
                return
            r = min(x * 0.996, y * 0.996, max(r, b * 1.05))
            b = min(b, z * 0.96, r * 0.98)
            profile = corners(n)
            if b == 0:
                self.stack(
                    [
                        [
                            (ix * (x - r) + u * r, iy * (y - r) + v * r, h)
                            for ix, iy, u, v in profile
                        ]
                        for h in (-z, z)
                    ],
                    mat,
                )
                return
            rings, normals = [], []
            for s, cs, sn in edge_steps(roll):
                radius = r - b * (1 - cs)
                h = s * (z - b) + b * sn
                rings.append(
                    [
                        (ix * (x - r) + u * radius, iy * (y - r) + v * radius, h)
                        for ix, iy, u, v in profile
                    ]
                )
                normals.append([(u * cs, v * cs, sn) for _, _, u, v in profile])
            self.stack(rings, mat, normals)

    def panel(self, p, size, mat, r=0, b=0, **opts):
        """Vertical panel with the fillet in the XZ plane."""
        self.box(p, (size[0], size[2], size[1]), mat, r, b, rot=RX, **opts)

    def lathe(
        self, p, profile, mat, *, n=20, rot=None, oval=1.0, smooth=True, caps=True
    ):
        """Cross section runs from bottom to top as (height, radius)."""
        with self.at(p, rot):
            rings = [
                [(r * x, r * y * oval, z) for x, y in circle(n)] for z, r in profile
            ]
            normals = None
            if smooth:
                normals = []
                for i, (z, r) in enumerate(profile):
                    if i == 0 and caps:
                        normals.append([(0, 0, -1)] * n)
                    elif i == len(profile) - 1 and caps:
                        normals.append([(0, 0, 1)] * n)
                    else:
                        z1, r1 = profile[max(i - 1, 0)]
                        z2, r2 = profile[min(i + 1, len(profile) - 1)]
                        normals.append(
                            [
                                ((z2 - z1) * x, (z2 - z1) * y / oval, r1 - r2)
                                for x, y in circle(n)
                            ]
                        )
            self.stack(rings, mat, normals, caps)

    def cyl(self, p, r, h, mat, *, n=16, b=0, rot=None, oval=1.0):
        s = h * 0.5
        b = min(s * 0.995, r * 0.6, b)
        section = (
            [(-s, r - b), (-s + b, r), (s - b, r), (s, r - b)]
            if b
            else [(-s, r), (s, r)]
        )
        self.lathe(p, section, mat, n=n, rot=rot, oval=oval, smooth=b > 0)

    def rod(self, a, b, r, mat, *, n=12, lip=0.0):
        a, b = Vector(a), Vector(b)
        delta = b - a
        self.cyl(
            (a + b) * 0.5,
            r,
            delta.length,
            mat,
            n=n,
            b=lip,
            rot=Z.rotation_difference(delta.normalized()).to_matrix(),
        )

    def beam(self, a, b, w, d, mat, *, r=0, bv=0, n=2):
        a, b = Vector(a), Vector(b)
        delta = b - a
        self.box(
            (a + b) * 0.5,
            (w, d, delta.length),
            mat,
            r,
            bv,
            n=n,
            rot=Z.rotation_difference(delta.normalized()).to_matrix(),
        )

    def tube(self, points, r, mat, *, n=8):
        pts = [Vector(p) for p in points]
        previous = None
        rings, normals = [], []
        for i, p in enumerate(pts):
            t = (pts[min(i + 1, len(pts) - 1)] - pts[max(i - 1, 0)]).normalized()
            a = (
                t.orthogonal() if previous is None else previous - t * t.dot(previous)
            ).normalized()
            b = t.cross(a)
            previous = a
            norm = [a * x + b * y for x, y in circle(n)]
            rings.append([p + v * r for v in norm])
            normals.append(norm)
        self.stack(rings, mat, normals)

    def socket(self, p, r, mat="alloy", rot=None, n=12):
        """Socket-head bolt with a recessed dark hex."""
        with self.at(p, rot):
            self.cyl((0, 0, 0), r, r * 0.50, mat, b=r * 0.13, n=n)
            self.cyl((0, 0, r * 0.26), r * 0.47, r * 0.055, "ink", n=6)

    def mesh(self, name, palette):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.pos, [], self.faces)
        for key in self.slot:
            mesh.materials.append(palette[key])
        mesh.polygons.foreach_set("material_index", self.ids)
        # Preserve true flat faces alongside rounded contours.
        smooth = [self.normals[face[0]] != (0.0, 0.0, 0.0) for face in self.faces]
        mesh.polygons.foreach_set("use_smooth", smooth)
        mesh.update()
        mesh.normals_split_custom_set_from_vertices(self.normals)
        return mesh


# PBR factors and colours use linear values for both Blender and runtime.
MATERIALS = {
    #                             RGB                    metal rough  category
    "oak": ("White oak", (0.590, 0.322, 0.132), 0.0, 0.39, "wood"),
    "honey": ("Golden oak", (0.462, 0.224, 0.082), 0.0, 0.36, "wood"),
    "edge": ("Birch edge", (0.724, 0.453, 0.235), 0.0, 0.40, "wood"),
    "walnut": ("Walnut", (0.180, 0.080, 0.032), 0.0, 0.41, "wood"),
    "bronze": ("Bronze", (0.077, 0.062, 0.047), 0.67, 0.30, "metal"),
    "brass": ("Brushed brass", (0.605, 0.335, 0.106), 0.86, 0.30, "metal"),
    "alloy": ("Satin alloy", (0.551, 0.538, 0.498), 0.88, 0.25, "metal"),
    "steel": ("Tool steel", (0.295, 0.301, 0.296), 0.86, 0.31, "metal"),
    "chrome": ("Polished steel", (0.706, 0.724, 0.713), 0.96, 0.14, "metal"),
    "titan": ("Titanium", (0.462, 0.424, 0.353), 0.78, 0.32, "metal"),
    "dark": ("Black oxide", (0.032, 0.034, 0.036), 0.64, 0.27, "metal"),
    "black": ("Graphite", (0.019, 0.020, 0.023), 0.12, 0.35, "paint"),
    "ink": ("Carbon", (0.006, 0.008, 0.010), 0.0, 0.37, "rubber"),
    "rubber": ("Soft grip", (0.024, 0.022, 0.021), 0.0, 0.65, "rubber"),
    "gray": ("Warm graphite", (0.095, 0.091, 0.087), 0.03, 0.42, "paint"),
    "ivory": ("Ivory", (0.831, 0.767, 0.661), 0.04, 0.29, "paint"),
    "moss": ("Fir felt", (0.116, 0.151, 0.059), 0.0, 0.86, "cloth"),
    "fern": ("Olive felt", (0.185, 0.209, 0.081), 0.0, 0.88, "cloth"),
    "saddle": ("Cognac leather", (0.335, 0.106, 0.039), 0.0, 0.52, "cloth"),
    "slate": ("Woven charcoal", (0.053, 0.052, 0.044), 0.0, 0.78, "cloth"),
    "linen": ("Hemp canvas", (0.377, 0.288, 0.192), 0.0, 0.86, "cloth"),
    "clay": ("Unglazed clay", (0.511, 0.163, 0.072), 0.0, 0.77, "stone"),
    "pots": ("Speckled stone", (0.646, 0.582, 0.463), 0.0, 0.55, "stone"),
    "earth": ("Soil", (0.033, 0.018, 0.012), 0.0, 0.94, "stone"),
    "leaf0": ("Forest", (0.030, 0.085, 0.014), 0.0, 0.42, "leaf"),
    "leaf1": ("Ficus", (0.077, 0.176, 0.024), 0.0, 0.37, "leaf"),
    "leaf2": ("Young growth", (0.176, 0.291, 0.051), 0.0, 0.43, "leaf"),
    "leaf3": ("Spring green", (0.292, 0.389, 0.072), 0.0, 0.40, "leaf"),
    "sheet": ("Cotton paper", (0.874, 0.843, 0.778), 0.0, 0.56, "paint"),
    "kraft": ("Kraft board", (0.498, 0.351, 0.193), 0.0, 0.85, "paint"),
    "glass": ("Safety glass", (0.619, 0.719, 0.745), 0.0, 0.07, "glass"),
    "display": ("LCD glass", (0.010, 0.017, 0.024), 0.15, 0.23, "paint"),
    "ocean": ("Ink blue", (0.027, 0.061, 0.092), 0.07, 0.34, "paint"),
    "orange": ("Signal orange", (0.912, 0.195, 0.024), 0.12, 0.31, "paint"),
    "red": ("Vermilion", (0.648, 0.030, 0.013), 0.08, 0.33, "paint"),
    "yellow": ("Process yellow", (0.946, 0.547, 0.020), 0.03, 0.37, "paint"),
    "blue": ("Process cyan", (0.021, 0.278, 0.476), 0.04, 0.35, "paint"),
    "pink": ("Process magenta", (0.595, 0.039, 0.159), 0.04, 0.35, "paint"),
    "warm": ("Task light", (1.0, 0.608, 0.288), 0.0, 0.30, "glow", 3.4),
    "ready": ("Ready", (0.206, 0.965, 0.298), 0.0, 0.32, "glow", 2.2),
    "heat": ("Hot end", (1.0, 0.252, 0.035), 0.0, 0.24, "glow", 5.0),
    "ice": ("Ice", (0.177, 0.601, 0.980), 0.0, 0.35, "glow", 1.45),
    "text": ("Display white", (0.712, 0.798, 0.844), 0.0, 0.35, "glow", 0.74),
    "amber": ("Display amber", (1.0, 0.445, 0.087), 0.0, 0.35, "glow", 0.84),
    "teal": ("Display mint", (0.139, 0.648, 0.564), 0.0, 0.35, "glow", 0.78),
    "violet": ("Display orchid", (0.564, 0.380, 0.876), 0.0, 0.35, "glow", 0.71),
}


def palette():
    result = {}
    for key, (title, rgb, metal, roughness, kind, *emission) in MATERIALS.items():
        name = "Canopy atelier | " + title
        existing = bpy.data.materials.get(name)
        if existing:
            result[key] = existing
            continue
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        mat.diffuse_color = (*rgb, 0.135 if kind == "glass" else 1.0)
        mat.metallic = metal
        mat.roughness = roughness
        mat["cp_kind"] = kind
        mat["cp_glow"] = emission[0] if emission else 0.0
        nodes = mat.node_tree.nodes
        link = mat.node_tree.links.new

        def node(t, x, y=0):
            obj = nodes.new("ShaderNode" + t)
            obj.location = x, y
            return obj

        main = nodes.get("Principled BSDF")
        main.inputs["Base Color"].default_value = (*rgb, 1)
        main.inputs["Metallic"].default_value = metal
        main.inputs["Roughness"].default_value = roughness
        if emission:
            main.inputs["Emission Color"].default_value = (*rgb, 1)
            main.inputs["Emission Strength"].default_value = emission[0]
        if kind == "glass":
            main.inputs["IOR"].default_value = 1.48
            main.inputs["Base Color"].default_value = (0.105, 0.157, 0.181, 1)
            main.inputs["Metallic"].default_value = 0.60
            facing = node("LayerWeight", -220, 370)
            facing.inputs["Blend"].default_value = 0.37
            transparent = node("BsdfTransparent", 30, 385)
            transparent.inputs["Color"].default_value = (0.983, 0.993, 0.999, 1)
            mix = node("MixShader", 342, 170)
            amount = node("Math", 33, 554)
            amount.operation = "MULTIPLY_ADD"
            amount.inputs[1].default_value = 0.168
            amount.inputs[2].default_value = 0.042
            link(facing.outputs["Facing"], amount.inputs[0])
            link(amount.outputs[0], mix.inputs[0])
            link(transparent.outputs[0], mix.inputs[1])
            link(main.outputs[0], mix.inputs[2])
            output = nodes.get("Material Output")
            output.location = (573, 160)
            link(mix.outputs[0], output.inputs["Surface"])
        if kind in {"wood", "metal", "cloth", "stone", "leaf"}:
            dims, detail, contrast, strength, distance = {
                "wood": ((2.0, 49.0, 44.0), 5.0, 0.30, 0.16, 0.00042),
                "metal": ((30.0, 640.0, 640.0), 1.8, 0.093, 0.055, 0.000044),
                "cloth": ((580.0, 580.0, 580.0), 2.0, 0.20, 0.38, 0.00045),
                "stone": ((283.0, 283.0, 283.0), 2.0, 0.21, 0.29, 0.00045),
                "leaf": ((21.0, 28.0, 21.0), 2.0, 0.32, 0.08, 0.00008),
            }[kind]
            coords = node("TexCoord", -1110, -10)
            warp = node("VectorMath", -885, -10)
            warp.operation = "MULTIPLY"
            warp.inputs[1].default_value = dims
            link(coords.outputs["Object"], warp.inputs[0])
            noise = node("TexNoise", -666, 5)
            noise.inputs["Scale"].default_value = 1.0
            noise.inputs["Detail"].default_value = detail
            noise.inputs["Roughness"].default_value = 0.635
            noise.inputs["Distortion"].default_value = 0.28 if kind == "wood" else 0.025
            link(warp.outputs[0], noise.inputs["Vector"])
            ramp = node("ValToRGB", -402, 10)
            a, b = ramp.color_ramp.elements
            a.position = 0.29
            b.position = 0.70
            a.color = (*(v * (1.0 - contrast) for v in rgb), 1.0)
            b.color = (*(v * (1.0 + contrast * 0.86) for v in rgb), 1.0)
            link(noise.outputs["Fac"], ramp.inputs[0])
            link(ramp.outputs[0], main.inputs["Base Color"])
            bump = node("Bump", -319, -290)
            bump.inputs["Strength"].default_value = strength
            bump.inputs["Distance"].default_value = distance
            link(noise.outputs["Fac"], bump.inputs["Height"])
            link(bump.outputs[0], main.inputs["Normal"])
            if kind == "cloth":
                main.inputs["Sheen Weight"].default_value = 0.18
            if kind == "metal":
                main.inputs["Anisotropic"].default_value = 0.19
        result[key] = mat
    return result
