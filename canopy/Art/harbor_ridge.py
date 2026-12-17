"""Layered coastal shoulders, wind-shaped island vegetation and distant ridgelines."""

from __future__ import annotations

from math import cos, sin, tau
from random import Random

import bpy

from campus_geom import UP, p
from harbor_mesh import put


def finishes(s):
    for i, base in enumerate(
        (
            (0.045, 0.071, 0.061),
            (0.049, 0.076, 0.064),
            (0.053, 0.081, 0.068),
            (0.057, 0.085, 0.070),
            (0.062, 0.089, 0.073),
            (0.069, 0.093, 0.076),
        )
    ):
        for band in range(3):
            fog = (0.0, 0.148, 0.327)[band]
            rgb = tuple(
                a * (1 - fog) + b * fog for a, b in zip(base, (0.251, 0.302, 0.329))
            )
            s.finish(f"Winter ridge {i}.{band}", rgb, "turf", 0.913)
    s.finish("Rock spine", (0.184, 0.164, 0.142), "stone", 0.791)
    s.finish("Douglas fir", (0.029, 0.053, 0.035), "leaf", 0.797)
    s.finish("Eucalyptus", (0.051, 0.105, 0.067), "leaf", 0.762)
    s.finish("Sage tips", (0.112, 0.148, 0.06), "leaf", 0.774)


def terrain(s):
    # Three successively cooler ridge bands. Shared topology keeps normals smooth
    # across the geological and foliage colors, even at their boundaries.
    n = 478
    levels = 47
    verts = []
    faces = []
    ids = []
    for i in range(levels):
        u = i / (levels - 1)
        for j in range(n):
            angle = tau * j / n
            r = (
                343
                + u * 739
                + 13 * sin(9 * angle + u * 2.39)
                + 8 * sin(16 * angle - u * 3.93)
            )
            x = r * cos(angle)
            y = r * sin(angle)
            edge = min(1.0, max(0.0, (r - 429) / 117))
            edge = edge * edge * (3 - 2 * edge)
            strata = sin(0.021 * x + 0.016 * y + 1.6 * sin(angle * 10))
            runoff = sin(0.066 * x - 0.041 * y + 0.436 * sin(0.092 * x))
            uplift = (
                12.4 * sin(8 * angle + u * 2.7)
                + 7 * sin(17 * angle - u * 4.8)
                + 2.7 * cos(28 * angle - u * 5.3)
            )
            spurs = 3.63 * strata + 1.19 * runoff + 0.374 * sin(0.104 * x + 0.071 * y)
            saddle = 12.5 * cos(u * 17.1 + 1.7 * sin(angle * 7) + 0.21 * strata)
            z = -6.8 + edge * (33.4 + uplift + spurs + saddle + u * 59.7)
            verts.append((x, y, z))
            if i:
                a = (i - 1) * n + j
                b = (i - 1) * n + (j + 1) % n
                faces.append((a, a + n, b + n, b))
                bank = min(2, max(0, int((r - 382.0) / 216)))
                cover = (
                    1.75
                    + 1.06 * strata
                    + 0.68 * runoff
                    + 0.65 * sin(17 * angle)
                    + 0.014 * z
                )
                ids.append(3 * max(0, min(5, int(cover))) + bank)
    data = bpy.data.meshes.new("Estuary | Coastal foothills")
    data.from_pydata(verts, [], faces)
    for i in range(6):
        for band in range(3):
            data.materials.append(s.palette[f"Winter ridge {i}.{band}"])
    data.polygons.foreach_set("use_smooth", [True] * len(faces))
    data.polygons.foreach_set("material_index", ids)
    data.update()
    put(data)
    rng = Random(219)
    # Distant fir stands use small clustered crowns with real spacing and shadows.
    for i in range(8, 28):
        for j in range(n):
            x, y, z = verts[i * n + j]
            abundance = (
                sin(0.031 * x + 0.055 * y)
                + 0.73 * sin(0.084 * x - 0.048 * y)
                + 0.471 * sin(0.12 * x)
            )
            if z < 0.5 or z > 87 or abundance < 0.455 or rng.random() > 0.72:
                continue
            a = i * n + j
            b = i * n + (j + 1) % n
            corners = (p(*verts[a]), p(*verts[a + n]), p(*verts[b + n]), p(*verts[b]))
            count = rng.randrange(3, 8)
            for k in range(count):
                u, v = rng.random(), rng.random()
                # Interpolate on the terrain's two triangles so each small tree is rooted.
                origin, left, far = (
                    (corners[0], corners[1], corners[2])
                    if k % 2
                    else (corners[0], corners[2], corners[3])
                )
                if u + v > 1:
                    u = 1 - u
                    v = 1 - v
                at = origin + (left - origin) * u + (far - origin) * v
                h = rng.uniform(1.472, 4.175)
                radius = h * rng.uniform(0.227, 0.403)
                tone = rng.choice(
                    ("Douglas fir", "Douglas fir", "Eucalyptus", "Cypress")
                )
                angle = rng.random() * tau
                rim = [
                    at + p(radius * cos(t), radius * sin(t), -0.227 * h)
                    for t in (angle + tau * m / 4 for m in range(4))
                ]
                tip = at + UP * h * 0.749 + p(0.081 * h, -0.073 * h)
                for k0, q in enumerate(rim):
                    s.polygon([q, rim[(k0 + 1) % 4], tip], tone)
    s.place("Distant maritime woodlands")


def compact_crown(s, rings, tone):
    # Keep the undulating silhouette while collapsing hidden end loops to a tip.
    verts, faces, smooth = s.mesh(tone)
    n = len(rings[1])
    first = len(verts)
    low = first + 2 * n
    high = low + 1
    verts.extend(tuple(point) for row in (rings[1], rings[-2]) for point in row)
    verts.extend(tuple(sum(row, p(0, 0)) / n) for row in (rings[0], rings[-1]))
    for j in range(n):
        a, b = first + j, first + (j + 1) % n
        smooth.extend((len(faces), len(faces) + 1, len(faces) + 2))
        faces.extend(((low, b, a), (a, b, b + n, a + n), (a + n, b + n, high)))


def bay_tree(s, rng, columnar):
    trunk_height = 5.833 if columnar else 3.933
    top = UP * trunk_height + p(0.142, -0.219)
    s.rod(p(0, 0), top, 0.186, "Coastal oak", 6, 0.061)
    for i in range(9):
        a = i * 2.39996323
        axis = p(cos(a), sin(a))
        radius = rng.uniform(0.671, 1.029) if columnar else rng.uniform(1.113, 1.682)
        height = (
            3.618 + i * 0.561 if columnar else rng.uniform(2.952, 4.496) + i * 0.176
        )
        center = axis * radius * (0.486 if columnar else 0.899) + UP * height
        s.rod(
            p(0.049, -0.081, min(trunk_height - 0.1, height * 0.481)),
            center,
            0.076,
            "Coastal oak",
            3,
            0.026,
        )
        size = radius * (0.84 if columnar else 0.928)
        upper = size * (1.927 if columnar else 1.034)
        rings = []
        phase = rng.random() * tau
        for amt, lift in (
            (0.442, -0.784),
            (1.0, -0.224),
            (0.739, 0.39),
            (0.272, 0.762),
        ):
            row = []
            for j in range(6):
                t = phase + j * tau / 6
                r = size * amt * rng.uniform(0.773, 1.271)
                row.append(
                    center
                    + p(
                        cos(t) * r,
                        sin(t) * r,
                        upper * (lift + rng.uniform(-0.178, 0.167)),
                    )
                )
            rings.append(row)
        tone = rng.choice(("Douglas fir", "Eucalyptus", "Bay", "Sage tips"))
        compact_crown(s, rings, tone)
        for j in range(8):
            origin = rings[1 + j % 2][j % 6]
            if j >= 6:
                origin = origin.lerp(rings[1 + j % 2][(j + 1) % 6], 0.531)
            t = phase + j * tau / 6
            tip = origin + p(cos(t) * 0.24, sin(t) * 0.272, 0.474)
            across = p(-sin(t), cos(t)) * 0.241
            s.polygon(
                (origin - across, tip, origin + across),
                rng.choice((tone, "Sage tips", "Bay")),
            )
