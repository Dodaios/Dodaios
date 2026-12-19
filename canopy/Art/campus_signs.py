"""Solid, legible room plaques and slender wayfinding pylons."""

from __future__ import annotations

from math import atan, cos, pi, sin

import bpy

from campus_geom import UP, p


def label(s, at, words, size, finish="Library enamel", yaw=0.0, max_width=None):
    """Use Blender's built-in type outlines, baking them into the finish batch."""
    curve = bpy.data.curves.new("Plaque lettering", type="FONT")
    curve.body = words
    curve.size = size
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    curve.space_character = 1.147
    curve.resolution_u = 3
    curve.fill_mode = "BOTH"
    curve.extrude = 0.0033
    obj = bpy.data.objects.new("Lettering outline", curve)
    try:
        mesh = obj.to_mesh()
        if not mesh or not mesh.vertices:
            raise RuntimeError(f"No text outline for {words}")
        verts, faces, _ = s.mesh(finish)
        base = len(verts)
        x = p(cos(yaw), sin(yaw))
        normal = p(sin(yaw), -cos(yaw))
        factor = 1.0
        if max_width:
            width = max(q.co.x for q in mesh.vertices) - min(
                q.co.x for q in mesh.vertices
            )
            factor = min(1.0, max_width / width)
        points = [
            at + x * v.co.x * factor + UP * v.co.y * factor + normal * v.co.z
            for v in mesh.vertices
        ]
        verts.extend(tuple(q) for q in points)
        mesh.calc_loop_triangles()
        for triangle in mesh.loop_triangles:
            a, b, c = (points[i] for i in triangle.vertices)
            if (b - a).cross(c - a).length_squared > 9.0e-16:
                faces.append(tuple(base + v for v in triangle.vertices))
    finally:
        obj.to_mesh_clear()
        bpy.data.objects.remove(obj)
        bpy.data.curves.remove(curve)


def arrow(s, q, u, v, direction):
    forward = (u * direction[0] + UP * direction[1]).normalized()
    side = v.cross(forward).normalized()
    tip = q + forward * 0.064
    s.rod(q - forward * 0.071, tip, 0.008, "Champagne", 6)
    for sign in (-1, 1):
        s.rod(tip, tip - forward * 0.059 + side * sign * 0.057, 0.008, "Champagne", 6)


def directory(s, foot, yaw, lines):
    u = p(cos(yaw), sin(yaw))
    v = p(-sin(yaw), cos(yaw))
    s.box(foot + UP * 0.059, 1.116, 0.597, 0.118, "Bronze", yaw, r=0.169, bevel=0.014)
    s.box(foot + UP * 0.966, 0.995, 0.246, 1.873, "Honey", yaw, r=0.119, bevel=0.017)
    s.box(
        foot + UP * 1.152 - v * 0.132,
        0.902,
        0.045,
        1.289,
        "Wayfinding",
        yaw,
        r=0.021,
        bevel=0.008,
    )
    s.box(
        foot + UP * 1.873 - v * 0.102,
        1.009,
        0.193,
        0.057,
        "Brass",
        yaw,
        r=0.074,
        bevel=0.009,
    )
    s.box(foot + UP * 1.838 - v * 0.181, 0.891, 0.021, 0.027, "Lamp", yaw)
    label(s, foot + UP * 1.594 - v * 0.162, "DODAIOS", 0.141, yaw=yaw, max_width=0.767)
    s.box(foot + UP * 1.444 - v * 0.155, 0.731, 0.013, 0.012, "Brass", yaw)
    for i, (text, direction) in enumerate(lines):
        at = foot + UP * (1.284 - 0.237 * i) - v * 0.161
        label(s, at - u * 0.092, text, 0.123, yaw=yaw, max_width=0.534)
        arrow(s, at + u * 0.285 - v * 0.005, u, v, direction)
    for k in range(7):
        s.box(
            foot + u * (k - 3) * 0.094 - v * 0.124 + UP * 0.289,
            0.011,
            0.021,
            0.213,
            "Pine",
            yaw,
        )


def studio_labels(s):
    s.group = "Studio transoms"
    for i, (west, east, y, depth, door) in enumerate(
        (
            (2.07, 15.77, -9.857, 0.794, 4.728),
            (2.07, 15.77, -9.857, 0.794, 9.19),
            (2.07, 15.77, -9.857, 0.794, 13.48),
            (-29.21, -18.48, 15.976, 0.449, -26.57),
            (-29.21, -18.48, 15.976, 0.449, -21.205),
        )
    ):
        t = pi * (door - west) / (east - west)
        rise = depth * sin(t) ** 2
        yaw = atan(pi * depth * sin(2 * t) / (east - west))
        normal = p(sin(yaw), -cos(yaw))
        at = p(door, y + rise, 2.822) + normal * 0.109
        s.box(at, 1.374, 0.107, 0.316, "Bronze", yaw, r=0.044, bevel=0.012)
        s.box(at + normal * 0.057, 1.312, 0.023, 0.274, "Wayfinding", yaw, bevel=0.009)
        label(
            s, at + normal * 0.074, f"STUDIO  0{i + 1}", 0.18, yaw=yaw, max_width=1.159
        )
        for side in (-1, 1):
            q = at + p(cos(yaw), sin(yaw)) * side * 0.57
            s.rod(q - UP * 0.146, q - UP * 0.299, 0.019, "Brass", 7)
            s.rod(q - UP * 0.297, q - UP * 0.297 - normal * 0.081, 0.018, "Brass", 7)


def build(s):
    studio_labels(s)
    s.group = "Circulation signs"
    directory(
        s,
        p(-2.732, -12.49),
        0.193,
        (("LIBRARY", (0, 1)), ("STUDIOS", (1, 0)), ("LAB", (-1, 0))),
    )
    directory(
        s,
        p(-20.166, 11.629),
        0.234,
        (("STUDIOS", (-1, 1)), ("LIBRARY", (1, 1)), ("CAFE", (1, 0))),
    )
    directory(
        s,
        p(18.367, -10.984),
        -0.274,
        (("CAFE", (0, 1)), ("PRINT", (1, -1)), ("STUDIOS", (-1, 0))),
    )
    for side in (-1, 1):
        x = side * 5.41
        s.box(p(x, 20.481, 5.984), 1.913, 0.057, 0.331, "Wayfinding", bevel=0.014)
        label(
            s,
            p(x, 20.442, 5.984),
            "OPEN STACKS" if side < 0 else "READING ROOM",
            0.196,
            "Library enamel",
            max_width=1.765,
        )
    s.group = "Coffee bar identity"
    s.box(p(18.64, 17.716, 3.588), 2.483, 0.136, 0.343, "Bronze", bevel=0.018)
    label(s, p(18.64, 17.638, 3.589), "ESPRESSO", 0.25, max_width=2.219)
    label(s, p(-13.64, 19.667, 0.214), "READING ROOM", 0.182, max_width=2.47)
