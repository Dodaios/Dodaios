"""Shared metre-based geometry batches and finishes for the tidal rail district."""

from __future__ import annotations

import bpy

from campus_geom import Studio

TRACK_X = 40.80
RAIL_Z = 10.25
SEA = -3.48
LAND = -0.347
PORTAL = 183.0
# Center, length and width of the road along the west side of the building.
DOCK = (-49.864, -1.341, 60.361, 9.761)


def put(mesh, at=None, yaw=0.0, scale=1.0, parent=None):
    ob = bpy.data.objects.new(mesh.name, mesh)
    bpy.context.collection.objects.link(ob)
    if parent is not None:
        ob.parent = parent
    if at is not None:
        ob.location = at
    ob.rotation_euler.z = yaw
    ob.scale = (scale, scale, scale) if isinstance(scale, (float, int)) else scale
    return ob


class Port(Studio):
    """Emit one indexed mesh for each reusable port asset, retaining all finishes."""

    def asset(self, name):
        mesh = bpy.data.meshes.new("Estuary | " + name)
        vertices = []
        faces = []
        indices = []
        smooth = []
        for (_, key), (v, f, flags) in self.data.items():
            first = len(vertices)
            n = len(faces)
            vertices.extend(v)
            faces.extend(tuple(first + i for i in face) for face in f)
            indices.extend([len(mesh.materials)] * len(f))
            mesh.materials.append(self.palette[key])
            smooth.extend([False] * len(f))
            for index in flags:
                smooth[n + index] = True
        mesh.from_pydata(vertices, [], faces)
        mesh.polygons.foreach_set("material_index", indices)
        mesh.polygons.foreach_set("use_smooth", smooth)
        mesh.update()
        self.data.clear()
        self.fibres.clear()
        return mesh

    def add(self, points, faces, key):
        vertices, polygons, _ = self.mesh(key)
        first = len(vertices)
        vertices.extend(tuple(q) for q in points)
        polygons.extend(tuple(first + i for i in face) for face in faces)

    def place(self, name, at=None, yaw=0.0, scale=1.0, parent=None):
        return put(self.asset(name), at, yaw, scale, parent)


def palette(s):
    s.finish("Granite", (0.231, 0.209, 0.179), "stone", 0.738)
    s.finish("Ashlar", (0.329, 0.291, 0.243), "stone", 0.703)
    s.finish("Buff", (0.437, 0.382, 0.313), "stone", 0.682)
    s.finish("Charcoal", (0.084, 0.083, 0.077), "stone", 0.84)
    s.finish("Lime", (0.479, 0.447, 0.386), "stone", 0.714)
    s.finish("Spall", (0.165, 0.144, 0.123), "stone", 0.781)
    s.finish("Cinder", (0.064, 0.061, 0.052), "asphalt", 0.684)
    s.finish("Wharf", (0.198, 0.184, 0.151), "asphalt", 0.634)
    s.finish("Silt", (0.253, 0.173, 0.088), "sand", 0.906)
    s.finish("Reed", (0.111, 0.148, 0.037), "turf", 0.81)
    s.finish("Rush", (0.177, 0.196, 0.059), "turf", 0.823)
    s.finish("Cypress", (0.028, 0.063, 0.029), "leaf", 0.741)
    s.finish("Bay", (0.079, 0.139, 0.043), "leaf", 0.71)
    s.finish("Aspen", (0.173, 0.218, 0.068), "leaf", 0.711)
    s.finish("Coastal oak", (0.192, 0.101, 0.044), "bark", 0.731)
    s.finish("Pitch", (0.055, 0.032, 0.019), "bark", 0.87)
    s.finish("Water", (0.028, 0.106, 0.133), "water", 0.126, 0.21)
    s.finish("Vermilion", (0.403, 0.051, 0.022), "metal", 0.411, 0.577)
    s.finish("Signal red", (0.626, 0.102, 0.036), "paint", 0.371, 0.296)
    s.finish("Red oxide", (0.206, 0.039, 0.021), "metal", 0.492, 0.671)
    s.finish("Steel", (0.172, 0.171, 0.172), "metal", 0.349, 0.769)
    s.finish("Bright", (0.627, 0.645, 0.618), "metal", 0.216, 0.816)
    s.finish("Blue steel", (0.089, 0.128, 0.139), "metal", 0.413, 0.696)
    s.finish("Iron", (0.037, 0.042, 0.044), "metal", 0.412, 0.616)
    s.finish("Black", (0.014, 0.017, 0.021), "rubber", 0.53)
    s.finish("Tar", (0.028, 0.023, 0.019), "paint", 0.818)
    s.finish("Cable", (0.191, 0.116, 0.061), "metal", 0.43, 0.626)
    s.finish("Safety", (0.859, 0.406, 0.041), "paint", 0.442, 0.196)
    s.finish("Glacier", (0.742, 0.724, 0.678), "paint", 0.258, 0.266)
    s.finish("Fjord", (0.026, 0.111, 0.168), "paint", 0.27, 0.382)
    s.finish("Petrol", (0.028, 0.088, 0.082), "paint", 0.386, 0.331)
    s.finish("Carriage", (0.028, 0.047, 0.063), "metal", 0.163, 0.483)
    s.finish("Daylight", (0.111, 0.163, 0.189), "metal", 0.219, 0.376)
    s.finish("Lantern", (1.0, 0.559, 0.221), "glow", glow=5.136)
    s.finish("Headlight", (1.0, 0.853, 0.614), "glow", glow=8.15)
    s.finish("Saloon", (0.81, 0.543, 0.279), "glow", glow=0.689)
    s.finish("Brake", (0.854, 0.039, 0.011), "glow", glow=4.753)
    s.finish("Beacon", (0.037, 0.77, 0.331), "glow", glow=3.673)
    for i, rgb in enumerate(
        (
            (0.309, 0.119, 0.062),
            (0.247, 0.105, 0.047),
            (0.348, 0.177, 0.105),
            (0.232, 0.099, 0.063),
            (0.226, 0.184, 0.139),
        )
    ):
        s.finish(f"Stack {i}", rgb, "stone", 0.763)
