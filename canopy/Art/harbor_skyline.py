"""Layered streetside architecture for the estuary. All dimensions in metres."""

from __future__ import annotations

from math import cos, pi, sin
from random import Random

from campus_geom import UP, X, Y, p

SKY = ("Glass low", "Glass shadow", "Glass tide", "Glass air", "Glass haze")
ROOM = ("Room amber", "Room task", "Room honey", "Room frost", "Room warm")


def finishes(s):
    for name, color in zip(
        SKY,
        (
            (0.027, 0.049, 0.061),
            (0.047, 0.079, 0.094),
            (0.076, 0.112, 0.127),
            (0.105, 0.158, 0.178),
            (0.146, 0.205, 0.226),
        ),
    ):
        s.finish(name, color, "metal", 0.311, 0.439)
    for name, color, glow in zip(
        ROOM,
        (
            (0.509, 0.299, 0.117),
            (0.447, 0.417, 0.312),
            (0.623, 0.414, 0.207),
            (0.229, 0.308, 0.342),
            (0.377, 0.224, 0.117),
        ),
        (0.39, 0.191, 0.487, 0.186, 0.223),
    ):
        s.finish(name, color, "glow", glow=glow)
    s.finish("Lintel", (0.151, 0.126, 0.103), "stone", 0.617)
    s.finish("Bearing", (0.076, 0.083, 0.086), "metal", 0.446, 0.714)
    s.finish("Pale flint", (0.428, 0.387, 0.336), "stone", 0.632)
    s.finish("Copper patina", (0.088, 0.185, 0.165), "metal", 0.521, 0.556)
    s.finish("Blue slate", (0.079, 0.094, 0.121), "metal", 0.432, 0.603)
    s.finish("Cornice", (0.477, 0.416, 0.342), "stone", 0.654)
    s.finish("Ceramic", (0.239, 0.164, 0.123), "stone", 0.735)
    s.finish("Terra", (0.212, 0.074, 0.036), "stone", 0.759)
    s.finish("Portland", (0.361, 0.311, 0.257), "stone", 0.721)


def panel(s, at, across, width, height, finish):
    x = across * (width * 0.5)
    z = UP * (height * 0.5)
    s.polygon((at - x - z, at + x - z, at + x + z, at - x + z), finish)


def volume(
    s,
    rng,
    origin,
    w,
    d,
    levels,
    base_floor,
    total,
    style,
    wall,
    trim,
    glass,
    masks,
    tower=False,
):
    """Project masonry from a recessed curtain wall. The glass never sits on a pier face."""
    fh = 3.47
    h = fh * levels
    horizontal = style in (0, 3, 6, 9, 12)
    reveal = 0.32 if not tower else 0.246
    s.box(origin + UP * (h * 0.5), w - reveal * 2, d - reveal * 2, h - 0.014, glass)
    # Continuous spandrels, deep cornices and occasional projecting terraces.
    for j in range(levels):
        floor = base_floor + j
        slab = 0.412 if tower else 0.788
        is_belt = floor == 0 or (horizontal and floor % 4 == 0)
        if not tower and style % 3 == 1:
            slab = 1.032
        extent = 0.414 if is_belt else (0.116 if horizontal else -0.111)
        z = origin + UP * (j * fh + slab * 0.5)
        s.box(z, w + extent, d + extent, slab, wall if not is_belt else trim)
        if is_belt:
            s.box(
                origin + UP * (j * fh + slab + 0.061),
                w + extent + 0.096,
                d + extent + 0.096,
                0.128,
                "Bearing",
            )
    crown = origin + UP * h
    s.box(crown - UP * 0.149, w + 0.213, d + 0.213, 0.322, trim)
    s.box(crown + UP * 0.066, w + 0.061, d + 0.061, 0.123, "Blue slate")
    for turn in range(4):
        angle = turn * pi * 0.5
        u = p(cos(angle), sin(angle))
        front = p(sin(angle), -cos(angle))
        width, depth = (w, d) if turn % 2 == 0 else (d, w)
        columns = max(3, round(width / (2.55 if tower else 2.71)))
        bay = (width - 0.77) / columns
        midpoint = origin + front * (depth * 0.5)
        recess = midpoint - front * (reveal - 0.018)
        profile = wall if not tower else trim
        # The rhythm of structural bays differs from that of the window mullions.
        for j in range(columns + 1):
            shift = bay * (j - columns / 2)
            structural = j in (0, columns) or (not horizontal and (j + style) % 3 == 0)
            breadth = (
                (0.372 if tower else 0.526)
                if structural
                else (0.082 if tower else 0.194)
            )
            front_set = 0.028 if structural else -0.082
            s.box(
                midpoint + u * shift - front * 0.12 + UP * h * 0.5,
                breadth,
                reveal * 2 + front_set,
                h,
                profile if structural else "Bearing",
                angle,
            )
            if structural and levels > 6 and not horizontal:
                s.box(
                    midpoint + u * shift + front * 0.122 + UP * (h * 0.504),
                    0.113,
                    0.264,
                    h * 0.958,
                    trim,
                    angle,
                )
        for floor_index in range(levels):
            floor = base_floor + floor_index

            center = recess + UP * (floor_index * fh + 1.958)
            window_height = 2.536 if tower else 1.981
            sky = max(
                0, min(4, int(4.44 * floor / total) + rng.choice((0, 0, 0, 1, -1)))
            )
            panel(s, center, u, width - 0.841, window_height, SKY[sky])
            if not tower:
                s.box(
                    midpoint + UP * (fh * floor_index + 0.871),
                    width - 0.359,
                    0.308,
                    0.167,
                    trim,
                    angle,
                )
            elif horizontal and floor % 3 == 1:
                s.box(
                    midpoint + UP * (fh * floor_index + 0.565),
                    width - 0.22,
                    0.543,
                    0.124,
                    wall,
                    angle,
                )
            # Lit work bays use narrow, irregular glimpses of warm ceilings and blinds.
            # Other bays show darker glass and occasional vertical partitions.
            bays = masks[turn][floor]
            mode = (floor + turn * 3 + style) % 7
            for j in range(columns):
                rel = (j - (columns - 1) * 0.5) * bay
                at = center + u * rel + front * 0.013
                key = bays[min(len(bays) - 1, j * len(bays) // columns)]
                if rng.random() < 0.297:
                    val = max(0, min(4, sky + rng.choice((-1, 1))))
                    panel(s, at, u, bay * 0.813, window_height * 0.93, SKY[val])
                if key is not None and rng.random() < (
                    0.61 if mode not in (2, 4) else 0.138
                ):
                    extent = rng.uniform(0.458, 0.813) * bay
                    height = (
                        rng.uniform(0.293, 0.793)
                        if tower
                        else rng.uniform(0.383, 1.136)
                    )
                    spot = (
                        at + UP * (window_height * 0.367 - height * 0.3) + front * 0.015
                    )
                    tone = rng.choice(ROOM)
                    panel(s, spot, u, extent, height, tone)
                    panel(s, spot + front * 0.014, u, 0.084, height + 0.017, "Bearing")
                    if mode in (0, 1, 5):
                        panel(
                            s,
                            spot + front * 0.026 - UP * height * 0.267,
                            u,
                            extent,
                            0.071,
                            "Lintel",
                        )
                elif mode in (1, 4) and j % 2:
                    panel(
                        s,
                        at + UP * (window_height * 0.279) + front * 0.012,
                        u,
                        bay * 0.764,
                        window_height * 0.371,
                        "Lintel" if not tower else "Glass shadow",
                    )
                if j % 2 == style % 2 or not tower:
                    panel(
                        s,
                        at + front * 0.075,
                        u,
                        0.065 if tower else 0.088,
                        window_height,
                        "Bearing",
                    )
            if not tower and floor > 0 and (floor + turn + style) % 3 == 1:
                # Shallow balconies with real soffits, rail and shaded side cheeks.
                side = -1 if (floor + turn) % 2 else 1
                q = (
                    midpoint
                    + u * (width * 0.198 * side)
                    + UP * (floor_index * fh + 0.638)
                )
                balcony = min(5.399, width * 0.413)
                s.box(q + front * 0.289, balcony, 1.011, 0.172, trim, angle)
                s.box(
                    q + front * 0.731 + UP * 0.557,
                    balcony,
                    0.079,
                    0.869,
                    "Blue steel",
                    angle,
                )
                s.box(
                    q + front * 0.746 + UP * 1.013,
                    balcony + 0.092,
                    0.118,
                    0.089,
                    "Steel",
                    angle,
                )
                for side in (-1, 1):
                    s.box(
                        q + u * (side * balcony * 0.483) + front * 0.315 + UP * 0.537,
                        0.146,
                        0.838,
                        1.069,
                        wall,
                        angle,
                    )
        if base_floor == 0:
            s.box(
                midpoint + UP * 3.283 + front * 0.188,
                width - 0.664,
                0.901,
                0.302,
                trim,
                angle,
            )
            if turn in (0, 2):
                at = midpoint + front * 0.591
                s.box(
                    at + UP * 3.191, width * 0.431, 1.417, 0.157, "Copper patina", angle
                )
                s.box(
                    at + front * 0.686 + UP * 3.144,
                    width * 0.397,
                    0.099,
                    0.113,
                    "Room honey",
                    angle,
                )
                for side in (-1, 1):
                    q = at + u * side * width * 0.201 + front * 0.466
                    s.box(q + UP * 1.566, 0.159, 0.168, 3.126, "Bearing", angle)


def rooftop(s, rng, q, w, d, index, wall, high):
    h = rng.uniform(1.857, 3.249) if not high else rng.uniform(2.437, 5.447)
    width = w * (0.37 if index % 3 else 0.531)
    depth = d * 0.47
    house = q + p(0.11 * w, 0.083 * d)
    s.box(house + UP * h * 0.5, width, depth, h, "Bearing")
    for i in range(4):
        s.box(
            house + UP * (0.219 + i * 0.205) * h,
            width + 0.13,
            depth + 0.13,
            0.179,
            wall,
        )
    s.box(house + UP * (h + 0.13), width + 0.354, depth + 0.361, 0.276, "Blue slate")
    for i in range(2 if high else 3):
        at = q + p((i - 0.731) * w * 0.184, -d * 0.301, 0.464)
        s.box(at, w * 0.129, d * 0.156, 0.834, "Granite")
        s.disc(at + UP * 0.494, w * 0.052, 0.173, "Iron", 8)
        s.disc(at + UP * 0.577, w * 0.036, 0.008, "Steel", 8)
    if high:
        if index % 3 == 0:
            # Tapered fin and paired aerials give this tower a distinct silhouette.
            a = house + UP * (h + 0.227)
            b = a + UP * 6.524
            lo = [
                a + p(x * width * 0.433, y * depth * 0.423)
                for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))
            ]
            hi = [
                b + p(x * width * 0.167, y * depth * 0.172)
                for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))
            ]
            s.solid(lo, hi, "Copper patina")
            for start, end in zip(lo, hi):
                s.beam(start, end, 0.176, 0.183, "Pale flint")
            h += 6.74
        if index % 3 != 1:
            q0 = house + UP * h
            s.rod(q0, q0 + UP * 8.859, 0.176, "Steel", 7, 0.076)
            s.disc(q0 + UP * 8.943, 0.121, 0.254, "Brake", 7)
        else:
            for j in (-1, 1):
                s.box(
                    q + p(j * w * 0.438, 0, 1.033), 0.211, d * 0.893, 2.139, "Bearing"
                )
                s.box(
                    q + p(j * w * 0.438, 0, 2.166), 0.303, d * 0.903, 0.127, "Room task"
                )
    elif index % 3 == 1:
        # Wooden roof water tower on diagonal steel legs.
        t = q + p(-w * 0.283, d * 0.158)
        for sign in (-1, 1):
            for side in (-1, 1):
                s.beam(
                    t + p(sign * 1.296, side * 1.061, 0),
                    t + p(sign * 0.846, side * 0.903, 1.983),
                    0.154,
                    0.164,
                    "Bearing",
                )
        s.disc(t + UP * 3.109, 1.417, 2.525, "Coastal oak", 14)
        for z in (2.116, 3.284, 4.145):
            s.disc(t + UP * z, 1.462, 0.103, "Iron", 14)
        s.disc(t + UP * 4.728, 1.57, 0.82, "Copper patina", 14, 0.144)


def blocks(s, rng, floors, width, depth, finish, high=False):
    # Keep one random stream for the town plan and an independent one for detail.
    skin = rng.choice(("Daylight", "Facade blue", "Carriage", "Tower glass"))
    masks = []
    for turn in range(4):
        count = round((width if not turn % 2 else depth) / (4.148 if high else 3.151))
        masks.append(
            [
                [
                    rng.choice(ROOM[:3])
                    if rng.random() < (0.193 if high else 0.284)
                    else None
                    for _ in range(count)
                ]
                for _ in range(floors)
            ]
        )
    detail = Random(round(779 * width + 613 * depth))
    style = (floors + round(width * 4.2)) % 13
    if high:
        style = {12: 2, 16: 3, 19: 5, 23: 6, 14: 10, 17: 11}[floors]
    wall = finish
    if high:
        wall = detail.choice(
            ("Pale flint", "Blue slate", "Copper patina", "Portland", "Bearing")
        )
    trim = detail.choice(
        ("Copper patina", "Pale flint", "Bearing", "Lintel", "Ceramic", "Blue steel")
    )
    if high and floors in (16, 23):
        wall, trim = "Pale flint", "Portland" if floors == 16 else "Copper patina"
    if not high and floors in (6, 7):
        trim = "Terra" if width < 17.3 else "Ceramic"
    w, d = width - 0.869, depth - 0.886
    if high:
        base = detail.randint(2, 4)
        head = detail.randint(2, 4)
        tower = floors - base - head
        bulk = detail.uniform(0.776, 0.927)
        sections = [
            (base, 1.0, 1.0, 0.0, 0.0),
            (tower, bulk, detail.uniform(0.809, 0.916), -0.019, 0.023),
            (head, bulk * detail.uniform(0.673, 0.873), 0.746, 0.028, 0.068),
        ]
    elif floors >= 6:
        sections = [(floors - 2, 1.0, 1.0, 0.0, 0.0), (2, 0.844, 0.808, 0.013, 0.046)]
    else:
        sections = [(floors, 1.0, 1.0, 0.0, 0.0)]
    level = 0
    for part, (count, xscale, yscale, x, y) in enumerate(sections):
        q = p(w * x, d * y, level * 3.47)
        volume(
            s,
            detail,
            q,
            w * xscale,
            d * yscale,
            count,
            level,
            floors,
            style,
            wall if part else finish,
            trim,
            skin,
            masks,
            high and part != 0,
        )
        if high and floors in (16, 23, 19) and part == 1:
            # Raised corner shafts and slender vertical flutes interrupt curtain-wall grids.
            for xsign in (-1, 1):
                for ysign in (-1, 1):
                    edge = q + p(
                        (w * xscale / 2 - 0.397) * xsign,
                        (d * yscale / 2 - 0.387) * ysign,
                        0,
                    )
                    end = edge + UP * (count * 3.47 + 1.339)
                    s.beam(edge, end, 1.193, 1.112, wall)
                    s.box(end, 1.269, 1.257, 0.316, trim)
                    if floors == 23:
                        s.beam(
                            edge + X * xsign * 0.587,
                            end + X * xsign * 0.587,
                            0.131,
                            0.259,
                            "Room task",
                        )
                        s.beam(
                            edge + Y * ysign * 0.545,
                            end + Y * ysign * 0.545,
                            0.171,
                            0.144,
                            "Pale flint",
                        )
        level += count
    rooftop(
        s,
        detail,
        q + UP * (count * 3.47 + 0.112),
        w * xscale,
        d * yscale,
        style,
        wall,
        high,
    )


def mill(s, rng):
    # Keep the repeated saw shops in place but vary clerestories, canopies and eaves.
    brick = rng.choice(("Stack 0", "Stack 1", "Stack 2"))
    activity = [
        rng.choice(("Daylight", "Daylight", "Facade blue", "Window amber"))
        for _ in range(42)
    ]
    seed = sum(i * 5 for i, k in enumerate(activity) if k == "Window amber") + 3 * len(
        brick
    )
    detail = Random(seed)
    mode = seed % 3
    w, d, h = 22.613, 17.386, detail.uniform(7.84, 10.266)
    s.box(p(0, 0, h * 0.5), w - 0.52, d - 0.54, h, brick, bevel=0.083)
    s.box(p(0, 0, 0.365), w + 0.343, d + 0.319, 0.73, "Spall")
    for side in (-1, 1):
        for i in range(7):
            at = p((i - 3) * 3.156, side * (d * 0.5 - 0.231), 4.27)
            s.box(at, 2.772, 0.129, 5.881, "Bearing")
            for j in (-1, 0, 1):
                q = at + UP * j * 1.729 + Y * side * 0.088
                mat = activity[(21 if side > 0 else 0) + 3 * i + j + 1]
                s.box(
                    q,
                    2.521,
                    0.072,
                    1.631,
                    "Glass shadow" if mat == "Window amber" else mat,
                )
                if mat == "Window amber":
                    s.box(
                        q + Y * side * 0.049 + UP * 0.366,
                        2.446,
                        0.021,
                        0.41,
                        "Room amber",
                    )
            for x in (-0.641, 0.641):
                s.box(at + Y * side * 0.151 + X * x, 0.079, 0.081, 5.627, "Steel")
            s.box(at + X * 1.512 + Y * side * 0.127, 0.341, 0.426, h - 1.621, "Stack 3")
            s.box(at + Y * side * 0.273 - UP * 2.761, 2.814, 0.347, 0.192, "Ashlar")
        for i in range(5):
            q = p(side * (w * 0.5 - 0.168), (i - 2) * 3.366, 3.54)
            s.box(q, 0.194, 2.831, 6.826, "Blue steel")
            s.box(q + X * side * 0.131 + UP * 2.437, 0.113, 2.614, 1.178, "Glass low")
            for step in (0, 1, 2, 3, 4):
                s.box(
                    q + X * side * 0.108 + UP * (step * 0.851 - 2.25),
                    0.086,
                    2.746,
                    0.072,
                    "Steel",
                )
        s.box(p(0, side * (d / 2 + 0.63), 3.619), w, 1.831, 0.172, "Blue slate")
        s.box(
            p(0, side * (d / 2 + 0.51), h - 0.344),
            w + 0.147,
            0.386,
            0.421,
            "Slate grey",
        )
        for i in range(6):
            q = p((i - 2.5) * 3.441, side * (d * 0.5 + 0.485), 3.419)
            s.beam(
                q + Y * side * 0.823,
                q - Y * side * 0.643 - UP * 0.871,
                0.074,
                0.114,
                "Iron",
            )
            s.box(q + Y * side * 0.793, 0.834, 0.137, 0.077, "Room warm")
    bays = 2 if mode == 1 else 3 if mode == 2 else 1
    for i in range(bays):
        x = (i - (bays - 1) / 2) * w / bays
        width = w / bays
        lift = 1.832 if mode != 2 else 2.549
        ridge = p(x - 0.133 * width, 0, h + lift)
        for sign in (-1, 1):
            low = p(x + sign * width / 2, 0, h)
            s.beam(
                low,
                ridge,
                d + 0.526 + sign * 0.031,
                0.179,
                "Blue slate" if sign == 1 else "Tower glass",
            )
            for j in range(-4, 5):
                s.beam(low + Y * j * 2.1, ridge + Y * j * 2.1, 0.089, 0.224, "Steel")
            for y in (-d * 0.5, d * 0.5):
                a = p(x - 0.133 * width, y, h)
                s.polygon(
                    [a, low + Y * y, ridge + Y * y]
                    if y * sign < 0
                    else [a, ridge + Y * y, low + Y * y],
                    "Stack 2",
                )
    q = p(w * 0.417, d * 0.358)
    if mode != 1:
        height = detail.uniform(13.779, 17.419)
        s.disc(q + UP * height * 0.5, 0.871, height, "Stack 3", 16, 0.614)
        for z in (height * 0.735, height - 0.819, height - 0.142):
            s.disc(q + UP * z, 0.709, 0.216, "Ashlar", 16)
    else:
        for i in range(3):
            s.box(
                p(-4 + i * 3.722, 0, h + 1.193),
                2.773,
                6.663,
                2.13,
                "Steel",
                bevel=0.064,
            )
