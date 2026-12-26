"""A mature olive with a hand-shaped scaffold and opposing lanceolate leaves."""

from __future__ import annotations

from math import cos, pi, sin, tau
from random import Random

from garden_mesh import Mesh, Z, curve, flakes, frame, p, radial, right, sample


def limb(mesh, rng, line, radii, count, jitter=0.14, twist=0.76):
    palette = mesh.tones("Olive bark")
    shell = []
    across = None
    channels = [rng.uniform(-1, 1) for _ in range(count)]
    variation = [rng.choice((0, 0, -1, 1)) for _ in range(count)]
    phase = rng.uniform(0, tau)
    for i, (center, radius) in enumerate(zip(line, radii)):
        t = i / (len(line) - 1)
        across, up = frame(line, i, across)
        ring = []
        for j in range(count):
            angle = tau * j / count + phase + twist * t + 0.129 * sin(4 * t + phase)
            lobes = sin(angle * 5.11 + t * 0.7) * 0.53 + sin(angle * 3.03) * 0.418
            fraction = 1 + (lobes + channels[j] * 0.812) * jitter
            ring.append(
                center + (across * cos(angle) + up * sin(angle)) * fraction * radius
            )
        shell.append(ring)

    def shade(i, j):
        layer = 3 + variation[j] + round(channels[j] * 1.47)
        return palette[max(0, min(6, layer + rng.choice((0, 0, 0, 0, 1, -1))))]

    mesh.loft(shell, shade)
    if count >= 13:
        flakes(mesh, Random(round(line[-1].x * 5811)), shell, palette, 0.008, 3)
    if count > 14:
        for j in range(0, count, 4):
            path = [r[j].lerp(r[(j + 1) % count], 0.392) for r in shell]
            mesh.tube(
                path, [max(0.004, r * 0.078) for r in radii], palette[2 + j % 3], 5
            )


def scaffold(x, y, z):
    return p(1.136 * x, 1.083 * y, 1.287 * z)


def rootstock(mesh, rng, base):
    stem = [
        base + scaffold(*q)
        for q in (
            (0, 0, -0.068),
            (0.055, -0.023, 0.135),
            (0.048, -0.019, 0.303),
            (-0.065, 0.024, 0.505),
            (-0.138, 0.039, 0.71),
            (-0.124, 0.068, 0.92),
            (-0.046, 0.092, 1.05),
            (0.121, 0.126, 1.26),
            (0.155, 0.111, 1.47),
            (0.011, 0.105, 1.731),
            (-0.135, 0.234, 2.079),
            (-0.083, 0.311, 2.307),
        )
    ]
    sizes = (
        0.386,
        0.347,
        0.274,
        0.251,
        0.264,
        0.216,
        0.239,
        0.193,
        0.181,
        0.159,
        0.128,
        0.09,
    )
    limb(mesh, rng, stem, sizes, 26, 0.219, 1.336)
    for i in range(8):
        angle = i * tau / 8 + rng.uniform(-0.26, 0.251)
        axis = radial(angle)
        side = Z.cross(axis) * rng.uniform(-0.282, 0.282)
        reach = rng.uniform(0.843, 1.492)
        start = stem[rng.randrange(2, 5)]
        end = base + axis * reach + side * 0.497 - Z * 0.057
        path = curve(
            start,
            base + axis * 0.326 + side * 0.627 + Z * 0.141,
            base + axis * (reach * 0.86) + side + Z * 0.211,
            end,
            7,
        )
        limb(
            mesh,
            rng,
            path,
            [0.161, 0.153, 0.144, 0.103, 0.071, 0.061, 0.049, 0.022],
            9,
            0.18,
        )
    return stem


def shoot(mesh, rng, q, axis, length, tone):
    leaf = mesh.tones("Olive leaves")
    bark = mesh.tones("Olive bark")
    across = right(axis)
    north = axis.cross(across)
    tip = q + axis * length
    mid = q + axis * (length * 0.53) + across * rng.uniform(-0.081, 0.084) + Z * 0.036
    path = [q, mid, tip]
    mesh.tube(path, [0.010, 0.006, 0.003], bark[3], 3, caps=False)
    pairs = rng.randint(6, 9)
    phase = rng.uniform(0, pi)
    for j in range(pairs):
        t = 0.103 + 0.851 * (j + rng.uniform(0.07, 0.87)) / pairs
        origin = sample(path, t)
        phase += rng.uniform(1.321, 1.738)
        side = across * cos(phase) + north * sin(phase)
        for sign in (-1, 1):
            aim = (
                axis * rng.uniform(0.311, 0.992)
                + side * sign
                + Z * rng.uniform(-0.218, 0.476)
            ).normalized()
            flat = right(aim)
            roll = rng.uniform(-0.71, 0.689)
            wide = flat * cos(roll) + aim.cross(flat) * sin(roll)
            size = rng.uniform(0.119, 0.228) * (1.156 - 0.207 * t)
            span = aim * size
            half = wide * size * rng.uniform(0.101, 0.173)
            light = max(0, min(7, tone + rng.choice((-1, 0, 0, 0, 1, 1, 2))))
            other = min(7, light + rng.choice((0, 0, 0, 1)))
            mesh.leaf(
                origin,
                span,
                half,
                aim.cross(wide) * size * 0.040,
                leaf[light],
                leaf[other],
            )
    if rng.random() < 0.147:
        j = sample(path, 0.65)
        for k in (-1, 1):
            z = j + across * (0.024 * k) - Z * 0.045
            mesh.tube(
                [z - Z * 0.025, z - Z * 0.009, z + Z * 0.009, z + Z * 0.025],
                [0.005, 0.015, 0.013, 0.004],
                leaf[1],
                5,
            )


def crown(mesh, rng, start, end, scale, shade):
    bark = mesh.tones("Olive bark")
    axis = (end - start).normalized()
    sideways = right(axis)
    line = curve(
        start,
        start.lerp(end, 0.39) + sideways * rng.uniform(-0.23, 0.23),
        end - Z * 0.19 + sideways * 0.172,
        end,
        4,
    )
    mesh.tube(line, [0.048, 0.039, 0.029, 0.017, 0.007], bark[2], 6)
    for i in range(5):
        phase = i * 2.39996323 + rng.uniform(-0.71, 0.632)
        begin = sample(line, 0.162 + i * 0.191)
        d = (
            radial(phase) * rng.uniform(0.268, 0.751)
            + axis * 0.347
            + Z * rng.uniform(-0.162, 0.579)
        )
        endpoint = begin + scale * d
        twig = curve(
            begin, begin + d * 0.329 - Z * 0.073, endpoint - Z * 0.12, endpoint, 3
        )
        mesh.tube(twig, [0.024, 0.016, 0.011, 0.006], bark[3], 5)
        for j in range(7):
            a = phase + j * 2.39996323
            u = (
                radial(a) * rng.uniform(0.33, 0.965)
                + d * 0.7
                + Z * rng.uniform(-0.337, 0.949)
            ).normalized()
            q = sample(twig, 0.235 + 0.75 * (j + 0.26) / 7)
            length = scale * rng.uniform(0.373, 0.767)
            shoot(mesh, rng, q, u, length, shade + rng.choice((-1, 0, 0, 1)))


def olive(swatches):
    rng = Random(87)
    mesh = Mesh(swatches)
    bark = mesh.tones("Olive bark")
    base = p(12, 1, 0.217)
    stem = rootstock(mesh, rng, base)
    # Asymmetric scaffold. The arching arms lift above the seated sight line.
    arms = (
        (
            5,
            (-0.63, -0.26, 1.796),
            (-1.52, -0.331, 2.047),
            (-2.132, 0.179, 3.093),
            0.146,
        ),
        (6, (0.972, -0.24, 1.27), (0.919, -0.58, 2.187), (1.891, -0.860, 2.941), 0.156),
        (8, (0.387, 0.782, 2.08), (1.432, 1.247, 2.713), (1.293, 1.794, 3.529), 0.127),
        (
            8,
            (-0.073, -0.58, 2.29),
            (-0.832, -1.117, 2.767),
            (-0.717, -1.639, 3.404),
            0.121,
        ),
        (
            9,
            (-1.17, 0.43, 2.232),
            (-1.028, 1.016, 2.895),
            (-1.709, 1.352, 3.276),
            0.122,
        ),
        (
            10,
            (-0.366, 0.197, 2.93),
            (-0.019, 0.473, 3.274),
            (0.176, 0.251, 4.341),
            0.127,
        ),
        (10, (0.539, 0.366, 2.40), (1.788, 0.409, 2.538), (2.18, 0.282, 3.348), 0.099),
        (
            11,
            (-0.29, 0.109, 2.917),
            (-1.137, -0.282, 3.392),
            (-1.09, -0.176, 4.089),
            0.094,
        ),
    )
    for k, (index, a, b, end, r) in enumerate(arms):
        path = curve(
            stem[index],
            base + scaffold(*a),
            base + scaffold(*b),
            base + scaffold(*end),
            10,
        )
        for i in range(1, len(path) - 1):
            path[i] += radial(rng.uniform(0, tau)) * rng.uniform(0.008, 0.066)
        limb(
            mesh,
            rng,
            path,
            [r * (1 - 0.661 * i / 10) for i in range(11)],
            13,
            0.146,
            1.02,
        )
        for j in range(4):
            t = 0.392 + j * 0.194
            start = sample(path, t)
            axis = (path[-1] - start).normalized()
            side = radial(k * 1.611 + j * 2.38)
            finish = (
                start
                + axis * 0.759
                + side * rng.uniform(0.468, 1.002)
                + Z * rng.uniform(0.471, 0.823)
            )
            finish.z = max(4.44, finish.z)
            if j == 3:
                finish = path[-1] + side * 0.452 + Z * 0.489
            crown(
                mesh, rng, start, finish, rng.uniform(0.892, 1.238), 3 if k != 5 else 4
            )
        # Traces of previous pruning on the old wood.
        q = sample(path, 0.317)
        v = radial(k * 2.4) + Z * 0.441
        mesh.tube([q, q + v * 0.176, q + v * 0.24], [0.067, 0.056, 0.034], bark[1], 8)
        mesh.tube([q + v * 0.232, q + v * 0.242], [0.028, 0.027], bark[5], 8)
    return mesh
