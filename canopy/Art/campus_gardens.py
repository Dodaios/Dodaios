"""Architectural garden edges, integrated seating and an olive-tree salon."""

from __future__ import annotations

from math import ceil, cos, radians, sin, tau

from campus_geom import UP, arc, circle, p, rounded


def ring(center, radius, count=128):
    return arc(center, radius, 0, tau, count)[:-1]


def round_table(s, at, radius, height, surface="Birch"):
    s.disc(at + UP * 0.025, radius * 0.53, 0.05, "Pewter", 28, radius * 0.46)
    s.disc(at + UP * (height * 0.49), 0.079, height - 0.064, "Bronze", 16, 0.057)
    s.disc(at + UP * (height - 0.076), radius * 0.47, 0.055, "Brass", 28, radius * 0.48)
    s.disc(at + UP * (height - 0.031), radius, 0.062, surface, 48, radius - 0.006)
    s.disc(at + UP * (height - 0.055), radius + 0.003, 0.013, "Champagne", 48)


def collar(s, center, r, start, end, outer, inner, height, glass):
    n = ceil((end - start) * r / 0.29)
    loop = abs(end - start - tau) < 1e-5
    path = arc(center, r, start, end, n)
    if loop:
        path = path[:-1]
    for dx, w, h, m, z in (
        (outer, 0.29, height, "Pine", height / 2),
        (outer + 0.14, 0.042, 0.083, "Bronze", 0.066),
        (outer + 0.155, 0.026, 0.018, "Lightstrip", 0.108),
        (outer, 0.356, 0.049, "Birch", height - 0.02),
        (outer + 0.18, 0.027, 0.014, "Brass", height - 0.023),
        (inner, 0.143, height - 0.04, "Pewter", (height - 0.04) / 2),
    ):
        section = path
        if not loop and m == "Birch":
            section = [
                path[0].lerp(path[1], 0.072),
                *path[1:-1],
                path[-1].lerp(path[-2], 0.072),
            ]
        s.band(section, w, h, m, dx=dx, dz=z, bevel=0.007, loop=loop)
    if glass:
        s.film(path, height + 0.015, height + 0.75, "Bridge glass", loop=loop)
        s.sweep(
            path,
            circle(0.024, 8),
            "Champagne",
            dz=height + 0.763,
            smooth=True,
            loop=loop,
        )
        for t in range(ceil((end - start) * r / 1.53) + (0 if loop else 1)):
            a = start + (end - start) * t / ceil((end - start) * r / 1.53)
            base = center + p(cos(a), sin(a)) * r
            s.rod(base + UP * height, base + UP * (height + 0.765), 0.019, "Pewter", 8)
            s.disc(base + UP * (height + 0.053), 0.040, 0.095, "Brass", 10)
    if abs(inner - outer) > 0.20:
        s.band(
            path,
            abs(inner - outer) - 0.108,
            0.215,
            "Loam",
            dx=(outer + inner) * 0.5,
            dz=0.112,
        )
        for angle in (start, end):
            u = p(cos(angle), sin(angle))
            s.beam(
                center + u * (r + inner) + UP * 0.15,
                center + u * (r + outer) + UP * 0.15,
                0.145,
                0.30,
                "Pine",
                bevel=0.015,
            )


def redwood(s):
    s.group = "Sequoia island"
    center = p(-13, 2)
    s.disc(center + UP * 0.11, 5.92, 0.22, "Loam", 128)
    collar(s, center, 5.98, 0, tau, 0, -0.118, 0.42, True)
    outer = ring(center, 6.248)
    s.band(outer, 0.062, 0.010, "Brass", dz=0.002, loop=True)
    s.band(outer, 0.026, 0.008, "Joint", dx=0.097, dz=0.002, loop=True)
    # Benches float on inset blackened saddles. Each board follows the radius.
    for a, b in ((123, 155), (176, 230), (235, 266), (316, 349), (0, 31)):
        a, b = radians(a), radians(b)
        path = arc(center, 6.404, a, b, ceil((b - a) * 23))
        for dx in (-0.193, -0.065, 0.065, 0.193):
            s.band(path, 0.116, 0.079, "Birch", dx=dx, dz=0.437, bevel=0.011)
        s.band(path, 0.454, 0.073, "Honey", dz=0.364, bevel=0.012)
        for q in arc(center, 6.39, a + 0.047, b - 0.047, ceil((b - a) * 3.9)):
            d = (q - center).normalized()
            s.beam(
                q - d * 0.187 + UP * 0.177,
                q + d * 0.187 + UP * 0.177,
                0.104,
                0.34,
                "Iron",
                bevel=0.009,
            )
    # Brass medallions set out the quarter points in the walk.
    for a in range(0, 360, 15):
        u = p(cos(radians(a)), sin(radians(a)))
        for t in (6.815, 6.88, 6.945):
            s.disc(center + u * t + UP * 0.003, 0.017, 0.007, "Brass", 8)


def couch(s, center, a, b):
    a, b = radians(a), radians(b)
    n = max(1, round((b - a) * 3.27 / 0.94))
    axis = arc(center, 3.285, a, b, 5 * n)
    # Raised timber plinth, bronze reveal and oak back shell.
    s.band(axis, 0.98, 0.209, "Walnut", dz=0.15, bevel=0.035)
    s.band(axis, 0.87, 0.086, "Bronze", dz=0.05, bevel=0.018)
    s.band(axis, 0.061, 0.55, "Honey", dx=0.45, dz=0.486, bevel=0.012)
    s.band(axis, 0.022, 0.021, "Lightstrip", dx=-0.49, dz=0.136)
    for j in range(n):
        low = a + (b - a) * j / n + 0.003
        high = a + (b - a) * (j + 1) / n - 0.003
        segment = arc(center, 3.285, low, high, 6)
        fabric = "Clementine" if j % 4 else "Amber"
        s.sweep(
            segment,
            rounded(0.876, 0.236, 0.071, 4),
            fabric,
            dx=-0.05,
            dz=0.374,
            smooth=True,
        )
        s.sweep(
            segment,
            rounded(0.245, 0.611, 0.084, 4),
            fabric,
            dx=0.298,
            dz=0.680,
            smooth=True,
        )
        # Welt cord and a contrasting edge stitched into each segment.
        s.sweep(segment, circle(0.009, 6), "Paprika", dx=-0.487, dz=0.406, smooth=True)
        s.sweep(segment, circle(0.008, 6), "Amber", dx=0.19, dz=0.887, smooth=True)
    for ang in (a, b):
        u = p(cos(ang), sin(ang))
        s.box(
            center + u * 3.23 + UP * 0.516,
            0.866,
            0.119,
            0.237,
            "Paprika",
            ang,
            r=0.056,
            bevel=0.028,
        )


def olive(s):
    s.group = "Citrus salon"
    center = p(12, 1)
    # The central tree is surrounded by a low open-front seating crescent.
    s.disc(center + UP * 0.11, 1.606, 0.22, "Loam", 72)
    s.band(
        ring(center, 1.64, 72), 0.116, 0.315, "Honey", dz=0.158, bevel=0.018, loop=True
    )
    s.band(ring(center, 1.702, 72), 0.023, 0.018, "Brass", dz=0.277, loop=True)
    for a, b in ((-48, 36), (38, 133), (135, 224)):
        couch(s, center, a, b)
    for a, b in ((-57, 53), (66, 163), (176, 226)):
        lo, hi = radians(a), radians(b)
        collar(s, center, 5.40, lo, hi, 0, -0.874, 0.35, True)
        path = arc(center, 4.117, lo, hi, ceil((hi - lo) * 17))
        for k in range(3):
            h = 0.115 * (k + 1)
            s.band(path, 0.249, h, "Pine", dx=(k - 1) * 0.251, dz=h * 0.5, bevel=0.013)
            s.band(
                path, 0.021, 0.018, "Brass", dx=(k - 1) * 0.251 - 0.107, dz=h - 0.006
            )
        s.band(path, 0.038, 0.010, "Brass", dx=1.604, dz=0.002)
    table = center + p(-0.017, -2.86)
    round_table(s, table, 0.744, 0.612)
    for x, y in ((-0.23, 0.16), (0.28, -0.11)):
        s.disc(table + p(x, y, 0.617), 0.11, 0.010, "Porcelain", 16)
        s.disc(table + p(x, y, 0.665), 0.054, 0.090, "Porcelain", 16, 0.067)
        s.disc(table + p(x, y, 0.711), 0.058, 0.003, "Espresso", 16)
    for angle in (-143, -38):
        rad = radians(angle)
        pos = table + p(cos(rad), sin(rad)) * 1.16
        s.disc(pos + UP * 0.21, 0.289, 0.415, "Honey", 24, 0.267)
        s.disc(pos + UP * 0.44, 0.306, 0.122, "Amber", 28, 0.307)
        s.disc(pos + UP * 0.422, 0.309, 0.016, "Paprika", 28)
    # Let the floor joints remain visible between the rings.
    for radius in (4.72, 5.64):
        stripe = arc(center, radius, radians(227), radians(302), 32)
        s.band(stripe, 0.036, 0.008, "Brass", dz=0.002)


def build(s):
    redwood(s)
    olive(s)
