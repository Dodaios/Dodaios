"""Original, editable reliefs for the studio's displays, print shop and gallery.

Each ink layer is a thin closed solid. Desks show the offline application icons.
The print shop carries original editions of the open-wheel inspection model.
"""

from __future__ import annotations

from math import cos, pi, sin, tau

import bpy
import numpy as np
from mathutils import Matrix

INK = {
    "Linen": (0.881, 0.794, 0.621),
    "Paper": (0.940, 0.888, 0.786),
    "Straw": (0.991, 0.657, 0.196),
    "Tangerine": (0.996, 0.236, 0.042),
    "Coral": (0.792, 0.138, 0.068),
    "Ember": (0.313, 0.047, 0.023),
    "Bark": (0.146, 0.047, 0.027),
    "Lichen": (0.555, 0.601, 0.237),
    "Reed": (0.181, 0.311, 0.165),
    "Pine": (0.025, 0.116, 0.085),
    "Inlet": (0.034, 0.289, 0.338),
    "Sky": (0.401, 0.719, 0.726),
    "Ink": (0.009, 0.026, 0.044),
    "Marine": (0.025, 0.093, 0.151),
    "Phosphor": (0.598, 0.696, 0.799),
    "Pencil": (0.198, 0.246, 0.311),
    "Scale": (0.043, 0.055, 0.069),
    "Slate": (0.013, 0.016, 0.026),
    "Rubber": (0.004, 0.006, 0.009),
}


def paint(name, bright):
    rgb = INK[name]
    mat = bpy.data.materials.new(("Phosphor | " if bright else "Pigment | ") + name)
    mat.diffuse_color = (*rgb, 1)
    mat.use_nodes = True
    p = mat.node_tree.nodes.get("Principled BSDF").inputs
    p["Base Color"].default_value = (*rgb, 1)
    p["Roughness"].default_value = 0.32 if bright else 0.65
    if bright:
        p["Emission Color"].default_value = (*rgb, 1)
        p["Emission Strength"].default_value = 1.12
        p["Coat Weight"].default_value = 0.14
    return mat


class Relief:
    def __init__(self, width, height, bright):
        self.w, self.h = width, height
        self.step = 0.00016 if bright else 0.00026
        self.points, self.faces, self.ids, self.slots = [], [], [], {}

    def shape(self, coords, ink, layer):
        n = len(coords)
        lo = len(self.points)
        hi = lo + n
        k = self.slots.setdefault(ink, len(self.slots))
        # Wind faces toward the viewer on local -Y.
        if (
            sum(
                a[0] * b[1] - a[1] * b[0]
                for a, b in zip(coords, coords[1:] + coords[:1])
            )
            < 0
        ):
            coords = coords[::-1]
        y = -self.step * (layer + 1)
        for depth in (y + self.step * 0.8, y):
            self.points.extend(
                ((x - 0.5) * self.w, depth, (z - 0.5) * self.h) for x, z in coords
            )
        self.faces.append(tuple(reversed(range(lo, hi))))
        self.faces.append(tuple(range(hi, hi + n)))
        for i in range(n):
            j = (i + 1) % n
            self.faces.append((lo + i, lo + j, hi + j, hi + i))
        self.ids.extend([k] * (n + 2))

    def rect(self, x, z, w, h, color, layer):
        self.shape([(x, z), (x + w, z), (x + w, z + h), (x, z + h)], color, layer)

    def disc(self, x, z, r, color, layer):
        self.shape(
            [
                (x + cos(tau * i / 64) * r * self.h / self.w, z + sin(tau * i / 64) * r)
                for i in range(64)
            ],
            color,
            layer,
        )

    def line(self, curve, thickness, color, layer):
        # The paths run left-to-right, so a narrow pair of profiles is a
        # closed paper cut, with edges that catch a light even at a glancing view.
        self.shape(
            curve + [(x, y + thickness) for x, y in reversed(curve)], color, layer
        )

    def compose(self, variation, bright):
        wide = self.w > self.h
        inks = (
            ("Linen", "Tangerine", ["Lichen", "Reed", "Pine", "Ink"]),
            ("Straw", "Paper", ["Tangerine", "Coral", "Ember", "Bark"]),
            ("Sky", "Straw", ["Linen", "Inlet", "Marine", "Ink"]),
        )[variation % 3]
        sky, sun, bands = inks
        left = 0.021 if bright else 0.037
        low = 0.044 if bright else 0.092
        self.rect(0, 0, 1, 1, "Ink" if bright else "Paper", 0)
        self.rect(left, low, 1 - 2 * left, 1 - left * self.w / self.h - low, sky, 1)
        center = (0.72 if variation == 1 else 0.32) if wide else 0.5
        self.disc(center, 0.702, 0.163 if wide else 0.119, sun, 2)
        for i, ink in enumerate(bands):
            line = []
            for j in range(83):
                u = j / 82
                x = left + u * (1 - 2 * left)
                z = 0.569 - i * 0.095 + 0.091 * sin(u * 6.6 + i * 1.41 + variation)
                z += 0.028 * cos(u * 14.1 + i * 3.1)
                line.append((x, z))
            self.shape([(left, low), *line, (1 - left, low)], ink, 3 + i)
        if variation == 0:
            for i in range(9 if wide else 4):
                x = (0.527 if wide else 0.268) + 0.045 * i
                z = 0.47 + 0.36 * (0.5 + 0.5 * sin(2.35 * i))
                w = 0.023 if wide else 0.052
                self.shape([(x - w, 0.301), (x, z), (x + w, 0.301)], "Pine", 7 + i % 2)
                self.rect(x - 0.002, 0.27, 0.004, z * 0.52 - 0.19, "Ink", 9)
        elif variation == 1:
            for i in range(7):
                path = [
                    (
                        0.099 + 0.80 * j / 48,
                        0.232 + 0.021 * i + 0.035 * sin(j / 7.1 + i * 0.13),
                    )
                    for j in range(49)
                ]
                self.line(path, 0.0038, "Straw", 7)
        else:
            for j in range(15):
                width = 0.063 + 0.14 * abs(cos(j * 1.54))
                x = 0.43 + 0.25 * sin(j * 2.35)
                self.rect(x, 0.152 + j * 0.0114, width, 0.0032, "Sky", 7)
        if not bright:
            for i, swatch in enumerate([sky, sun, *bands]):
                self.rect(0.038 + i * 0.025, 0.034, 0.021, 0.018, swatch, 1)
            for j in range(3):
                self.rect(0.88 + j * 0.031, 0.034, 0.018, 0.018, "Ink", 1)

    def mesh(self, name, materials):
        data = bpy.data.meshes.new(name)
        data.from_pydata(self.points, [], self.faces)
        for key in self.slots:
            data.materials.append(materials[key])
        data.polygons.foreach_set("material_index", self.ids)
        data.update()
        return data


def model_projection(sheet):
    """Project the actual fitted car into a relief of silhouette and mesh edges."""
    sheet.rect(0, 0, 1, 1, "Slate", 0)

    def stroke(a, b, weight, ink, layer):
        x, y = a
        u, v = b
        dx, dz = (u - x) * sheet.w, (v - y) * sheet.h
        d = (dx * dx + dz * dz) ** 0.5
        if d < 0.0007:
            return
        rx, rz = -dz * weight / (2 * d * sheet.w), dx * weight / (2 * d * sheet.h)
        sheet.shape(
            [(x + rx, y + rz), (u + rx, v + rz), (u - rx, v - rz), (x - rx, y - rz)],
            ink,
            layer,
        )

    for i in range(20):
        t = i / 20
        stroke(
            (0.002, 0.041 + 0.555 * t), (0.998, 0.152 + 0.555 * t), 0.00064, "Scale", 1
        )
        x = i / 20 + 0.012
        stroke((x, 0.006), (0.55 + (x - 0.55) * 0.27, 0.654), 0.00057, "Scale", 1)

    view = np.array([0.75, 0.94, -0.46])
    view /= np.linalg.norm(view)
    right = np.cross(view, (0, 0, 1))
    right /= np.linalg.norm(right)
    basis = np.stack((right, np.cross(right, view), view), axis=1)
    lines, scores, outer = [], [], []
    for part in bpy.data.objects["Apex | Inspection"].children:
        if part.type != "MESH":
            continue
        mesh = part.data
        vertices = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        mesh.vertices.foreach_get("co", vertices.ravel())
        matrix = np.asarray(part.matrix_world)
        projection = (vertices @ matrix[:3, :3].T + matrix[:3, 3]) @ basis
        indices = np.empty((len(mesh.edges), 2), dtype=np.int32)
        mesh.edges.foreach_get("vertices", indices.ravel())
        normals = np.empty((len(mesh.polygons), 3), dtype=np.float32)
        mesh.polygons.foreach_get("normal", normals.ravel())
        loops = np.empty(len(mesh.loops), dtype=np.int32)
        counts = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.loops.foreach_get("edge_index", loops)
        mesh.polygons.foreach_get("loop_total", counts)
        facing = np.repeat(normals @ np.linalg.inv(matrix[:3, :3]) @ view, counts)
        a = np.full(len(indices), np.inf)
        b = -a
        np.minimum.at(a, loops, facing)
        np.maximum.at(b, loops, facing)
        silhouette = (a <= 0) & (b >= 0)
        projected = projection[indices, :2]
        lengths = np.linalg.norm(projected[:, 1] - projected[:, 0], axis=1)
        lines.append(projected)
        scores.append(lengths * np.where(silhouette, 2.1, np.where(a < 0, 1.0, 0.37)))
        outer.append(silhouette)

    lines, scores, outer = (
        np.concatenate(lines),
        np.concatenate(scores),
        np.concatenate(outer),
    )
    lo, hi = lines.min(axis=(0, 1)), lines.max(axis=(0, 1))
    scale = min(0.935 * sheet.w / (hi[0] - lo[0]), 0.812 * sheet.h / (hi[1] - lo[1]))
    lines = (lines - 0.5 * (lo + hi)) * scale / [sheet.w, sheet.h] + [0.5, 0.501]
    for i in np.argsort(-scores, kind="stable")[:8900]:
        if outer[i]:
            stroke(*lines[i], 0.00125, "Phosphor", 4)
        else:
            stroke(*lines[i], 0.00054, "Pencil", 3)
    stroke((0.932, 0.069), (0.932, 0.173), 0.0024, "Reed", 5)
    stroke((0.932, 0.069), (0.987, 0.063), 0.0024, "Tangerine", 5)
    stroke((0.932, 0.069), (0.911, 0.027), 0.0024, "Inlet", 5)


def desk_surface(sheet, role):
    """Unconnected Blender studies use only the dock and tool symbols.

    Live task data belongs exclusively to the runtime projection. The dark
    inlay and raised faceted marks below are all editable, linked solids.
    """
    sheet.rect(0, 0, 1, 1, "Slate", 0)
    sheet.rect(0, 0.914, 1, 0.086, "Scale", 1)
    sheet.rect(0, 0, 1, 0.036, "Ink", 1)
    ratio = sheet.h / sheet.w
    for i in range(3):
        sheet.disc(1 - ratio * (0.036 + 0.024 * i), 0.958, 0.006, "Phosphor", 2)

    def robot(x, z, w):
        sheet.rect(x - w * ratio, z - w, w * 2 * ratio, w * 2, "Phosphor", 2)
        sheet.rect(
            x - w * 0.61 * ratio, z - w * 0.19, w * 1.22 * ratio, w * 0.89, "Rubber", 3
        )
        sheet.rect(
            x - w * 0.72 * ratio, z - w * 0.69, w * 1.44 * ratio, w * 0.34, "Rubber", 3
        )
        for sign in (-1, 1):
            sheet.disc(x + sign * w * 0.25 * ratio, z + w * 0.25, w * 0.118, "Paper", 4)

    robot(0.040 * ratio, 0.957, 0.022)
    if role == "Screen":
        sheet.rect(0, 0.036, 0.204, 0.878, "Rubber", 1)
        sheet.rect(0.22, 0.068, 0.762, 0.105, "Scale", 1)
        sheet.rect(0.238, 0.117, 0.015, 0.006, "Phosphor", 2)
        sheet.rect(0.244, 0.107, 0.0035, 0.027, "Phosphor", 3)
        sheet.disc(0.951, 0.12, 0.023, "Pencil", 2)
        robot(0.595, 0.53, 0.091)
    elif role == "TaskScreen":
        # A folder with a folded tab identifies the project browser.
        sheet.shape(
            [
                (0.338, 0.410),
                (0.338, 0.58),
                (0.444, 0.58),
                (0.486, 0.55),
                (0.662, 0.55),
                (0.662, 0.410),
            ],
            "Pencil",
            2,
        )
        sheet.shape(
            [(0.338, 0.410), (0.369, 0.532), (0.693, 0.532), (0.662, 0.410)], "Sky", 3
        )
    else:
        # A command prompt glyph, without invented commands or results.
        sheet.shape(
            [
                (0.35, 0.55),
                (0.439, 0.49),
                (0.35, 0.43),
                (0.363, 0.417),
                (0.475, 0.49),
                (0.363, 0.563),
            ],
            "Sky",
            2,
        )
        sheet.rect(0.487, 0.417, 0.143, 0.017, "Phosphor", 2)


def build(collection, review_layer=None):
    import master_edition

    library = {}
    plates = {}
    assembly = master_edition.parts()
    inks = {b: {key: paint(key, b) for key in INK} for b in (True, False)}
    count = 0
    anchors = sorted(bpy.context.scene.objects[:], key=lambda ob: ob.name)
    for anchor in anchors:
        label = anchor.name
        review = label in ("WebMain", "WebPhone")
        role = (
            label.partition("_")[0]
            if label.startswith(("Screen_", "SideScreen_", "TaskScreen_"))
            else ""
        )
        bright = (
            review
            or bool(role)
            or label
            in (
                "ModelScreen",
                "PrintScreen",
            )
        )
        if not bright and not (
            label.startswith("Gallery_")
            or label in ("PlotterPage", "DesignPage", "Delivery")
        ):
            continue
        w, h = anchor["cp_width"], anchor["cp_height"]
        if label == "Delivery":
            w, h = 1.16, 0.6525
        variation = (
            int(label[-2:]) % 3
            if label[-2:].isdecimal()
            else 1
            if label == "PlotterPage"
            else 2
        )
        if review or role:
            variation = 0
        edition = master_edition.artwork(label)
        key = (w, h, bright, variation, label == "ModelScreen", edition, role)
        if key not in library:
            sheet = Relief(w, h, bright)
            if role:
                desk_surface(sheet, role)
                name = "Dodaios | " + role
            elif label == "ModelScreen":
                model_projection(sheet)
                name = "Apex | Wire study"
            elif edition is not None:
                if edition not in plates:
                    plates[edition] = master_edition.Plate(assembly, edition)
                master_edition.edition_print(
                    sheet,
                    plates[edition],
                    edition,
                    bright,
                    gallery=label.startswith("Gallery_"),
                )
                name = "Apex | " + master_edition.VIEWS[edition][0]
            else:
                sheet.compose(variation, bright)
                name = ("Grove", "Fold", "Tide")[variation]
            library[key] = sheet.mesh(name, inks[bright])
        obj = bpy.data.objects.new(
            ("Atelier display | " if bright else "Edition | ") + label, library[key]
        )
        destination = (
            review_layer if review and review_layer is not None else collection
        )
        destination.objects.link(obj)
        obj.parent = anchor
        if label == "Delivery":
            obj.matrix_basis = Matrix.Translation((0.0, 0.0, 0.063)) @ Matrix.Rotation(
                -pi / 2, 4, "X"
            )
        count += 1
    return count
