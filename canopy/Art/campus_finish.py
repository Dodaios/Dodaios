"""Procedural Blender finishes. Runtime material properties remain independent."""

from __future__ import annotations

FIBRE = "Canopy grain"


def shade(material, kind, surface, rgb):
    if kind not in ("wood", "stone", "cloth", "metal"):
        return
    tree = material.node_tree
    link = tree.links.new

    def node(code, x, y):
        obj = tree.nodes.new("ShaderNode" + code)
        obj.location = (x, y)
        return obj

    def noise(coords, scale, detail, x, y):
        tex = node("TexNoise", x, y)
        tex.inputs["Scale"].default_value = scale
        tex.inputs["Detail"].default_value = detail
        tex.inputs["Roughness"].default_value = 0.59
        link(coords, tex.inputs["Vector"])
        return tex.outputs["Fac"]

    def palette(signal, marks, x, y):
        ramp = node("ValToRGB", x, y)
        stops = ramp.color_ramp.elements
        stops[0].position, stops[1].position = marks[0][0], marks[-1][0]
        for i, (t, gain) in enumerate(marks):
            stop = (
                stops[0]
                if i == 0
                else stops[-1]
                if i == len(marks) - 1
                else stops.new(t)
            )
            stop.color = (*(min(1.0, base * gain) for base in rgb), 1.0)
        link(signal, ramp.inputs["Fac"])
        return ramp.outputs["Color"]

    def bump(signal, strength, distance):
        normal = node("Bump", -535, -260)
        normal.inputs["Strength"].default_value = strength
        normal.inputs["Distance"].default_value = distance
        link(signal, normal.inputs["Height"])
        link(normal.outputs["Normal"], surface.inputs["Normal"])

    if kind == "wood":
        grain = node("Attribute", -1950, 310)
        grain.attribute_name = FIBRE
        anisotropic = node("VectorMath", -1730, 310)
        anisotropic.operation = "MULTIPLY"
        anisotropic.inputs[1].default_value = (1.0, 1.0, 0.064)
        link(grain.outputs["Vector"], anisotropic.inputs[0])
        coords = anisotropic.outputs["Vector"]
        islands = noise(coords, 6.7, 3.8, -1500, 440)
        detail = noise(coords, 93.8, 2.4, -1500, 130)
        mix = node("MixRGB", -1250, 441)
        mix.inputs[0].default_value = 0.315
        link(islands, mix.inputs[1])
        link(detail, mix.inputs[2])
        color = palette(
            mix.outputs[0],
            (
                (0.205, 0.69),
                (0.368, 0.85),
                (0.445, 0.948),
                (0.49, 0.911),
                (0.565, 1.077),
                (0.626, 1.122),
                (0.8, 1.15),
            ),
            -987,
            440,
        )
        link(color, surface.inputs["Base Color"])
        bump(detail, 0.145, 0.00145)
        return

    coords = node("TexCoord", -1720, 210).outputs["Object"]
    if kind == "stone":
        flecks = node("TexVoronoi", -1480, 459)
        flecks.inputs["Scale"].default_value = 57.8
        link(coords, flecks.inputs["Vector"])
        color = palette(
            flecks.outputs["Distance"],
            (
                (0.031, 0.54),
                (0.116, 0.698),
                (0.157, 1.109),
                (0.232, 1.055),
                (0.310, 1.0),
            ),
            -1160,
            450,
        )
        grain = noise(coords, 2.39, 4.7, -1421, -85)
        tint = palette(grain, ((0.21, 0.802), (0.71, 1.143)), -1150, -11)
        mix = node("MixRGB", -869, 278)
        mix.inputs[0].default_value = 0.478
        link(color, mix.inputs[1])
        link(tint, mix.inputs[2])
        link(mix.outputs[0], surface.inputs["Base Color"])
        bump(grain, 0.12, 0.00119)
    elif kind == "cloth":
        weave = noise(coords, 289, 1.41, -1222, 121)
        bump(weave, 0.161, 0.00081)
        surface.inputs["Sheen Weight"].default_value = 0.093
    elif kind == "metal":
        surface.inputs["Anisotropic"].default_value = 0.17
