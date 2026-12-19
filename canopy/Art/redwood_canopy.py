"""Wind-shaped stands with separate leaders, drooping boughs and folded shoots."""

from math import cos, sin, tau
from random import Random

from redwood_land import UP, v

NEEDLES = (
    (0.008, 0.029, 0.019),
    (0.016, 0.057, 0.033),
    (0.024, 0.079, 0.036),
    (0.040, 0.103, 0.040),
    (0.069, 0.139, 0.045),
    (0.104, 0.190, 0.066),
    (0.147, 0.237, 0.063),
)
# Lower crown, radial spread, natural taper and lateral growth toward the light.
# Squat shore pines, western hemlocks and broad, rounded bay crowns alternate.
PROFILES = (
    (0.209, 3.126, 0.83, 0.31),
    (0.37, 3.712, 0.38, 0.84),
    (0.29, 2.764, 0.59, -0.34),
    (0.454, 3.759, 0.245, -0.77),
    (0.22, 2.591, 0.91, 0.238),
    (0.339, 3.081, 0.429, -0.347),
    (0.46, 3.662, 0.279, 0.82),
    (0.286, 3.552, 0.615, -0.65),
)


def radial(angle):
    return v(cos(angle), sin(angle))


def tone(index):
    return f"Foliage {min(6, max(0, index))}"


def leader(b, r, height, lean, near):
    """Slightly curving fluted stems carry each branch all the way to its root."""
    angle = r.uniform(0, tau)
    drift = radial(angle) * lean
    across = UP.cross(drift)

    def center(f):
        return UP * (height * f) + drift * (f * f) + across * (sin(4.5 * f) * f * 0.191)

    n = 10 if near else 6
    ring = [radial(i * tau / n) * r.uniform(0.82, 1.14) for i in range(n)]
    levels = (
        (-1.12 / height, 0.624),
        (0.015, 0.429),
        (0.077, 0.305),
        (0.22, 0.276),
        (0.48, 0.205),
        (0.736, 0.131),
        (0.978, 0.036),
    )
    if not near:
        levels = levels[::2]
    b.stack([[center(f) + d * width for d in ring] for f, width in levels], "fir bark")
    return center


def spray(b, p, q, wing, rise, shade):
    """Paired, skewed blades meet along a folded spine, with separate sun tones."""
    mid = p.lerp(q, 0.514)
    tip = mid + UP * rise
    b.add(
        (p, mid - wing, tip, mid + wing, q),
        ((0, 1, 2), (0, 2, 3), (1, 4, 2), (2, 4, 3)),
        tone(shade),
    )


def fir(b, j, sprayer=spray):
    """Visible primary branches and individually twisted sprays along the railway."""
    r = Random(23531 + 411 * j)
    start, spread, exponent, lean = PROFILES[j]
    h = r.uniform(15.7, 19.1) * (1.0 if exponent > 0.3 else 0.836)
    center = leader(b, r, h, lean, True)
    phase = r.random() * tau
    count = 49 + j % 4
    for i in range(count):
        f = (i + r.uniform(0.03, 0.91)) / count
        phase += 2.399963 + r.uniform(-0.476, 0.481)
        d = radial(phase)
        side = UP.cross(d)
        t = start + f * (0.981 - start)
        root = center(t)
        reach = spread * (1 - f**1.41) ** exponent * r.uniform(0.695, 1.061)
        reach *= 0.71 + 0.29 * min(1.0, f * 8)
        droop = r.uniform(0.064, 0.31) * reach - 0.407 * f
        knee = root + d * (reach * 0.438) - UP * (droop * 0.81)
        tip = (
            root
            + d * reach
            + side * r.uniform(-0.21, 0.19) * reach
            + UP * (r.uniform(0.056, 0.179) * reach - droop)
        )
        b.tube([root, knee, tip], max(0.019, 0.032 * reach), "fir bark", n=3)
        shade = 2 + (j in (1, 3, 6)) + int(f * 1.73) + r.choice((-1, 0, 0, 1))
        sprayer(
            b, root.lerp(knee, 0.221), tip, side * (reach * 0.223), 0.066, shade - 1
        )
        for k in range(8):
            u = 0.18 + 0.711 * (k + r.random() * 0.61) / 8
            p = (
                root.lerp(knee, u / 0.438)
                if u < 0.438
                else knee.lerp(tip, (u - 0.438) / 0.562)
            )
            arc = side * (1 if k % 2 else -1)
            axis = (
                d * (0.341 + 0.829 * u) + arc + UP * r.uniform(-0.51, 0.59)
            ).normalized()
            size = min(
                1.28, max(0.314, reach * r.uniform(0.29, 0.531) * (1.159 - 0.35 * u))
            )
            end = p + axis * size + UP * (r.uniform(-0.193, 0.183) + f * 0.095)
            wing = UP.cross(axis).normalized() * size * r.uniform(0.208, 0.368)
            hue = shade + r.choice((-1, 0, 0, 0, 1))
            sprayer(b, p, end, wing + UP * 0.071, 0.105 * size, hue)
            if k % 3 == 0:
                bud = p.lerp(end, 0.53) + UP * (0.24 * size) + wing * 1.52
                sprayer(
                    b, p.lerp(end, 0.27), bud, axis * size * 0.148, 0.09 * size, hue + 1
                )
        sprayer(
            b,
            tip - d * 0.19,
            tip + d * 0.327 + UP * 0.247,
            side * 0.123,
            0.072,
            shade + 1,
        )


def maple(b, j, close, sprayer=spray):
    """Forked bay limbs ending in layers of individually curled leaf sprays."""
    r = Random(658 + j * 67)
    h = r.uniform(5.14, 8.35)
    center = leader(b, r, h, 0.316, False)
    limbs = 10 if close else 7
    shoots = 5 if close else 3
    for k in range(limbs):
        a = k * 2.399963 + r.uniform(-0.39, 0.337)
        d = radial(a)
        side = UP.cross(d)
        f = k / (limbs - 1)
        fork = center(0.243 + 0.49 * f)
        limb = center(0.563 + 0.33 * f) + d * (h * (0.296 - 0.218 * f))
        b.rod(fork, limb, 0.074, "fir bark", n=5)
        for t in range(shoots):
            u = (t + 0.25) / shoots
            arc = side * (1 if t % 2 else -1)
            p = limb.lerp(fork, 0.35 * (1 - u))
            q = (
                p
                + (
                    d * r.uniform(0.039, 0.162)
                    + arc * r.uniform(0.059, 0.121)
                    + UP * (0.045 + 0.076 * u)
                )
                * h
            )
            b.rod(p, q, 0.038, "fir bark", n=3)
            hue = 2 + int(f * 0.82 + u * 0.846) + r.randrange(2)
            for i in range(8 if close else 5):
                axis = radial(a + 2.4 * i + r.uniform(-0.42, 0.477))
                start = q.lerp(p, 0.094 * i)
                extent = h * r.uniform(0.061, 0.144) * (0.855 if close else 1.17)
                tip = start + axis * extent + UP * r.uniform(-0.209, 0.68)
                wing = UP.cross(axis) * extent * r.uniform(
                    0.268, 0.519
                ) + UP * r.uniform(-0.146, 0.146)
                sprayer(
                    b, start, tip, wing, 0.17 * extent, hue + r.choice((-1, 0, 0, 1))
                )


def woodland(b, r, j, close):
    start, spread, exponent, lean = PROFILES[j]
    height = r.uniform(14.2, 21.7) * (1 if exponent > 0.3 else 0.813)
    center = leader(b, r, height, lean, False)
    count = 37 if close else 20
    phase = r.random() * tau
    for i in range(count):
        f = (i + 0.127) / count
        phase += 2.399963 + r.uniform(-0.379, 0.457)
        d = radial(phase)
        side = UP.cross(d)
        root = center(start + f * (0.96 - start))
        size = spread * (1 - 0.947 * f**1.23) ** exponent * r.uniform(0.71, 1.19)
        skim = r.uniform(-0.293, 0.135) * size + 0.637 * f
        mid = root + d * (size * 0.493) + UP * (skim * 0.39 - 0.137)
        end = root + d * size + UP * skim
        fan = size * (0.481 if close else 0.52)
        hue = (1 if j in (1, 3, 6) else 0) + int(f * 2.75) + r.choice((0, 1, 1, 2))
        right = mid - side * (fan * 0.714) - d * (size * 0.172)
        left = mid + side * fan + d * (size * 0.174)
        crest = mid + UP * (fan * 0.623 + 0.251)
        under = mid - UP * (fan * 0.214 + 0.174)
        b.add(
            [root, right, end, left, crest, under],
            [
                (0, 1, 4),
                (1, 2, 4),
                (2, 3, 4),
                (3, 0, 4),
                (0, 5, 1),
                (1, 5, 2),
                (2, 5, 3),
                (3, 5, 0),
            ],
            tone(hue),
            [UP - d, -side + UP * 0.33, d + UP * 0.56, side + UP * 0.36, UP, -UP],
        )
        if close:
            for s in (-1, 1):
                bud = (
                    mid
                    + side * (fan * s * 1.17)
                    + d * size * r.uniform(-0.067, 0.465)
                    + UP * r.uniform(-0.114, 0.443)
                )
                spray(
                    b,
                    root.lerp(mid, 0.72),
                    bud,
                    (d - side * s * 0.235) * size * 0.214,
                    0.274,
                    hue + r.choice((-1, 0, 1)),
                )
        elif i % 2 == 0:
            spray(b, mid, end + side * fan * 0.751, side * 0.325, 0.531, hue + 1)


def headland(b, r, j, tier):
    """Open, layered branches retain a broken silhouette against the sky."""
    start, spread, exponent, lean = PROFILES[j]
    h = r.uniform(13.45, 22.94) * (1.0 if exponent > 0.4 else 0.77)
    shift = radial(r.random() * tau) * lean
    # The trunk leans with the foliage so even the highest spray has support.
    b.stack(
        [
            [shift * f + radial(i * tau / 3) * w + UP * z for i in range(3)]
            for f, z, w in ((0, -1.7, 0.446), (1, h, 0.079))
        ],
        "fir bark",
    )
    count = 15 if tier == 2 else 8
    phase = r.random() * tau
    for i in range(count):
        f = (i + r.uniform(0.091, 0.693)) / count
        phase += 2.399963 + r.uniform(-0.414, 0.387)
        d = radial(phase)
        side = UP.cross(d)
        z = h * (start + f * (0.916 - start))
        origin = shift * ((z + 1.7) / (h + 1.7)) + UP * z
        reach = spread * (1 - 0.737 * f**1.34) ** exponent * r.uniform(0.816, 1.21)
        fall = UP * (reach * r.uniform(-0.27, 0.14) + 0.51 * f)
        mid = origin + d * (0.411 * reach) + fall * 0.51
        tip = origin + d * reach + fall
        crest = mid + UP * (h / count * 1.01 + 0.12 * reach)
        left = mid + side * (reach * 0.636) + UP * r.uniform(-0.53, 0.174)
        right = (
            mid
            - side * (reach * 0.586)
            + d * (reach * 0.217)
            - UP * r.uniform(0.137, 0.622)
        )
        key = 1 + int(f * 1.79) + (j in (1, 3, 6)) + r.randrange(2)
        b.add(
            [origin, right, tip, left, crest],
            [(0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)],
            tone(key),
            [UP - d, -side + UP * 0.45, d + UP * 0.49, side + UP * 0.33, UP],
        )
        # Thin secondary buds on the distant ridges without affecting the
        # main crown, stem, random sequence or placement of any tree.
        if tier == 2 and i % 5 == 1:
            bud = tip.lerp(left, 0.31) + UP * (reach * 0.358)
            b.add(
                (mid, tip, left, bud), [(0, 1, 3), (1, 2, 3), (2, 0, 3)], tone(key + 1)
            )


def cedar(b, j, tier):
    r = Random(94776 + j * 79 + tier)
    if tier < 2:
        woodland(b, r, j, tier == 0)
    else:
        headland(b, r, j, tier)
