"""Three cut-paper views of the fitted Apex for the print-room editions.

The broad shapes are orthographic outlines of the actual inspection assembly.
Separate paper cuts describe the enamel highlights, openings, suspension and
turned rims. Every colour is solid geometry in the local frame of its mount.
"""

from __future__ import annotations

from math import cos, sin, tau

import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import convex_hull_2d


VIEWS = (
    ("Profile", (-1.0, 0.13, -0.18), "Coral", "Straw", "Ember", "Paper"),
    ("Slipstream", (-1.0, 0.76, -0.57), "Marine", "Straw", "Inlet", "Paper"),
    ("Plan", (-0.33, 0.13, -2.0), "Sky", "Paper", "Inlet", "Ink"),
)


def artwork(label):
    if label.startswith("Gallery_"):
        return int(label[-2:]) % len(VIEWS)
    if label in ("PrintScreen", "PlotterPage", "DesignPage", "Delivery"):
        return 1
    return None


def parts():
    """Unfit the inspection plate, retaining each moving wheel's own centre."""
    groups = {}
    for obj in bpy.data.objects["Apex | Inspection"].children:
        if obj.type != "MESH":
            continue
        xyz = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
        obj.data.vertices.foreach_get("co", xyz.ravel())
        matrix = np.asarray(obj.matrix_basis)
        key = obj.name if obj.name.startswith("Rim ") else obj.name[:2]
        groups[key] = xyz @ matrix[:3, :3].T + matrix[:3, 3]
    # Apex moves the assembly into its transport frame after sculpting. Register
    # the hand-drawn accents to the front axle datum used by its lofts.
    front = groups["Rim Front R"][:, 1]
    offset = 0.5 * (front.min() + front.max()) + 1.598
    for points in groups.values():
        points[:, 1] -= offset
    return groups


def outline(xy):
    indices = convex_hull_2d([Vector(point) for point in xy])
    return xy[indices]


class Plate:
    """Draw in unscaled car metres. Fit the resulting plates uniformly to paper."""

    def __init__(self, groups, edition):
        forward = np.array(VIEWS[edition][1])
        forward /= np.linalg.norm(forward)
        across = np.cross(forward, (0, 0, 1))
        across /= np.linalg.norm(across)
        self.basis = np.stack((across, np.cross(across, forward)), axis=1)
        self.groups = groups
        self.cuts = []
        self.compose(edition)
        points = np.vstack([xy for xy, _, _ in self.cuts])
        self.center = (points.max(axis=0) + points.min(axis=0)) / 2
        self.size = np.ptp(points, axis=0)

    def project(self, xyz):
        return np.asarray(xyz) @ self.basis

    def cut(self, xyz, ink, layer):
        self.cuts.append((self.project(xyz), ink, layer))

    def solid(self, xyz, ink, layer):
        self.cuts.append((outline(self.project(xyz)), ink, layer))

    def stroke(self, xyz, width, ink, layer):
        xy = self.project(xyz)
        tangent = np.gradient(xy, axis=0)
        perp = tangent[:, [1, 0]] * [-1, 1]
        perp *= width * 0.5 / np.linalg.norm(perp, axis=1, keepdims=True)
        self.cuts.append((np.vstack((xy + perp, (xy - perp)[::-1])), ink, layer))

    def wheel(self, label, near, plan):
        points = self.groups["Rim " + label + (" R" if near else " L")]
        low, high = points.min(axis=0), points.max(axis=0)
        x, y, z = (low + high) / 2
        radius = (high[2] - low[2]) / 2
        face = high[0] - 0.012
        self.solid(points, "Rubber", 40 if near else 11)
        # A cool curved reflection across each slick, terminating at its shoulder.
        crest = points[points[:, 2] > z + radius * 0.69]
        self.solid(crest, "Scale", 41 if near else 12)
        band = points[(points[:, 2] > z + radius * 0.86) & (points[:, 1] < y)]
        self.solid(band, "Pencil", 42 if near else 13)
        if plan:
            for i, t in enumerate((-0.44, 0.49)):
                a = x + t * (high[0] - low[0]) * 0.63
                self.stroke(
                    [
                        (a, y - 0.26, z + 0.15),
                        (a, y, z + radius),
                        (a, y + 0.26, z + 0.15),
                    ],
                    0.012,
                    "Ink",
                    43 + i if near else 14 + i,
                )
            return
        if not near:
            return

        def radial(r, theta):
            return (face, y + r * cos(theta), z + r * sin(theta))

        def disc(r, color, layer, n=56):
            self.cut([radial(r, tau * j / n) for j in range(n)], color, layer)

        disc(radius * 0.935, "Ink", 43)
        disc(radius * 0.846, "Rubber", 44)
        self.stroke(
            [radial(radius * 0.895, t) for t in np.linspace(0.61, 2.71, 33)],
            0.013,
            "Straw",
            45,
        )
        disc(0.222, "Phosphor", 46)
        disc(0.207, "Scale", 47)
        disc(0.169, "Rubber", 48)
        # Eight pairs of split spokes, the hexagonal lock and its inset pin.
        for j in range(8):
            a = (j + 0.5) * tau / 8
            for fork in (-1, 1):
                self.cut(
                    [
                        radial(r, a + fork * t)
                        for r, t in (
                            (0.039, 0.01),
                            (0.201, 0.143),
                            (0.201, 0.228),
                            (0.039, 0.27),
                        )
                    ],
                    "Pencil" if fork < 0 else "Phosphor",
                    49,
                )
        disc(0.063, "Scale", 50, 24)
        disc(0.048, "Tangerine", 51, 6)
        disc(0.025, "Straw", 52, 16)

    def wings(self):
        foils = self.groups["05"]
        rear = foils[foils[:, 1] > 0]
        front = foils[foils[:, 1] < 0]
        # Leave daylight between the uprights, rather than filling the rear
        # assembly with one silhouette from the diffuser to the trailing edge.
        for i, x in enumerate((-0.108, 0.108)):
            self.stroke(
                [(x, 1.77, 0.36), (x, 1.88, 0.56), (x, 2.03, 0.86)],
                0.071,
                "Rubber",
                16 + i * 0.2,
            )
        self.solid(rear[rear[:, 0] < -0.623], "Rubber", 16.4)
        self.solid(rear[rear[:, 2] > 0.82], "Scale", 17)
        self.solid(rear[rear[:, 2] > 0.96], "Rubber", 18)
        self.stroke(
            [(-0.61, 1.94, 0.87), (0, 1.90, 0.85), (0.61, 1.94, 0.87)],
            0.022,
            "Pencil",
            18.2,
        )
        self.stroke([(-0.61, 2.218, 1.06), (0.61, 2.218, 1.06)], 0.023, "Phosphor", 19)
        self.solid(rear[rear[:, 0] > 0.623], "Ink", 20)
        self.stroke(
            [(0.63, 1.911, 1.029), (0.63, 2.218, 1.042)], 0.041, "Tangerine", 20.25
        )
        self.solid(front, "Rubber", 25)
        for i, (y, z) in enumerate(((-2.51, 0.06), (-2.28, 0.093), (-2.14, 0.178))):
            self.stroke(
                [(-0.935, y, z), (0, y - 0.04, z * 0.74), (0.935, y, z)],
                0.027,
                "Pencil",
                26 + i,
            )
        self.solid(front[front[:, 0] > 0.93], "Slate", 29)
        self.stroke([(0.94, -2.35, 0.192), (0.94, -2.08, 0.232)], 0.017, "Straw", 29.25)

    def pod(self, sign, profile):
        shell = self.groups["02"]
        pod = shell[(shell[:, 0] * sign > 0.24) & (shell[:, 2] > 0.13)]
        level = 30 if sign > 0 else 21
        self.solid(pod, "Coral", level)
        self.solid(pod[pod[:, 2] > 0.38], "Tangerine", level + 1)
        self.solid(pod[pod[:, 2] > 0.548], "Straw", level + 2)
        # The scalloped aperture and the rolled upper lip are separate ink cuts.
        mouth = [
            (sign * x, y, z)
            for x, y, z in (
                (0.331, -0.037, 0.246),
                (0.33, -0.099, 0.486),
                (0.394, -0.126, 0.553),
                (0.62, -0.122, 0.546),
                (0.745, -0.101, 0.51),
                (0.716, -0.062, 0.422),
                (0.54, 0.01, 0.224),
                (0.438, 0.01, 0.206),
            )
        ]
        self.solid(np.array(mouth), "Rubber", level + 3)
        if sign > 0:
            self.stroke(
                mouth[2:4] if profile else mouth[1:5], 0.023, "Paper", level + 4
            )
        # Five tapered cooling slots engraved into the shoulder of each pod.
        for i in range(5):
            y = 0.093 + i * 0.066
            self.cut(
                [
                    (sign * 0.53, y, 0.595),
                    (sign * 0.682, y + 0.031, 0.569),
                    (sign * 0.68, y + 0.052, 0.57),
                    (sign * 0.53, y + 0.028, 0.595),
                ],
                "Ember",
                level + 4.5,
            )

    def cockpit(self, edition):
        spine = self.groups["01"]
        surround = spine[
            (spine[:, 1] > -0.31)
            & (spine[:, 1] < 0.79)
            & (spine[:, 2] > 0.596)
            & (abs(spine[:, 0]) < 0.286)
        ]
        self.solid(surround, "Rubber", 35)
        seat = self.groups["03"]
        self.solid(
            seat[
                (seat[:, 2] > 0.49)
                & (seat[:, 2] < 0.735)
                & (abs(seat[:, 0]) < 0.155)
                & (seat[:, 1] > 0.31)
            ],
            "Pencil",
            36,
        )
        if edition == 2:
            self.stroke(
                [(-0.155, 0.48, 0.72), (0, 0.61, 1.025), (0.155, 0.48, 0.72)],
                0.041,
                "Slate",
                37,
            )
        elif edition == 0:
            arch = [
                (0.171, y, z)
                for y, z in (
                    (0.51, 0.685),
                    (0.577, 0.964),
                    (0.604, 1.018),
                    (0.683, 1.018),
                    (0.717, 0.985),
                    (0.78, 0.692),
                )
            ]
            self.stroke(arch, 0.048, "Rubber", 37)
            self.stroke(arch[1:5], 0.012, "Phosphor", 38)
        else:
            # The roll hoop stays open, even when reduced to the desk display.
            hoop = [
                (0.177 * cos(t), 0.512 + 0.088 * sin(t), 0.685 + 0.346 * sin(t))
                for t in np.linspace(0, tau / 2, 27)
            ]
            self.stroke(hoop, 0.058, "Rubber", 37)
            self.stroke(hoop[1:19], 0.012, "Phosphor", 38)

    def compose(self, edition):
        plan = edition == 2
        floor = self.groups["04"]
        # A flattened contact shadow pins the car to the diagonal track.
        for i, name in enumerate(
            ("04", "Rim Rear R", "Rim Front R", "Rim Rear L", "Rim Front L")
        ):
            shadow = self.groups[name].copy()
            shadow[:, 2] = -0.055
            if name != "04":
                shadow[:, 1] = shadow[:, 1].mean() * 0.42 + shadow[:, 1] * 0.58
            self.solid(shadow, "Ink", 8 + i * 0.16)
        for sign in (-1, 1):
            for label, y, hub in (("Front", -1.598, 0.836), ("Rear", 1.63, 0.792)):
                for j, anchor in enumerate(
                    (-0.33, 0.0, 0.6 if label == "Front" else 0.21)
                ):
                    self.stroke(
                        [
                            (sign * 0.127, y + anchor, 0.356 - 0.076 * j),
                            (sign * hub, y, 0.341),
                        ],
                        0.032,
                        "Rubber",
                        9 + j * 0.22 if sign < 0 else 39 + j * 0.22,
                    )
                self.wheel(label, sign > 0, plan)
        self.wings()
        self.solid(floor, "Rubber", 18.5)
        self.solid(floor[floor[:, 2] < 0.079], "Scale", 19.5)
        self.pod(-1, edition == 0)
        self.pod(1, edition == 0)
        spine = self.groups["01"]
        self.solid(spine, "Ember", 25.5)
        self.solid(spine[spine[:, 2] > 0.142], "Tangerine", 26.5)
        dorsal = self.groups["02"]
        self.solid(dorsal[dorsal[:, 2] > 0.60], "Tangerine", 27.5)
        # Highlight the rising nose with two progressively narrower sweeps.
        tip = [
            (0, y, z)
            for y, z in (
                (-2.614, 0.085),
                (-2.36, 0.208),
                (-1.702, 0.434),
                (-1.4, 0.523),
                (-1.1, 0.574),
                (-0.78, 0.6),
                (-0.514, 0.612),
                (-0.30, 0.612),
            )
        ]
        self.solid(spine[spine[:, 1] < -0.28], "Tangerine", 28.5)
        self.cut(
            [
                (0.046, -2.548, 0.078),
                (0.173, -1.494, 0.359),
                (0.306, -0.403, 0.465),
                (0.297, -0.38, 0.208),
                (0.173, -1.494, 0.248),
            ],
            "Coral",
            28.75,
        )
        self.stroke(tip, 0.051, "Straw", 29.5)
        self.stroke(tip[1:-1], 0.016, "Paper", 29.75)
        self.cockpit(edition)

    def impress(self, sheet, edition):
        aspect = sheet.w / sheet.h
        scale = min(0.88 * aspect / self.size[0], 0.735 / self.size[1])
        center = [0.50, 0.43 if edition == 0 else 0.472]
        layers = {
            key: i for i, key in enumerate(sorted({k for _, _, k in self.cuts}), 8)
        }
        for xy, ink, layer in self.cuts:
            coords = (xy - self.center) * scale / [aspect, 1.0] + center
            sheet.shape(coords.tolist(), ink, layers[layer])


def title(sheet, ink, field, gallery):
    """Geometric lettering with open counters, cut directly into the plate."""
    glyphs = (
        [
            (0, 0),
            (0.31, 1),
            (0.63, 1),
            (0.93, 0),
            (0.66, 0),
            (0.615, 0.153),
            (0.303, 0.153),
            (0.26, 0),
        ],
        [
            (0, 0),
            (0, 1),
            (0.72, 1),
            (0.88, 0.84),
            (0.88, 0.53),
            (0.72, 0.37),
            (0.26, 0.37),
            (0.26, 0),
        ],
        [
            (0, 0),
            (0, 1),
            (0.79, 1),
            (0.79, 0.79),
            (0.26, 0.79),
            (0.26, 0.61),
            (0.72, 0.61),
            (0.72, 0.41),
            (0.26, 0.41),
            (0.26, 0.21),
            (0.79, 0.21),
            (0.79, 0),
        ],
        [
            (0, 0),
            (0.32, 0.51),
            (0, 1),
            (0.30, 1),
            (0.48, 0.70),
            (0.66, 1),
            (0.96, 1),
            (0.64, 0.51),
            (0.96, 0),
            (0.65, 0),
            (0.48, 0.30),
            (0.30, 0),
        ],
    )
    # Keep the wordmark clear of the wall rail in the low proof-room view.
    bottom, height = (0.615, 0.103) if gallery else (0.769, 0.143)
    wide = height * sheet.h / sheet.w
    for offset, path in zip((0, 1.01, 1.98, 2.85), glyphs):
        sheet.shape(
            [
                (0.067 + (offset + x + 0.185 * z) * wide, bottom + height * z)
                for x, z in path
            ],
            ink,
            5,
        )
    sheet.shape(
        [
            (0.067 + (x + 0.185 * z) * wide, bottom + height * z)
            for x, z in ((0.361, 0.359), (0.47, 0.772), (0.57, 0.359))
        ],
        field,
        6,
    )
    sheet.shape(
        [
            (0.067 + (1.01 + x + 0.185 * z) * wide, bottom + height * z)
            for x, z in (
                (0.26, 0.575),
                (0.57, 0.575),
                (0.63, 0.63),
                (0.63, 0.74),
                (0.57, 0.795),
                (0.26, 0.795),
            )
        ],
        field,
        6,
    )


def edition_print(sheet, plate, edition, bright, gallery=False):
    """One print family across the monitor, prepress sheet, outfeed and gallery."""
    _, _, field, disc, track, lettering = VIEWS[edition]
    sheet.step = 0.000028 if bright else min(0.000074, 0.000049 * sheet.w)
    margin = 0.014 if bright else 0.033
    top = 1 - margin
    bottom = 0.031 if bright else 0.083
    sheet.rect(0, 0, 1, 1, "Slate" if bright else "Paper", 0)
    sheet.rect(margin, bottom, top - margin, top - bottom, field, 1)
    sheet.disc(0.715, 0.646, 0.262, disc, 2)
    for i in range(5):
        sheet.rect(0.537, 0.664 - i * 0.042, 0.356, 0.004 + i * 0.002, field, 3)
    # The long sweeping kerb and the ruled inlay sit behind the actual bodywork.
    for i, (a, b, ink) in enumerate(
        (
            (0.34, 0.59, track),
            (0.286, 0.536, "Linen"),
            (0.26, 0.51, "Coral"),
            (0.21, 0.46, "Marine"),
        )
    ):
        sheet.shape(
            [(margin, bottom), (top, bottom), (top, b), (margin, a)], ink, 4 + i
        )
    title(sheet, lettering, field, gallery)
    plate.impress(sheet, edition)
    if not bright:
        for i, ink in enumerate(
            ("Rubber", "Marine", "Inlet", "Coral", "Tangerine", "Straw")
        ):
            sheet.rect(margin + i * 0.028, 0.03, 0.023, 0.022, ink, 1)
        for i in range(3):
            x = 0.89 + i * 0.027
            sheet.shape(
                [(x, 0.03), (x + 0.017, 0.03), (x + 0.024, 0.052), (x + 0.007, 0.052)],
                "Coral" if i == edition else "Ink",
                1,
            )
