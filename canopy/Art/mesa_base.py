"""Reference coordinates, physical finishes and mesh instances for the desert region."""

from math import hypot, atan2
from random import Random

import bpy
from mathutils import Vector

from stations_kit import Shop, xf

GROUND = -0.521
WALK = -0.432
LOW = Vector((46.6, -14.0, 2.4))
HIGH = Vector((140.6, 104.0, 48.4))
AXIS = Vector((94.0, 118.0, 0.0)).normalized()
CROSS = Vector((-AXIS.y, AXIS.x, 0.0))
YAW = atan2(AXIS.y, AXIS.x)
SPAN = hypot(94, 118)
UP = Vector((0.0, 0.0, 1.0))
RIDGE = GROUND + 46.0
LOOP = 128
GAUGE = 2.721
SADDLE = 4.34


def v(x, y, z=0.0):
    return Vector((x, y, z))


def world(u, w, z):
    return Vector(
        (46.6 + u * AXIS.x + w * CROSS.x, -14.0 + u * AXIS.y + w * CROSS.y, z)
    )


def heading(p, q):
    return atan2(q.y - p.y, q.x - p.x)


def ease(a, b, x):
    k = min(1.0, max(0.0, (x - a) / (b - a)))
    return k * k * (3.0 - 2.0 * k)


def rope_height(t):
    return LOW.z + (HIGH.z - LOW.z) * t - 4.0 * 3.89 * t * (1.0 - t)


def tram(t, side):
    return xf(world(SPAN * t, side * GAUGE, rope_height(t)), YAW)


# Linear colours are also exported per vertex for the real-time material.
FINISH = {
    "sand": ((0.658, 0.386, 0.216), "sand", 0.893),
    "bluff": ((0.621, 0.277, 0.133), "stone", 0.839),
    "buff": ((0.732, 0.453, 0.251), "stone", 0.853),
    "silt": ((0.555, 0.284, 0.138), "stone", 0.889),
    "fossil": ((0.738, 0.505, 0.327), "stone", 0.778),
    "baked": ((0.490, 0.177, 0.081), "stone", 0.871),
    "hematite": ((0.386, 0.113, 0.048), "stone", 0.792),
    "terra": ((0.576, 0.218, 0.088), "stone", 0.846),
    "varnish": ((0.189, 0.079, 0.049), "stone", 0.673),
    "shale": ((0.320, 0.169, 0.114), "stone", 0.863),
    "apricot": ((0.667, 0.344, 0.184), "stone", 0.846),
    "dust": ((0.581, 0.353, 0.197), "sand", 0.896),
    "wash": ((0.375, 0.235, 0.133), "sand", 0.918),
    "ridge": ((0.423, 0.267, 0.207), "stone", 0.892),
    "haze": ((0.377, 0.299, 0.294), "stone", 0.918),
    "horizon": ((0.354, 0.326, 0.383), "stone", 0.907),
    "flagstone": ((0.681, 0.503, 0.343), "stone", 0.682),
    "honed": ((0.736, 0.587, 0.419), "stone", 0.513),
    "joint": ((0.192, 0.114, 0.068), "stone", 0.862),
    "road": ((0.092, 0.087, 0.082), "asphalt", 0.763),
    "macadam": ((0.148, 0.130, 0.115), "asphalt", 0.722),
    "safety": ((0.956, 0.582, 0.058), "paint", 0.473),
    "roadwhite": ((0.863, 0.807, 0.711), "paint", 0.461),
    "ink": ((0.009, 0.008, 0.007), "rubber", 0.562),
    "seal": ((0.019, 0.021, 0.022), "rubber", 0.481),
    "frame": ((0.042, 0.039, 0.037), "metal", 0.313, 0.683),
    "cable": ((0.159, 0.164, 0.170), "metal", 0.31, 0.751),
    "alum": ((0.546, 0.545, 0.511), "metal", 0.284, 0.838),
    "gold": ((0.724, 0.391, 0.099), "metal", 0.296, 0.781),
    "bronze": ((0.091, 0.056, 0.034), "metal", 0.307, 0.707),
    "patina": ((0.127, 0.236, 0.214), "metal", 0.414, 0.324),
    "pv": ((0.019, 0.041, 0.086), "metal", 0.143, 0.444),
    "pv2": ((0.024, 0.051, 0.097), "metal", 0.163, 0.483),
    "pv_wire": ((0.182, 0.243, 0.291), "metal", 0.322, 0.635),
    "plaster": ((0.787, 0.672, 0.534), "stone", 0.673),
    "corten": ((0.399, 0.134, 0.043), "metal", 0.481, 0.324),
    "oak": ((0.561, 0.282, 0.112), "wood", 0.426),
    "cedar": ((0.259, 0.103, 0.038), "cedar", 0.489),
    "seat": ((0.253, 0.091, 0.054), "cloth", 0.671),
    "window": ((0.168, 0.288, 0.308), "glass", 0.089, 0.265),
    "rail": ((0.408, 0.479, 0.469), "glass", 0.114, 0.186),
    "pearl": ((0.843, 0.791, 0.677), "paint", 0.273, 0.156),
    "poppy": ((0.888, 0.124, 0.021), "paint", 0.244, 0.221),
    "teal": ((0.023, 0.285, 0.307), "paint", 0.229, 0.229),
    "halo": ((1.0, 0.616, 0.274), "glow", 0.324, 0, 3.8),
    "signal": ((1.0, 0.079, 0.012), "glow", 0.301, 0, 3.4),
    "guide": ((0.627, 0.873, 1.0), "glow", 0.345, 0, 2.4),
    "bark": ((0.141, 0.089, 0.056), "bark", 0.921),
    "cambium": ((0.247, 0.157, 0.075), "bark", 0.887),
    "thatch": ((0.326, 0.203, 0.093), "leaf", 0.814),
    "straw": ((0.564, 0.434, 0.183), "leaf", 0.807),
    "dustgreen": ((0.187, 0.221, 0.093), "leaf", 0.702),
    "yucca": ((0.167, 0.241, 0.046), "leaf", 0.461),
    "spine": ((0.434, 0.442, 0.084), "leaf", 0.429),
    "sage": ((0.152, 0.221, 0.159), "leaf", 0.532),
    "blue": ((0.204, 0.326, 0.268), "leaf", 0.475),
    "olive": ((0.077, 0.135, 0.048), "leaf", 0.568),
    "lime": ((0.318, 0.411, 0.061), "leaf", 0.423),
    "golden": ((1.0, 0.551, 0.012), "leaf", 0.496),
    "scarlet": ((0.971, 0.068, 0.011), "leaf", 0.516),
    "violet": ((0.637, 0.098, 0.254), "leaf", 0.519),
    "ivory": ((0.951, 0.839, 0.613), "leaf", 0.578),
}

MINERAL = {
    "bluff",
    "buff",
    "silt",
    "fossil",
    "baked",
    "hematite",
    "terra",
    "varnish",
    "apricot",
    "shale",
}
DISTANT = {"haze", "horizon", "ridge"}


def material(key, rgb, kind, rough, metal=0.0, glow=0.0):
    name = "Bajada | " + key
    old = bpy.data.materials.get(name)
    if old:
        return old
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.diffuse_color = (*rgb, 0.198 if kind == "glass" else 1.0)
    m.metallic = metal
    m.roughness = rough
    m["cp_kind"] = kind
    m["cp_glow"] = float(glow)
    nodes = m.node_tree.nodes
    wire = m.node_tree.links.new

    def node(t, x, y):
        f = nodes.new("ShaderNode" + t)
        f.location = x, y
        return f

    surface = nodes.get("Principled BSDF")
    pins = surface.inputs
    pins["Base Color"].default_value = (*rgb, 1.0)
    pins["Roughness"].default_value = rough
    pins["Metallic"].default_value = metal
    if key in DISTANT or glow:
        pins["Emission Color"].default_value = (*rgb, 1.0)
        pins["Emission Strength"].default_value = (
            glow or {"ridge": 0.146, "haze": 0.278, "horizon": 0.385}[key]
        )
    if kind == "glass":
        pins["Metallic"].default_value = 0.538
        pins["Coat Weight"].default_value = 0.451
        facing = node("LayerWeight", -445, 480)
        blend = node("Math", -192, 480)
        blend.operation = "MULTIPLY_ADD"
        blend.inputs[1].default_value = 0.357
        blend.inputs[2].default_value = 0.116 if key == "rail" else 0.196
        wire(facing.outputs["Facing"], blend.inputs[0])
        clear = node("BsdfTransparent", 24, 415)
        clear.inputs["Color"].default_value = (0.939, 0.967, 0.975, 1.0)
        mix = node("MixShader", 386, 174)
        wire(blend.outputs[0], mix.inputs[0])
        wire(clear.outputs[0], mix.inputs[1])
        wire(surface.outputs[0], mix.inputs[2])
        out = nodes.get("Material Output")
        out.location = (624, 164)
        wire(mix.outputs[0], out.inputs["Surface"])
        return m
    if kind == "paint":
        pins["Coat Weight"].default_value = (
            0.32 if key in ("pearl", "teal", "poppy") else 0.061
        )
        pins["Coat Roughness"].default_value = 0.149
    if key in ("pv", "pv2"):
        pins["Coat Weight"].default_value = 0.461
        pins["Coat Roughness"].default_value = 0.087
    if kind in ("paint", "rubber", "glow"):
        return m
    config = {
        "metal": ((0.057, 1.0, 1.0), 137.0, 448.0, 0.104, 0.044, 0.000071),
        "wood": ((0.053, 1.0, 1.0), 36.0, 204.0, 0.267, 0.192, 0.000621),
        "cedar": ((0.053, 1.0, 1.0), 39.0, 243.0, 0.337, 0.147, 0.000702),
        "cloth": ((1.0, 1.0, 1.0), 23.0, 287.0, 0.192, 0.213, 0.000513),
        "bark": ((1.0, 1.0, 0.31), 12.0, 116.0, 0.653, 0.538, 0.00991),
        "sand": ((1.0, 0.614, 1.0), 0.242, 89.0, 0.357, 0.441, 0.004),
        "stone": ((1.0, 1.0, 1.0), 2.293, 74.0, 0.226, 0.267, 0.00291),
        "leaf": ((1.0, 1.0, 1.0), 3.14, 93.0, 0.262, 0.124, 0.000722),
        "asphalt": ((1.0, 1.0, 1.0), 1.79, 187.0, 0.221, 0.386, 0.003),
    }
    dim, scale, freq, amount, strength, depth = config[kind]
    if key in MINERAL:
        dim, scale, freq, amount, strength, depth = (
            (1.0, 1.0, 3.64),
            1.01,
            31.9,
            0.453,
            0.457,
            0.0121,
        )
    if key in DISTANT:
        amount = 0.134
        strength = 0.086
    coords = (
        node("NewGeometry", -1514, -30)
        if key in MINERAL
        else node("TexCoord", -1514, -30)
    )
    position = (
        coords.outputs["Position"] if key in MINERAL else coords.outputs["Object"]
    )
    axes = node("VectorMath", -1328, 116)
    axes.operation = "MULTIPLY"
    wire(position, axes.inputs[0])
    axes.inputs[1].default_value = dim

    def noise(scale, y, detail, source):
        field = node("TexNoise", -1061, y)
        wire(source, field.inputs[0])
        field.inputs["Scale"].default_value = scale
        field.inputs["Detail"].default_value = detail
        field.inputs["Roughness"].default_value = 0.651
        field.inputs["Distortion"].default_value = 0.271
        return field

    clouds = noise(scale, 218, 6.0, axes.outputs[0])
    fine = noise(freq, -261, 2.4, position)
    levels = node("ValToRGB", -734, 173)
    a, c = levels.color_ramp.elements
    a.position = 0.29
    c.position = 0.708
    a.color = (*(ch * (1.0 - amount) for ch in rgb), 1.0)
    c.color = (*(ch * (1.0 + amount) for ch in rgb), 1.0)
    wire(clouds.outputs[0], levels.inputs[0])
    hue = levels.outputs[0]
    bump = node("Bump", -291, -263)
    bump.inputs["Strength"].default_value = strength
    bump.inputs["Distance"].default_value = depth
    wire(fine.outputs[0], bump.inputs["Height"])
    if key in MINERAL or kind == "sand":
        # Cross-bedded sandstone and small aeolian ripples have different scales.
        wave = node("TexWave", -744, 561)
        wave.wave_type = "BANDS"
        wave.bands_direction = "Z" if key in MINERAL else "Y"
        wave.inputs["Scale"].default_value = 1.583 if key in MINERAL else 3.987
        wave.inputs["Distortion"].default_value = 2.711 if key in MINERAL else 4.18
        wave.inputs["Detail"].default_value = 4.0
        wave.inputs["Detail Scale"].default_value = 0.468
        wire(position, wave.inputs[0])
        mix = node("MixRGB", -370, 193)
        mix.blend_type = "MULTIPLY"
        mix.inputs[0].default_value = 0.146 if key in MINERAL else 0.057
        wire(hue, mix.inputs[1])
        wire(wave.outputs[0], mix.inputs[2])
        hue = mix.outputs[0]
        broad = node("Bump", -582, -248)
        broad.inputs["Strength"].default_value = 0.437 if key in MINERAL else 0.154
        broad.inputs["Distance"].default_value = 0.211 if key in MINERAL else 0.026
        wire(clouds.outputs[0], broad.inputs["Height"])
        wire(broad.outputs[0], bump.inputs["Normal"])
    wire(hue, pins["Base Color"])
    wire(bump.outputs[0], pins["Normal"])
    return m


class Desert(Shop):
    def __init__(self):
        self.palette = {key: material(key, *spec) for key, spec in FINISH.items()}
        self.prototypes = {}
        self.collections = {}
        self.collection = None
        self.rand = Random(35391)

    def section(self, name):
        if name not in self.collections:
            self.collections[name] = bpy.data.collections.new("Bajada | " + name)
            bpy.context.scene.collection.children.link(self.collections[name])
        self.collection = self.collections[name]
