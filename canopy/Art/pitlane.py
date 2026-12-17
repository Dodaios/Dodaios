"""Circuit-map additions. Load beside campus and garden, in the same frame."""

from campus_geom import UP, X, Y, bez, p
from campus_library import lathe
from campus_variant import PLINTH, exhibit, plinth, studio
from circuit import BACK, FRONT, controls


def build():
    s = studio()
    s.finish("Red", (0.782, 0.048, 0.019), "paint", 0.338, 0.149)
    s.finish("Teal", (0.017, 0.244, 0.191), "paint", 0.392, 0.103)
    s.finish("Rubber", (0.024, 0.022, 0.021), "rubber", 0.712)
    s.finish("Apron", (0.149, 0.149, 0.143), "asphalt", 0.406)
    plinth(s, "CIRCUIT   /   01", "Teal", "Frame")

    # The scale track uses the same ten cubic spans as the driveable circuit.
    def miniature(x, y):
        return PLINTH + p(x * 0.02024, (y - (BACK + FRONT) * 0.5) * 0.02024, 0.034)

    path = []
    for segment in controls():
        path.extend(bez(*(miniature(x, y) for x, y in segment), 14)[:-1])
    s.band(path, 0.179, 0.038, "Apron", dz=-0.017, loop=True)
    for sign in (-1, 1):
        s.band(path, 0.009, 0.012, "Pearl", dx=sign * 0.071, dz=0.006, loop=True)
        s.band(path, 0.019, 0.034, "Alloy", dx=sign * 0.106, dz=0.007, loop=True)
    for i in range(0, len(path), 9):
        q = path[i]
        s.rod(q, q + UP * 0.134, 0.004, "Frame", 5)
        s.disc(q + UP * 0.137, 0.013, 0.017, "Lamp", 7)
    for i in range(6):
        q = PLINTH + p((i - 2.5) * 0.187, 0.622, 0.073)
        s.box(q, 0.165, 0.193, 0.144, "Pearl", bevel=0.006)
        s.box(q + UP * 0.088, 0.179, 0.226, 0.041, "Frame")
        s.box(q - Y * 0.099, 0.133, 0.008, 0.092, "Red" if i % 2 else "Teal")
    for i, color in enumerate(("Red", "Pearl", "Teal")):
        q = miniature(-14 + 14 * i, FRONT) + UP * 0.039
        s.box(q, 0.177, 0.066, 0.049, color, r=0.024, bevel=0.006)
        s.box(q + UP * 0.032, 0.079, 0.059, 0.022, "Frame", r=0.016)
        for end in (-1, 1):
            s.rod(
                q + X * end * 0.056 - Y * 0.053,
                q + X * end * 0.056 + Y * 0.053,
                0.024,
                "Rubber",
                8,
            )
    q = exhibit(s, "PODIUM", "Red")
    for k in (-1, 0, 1):
        at = q + X * k * 0.959
        height = (0.179, 0.36, 0.25)[k + 1]
        s.box(
            at + UP * 0.5 * height,
            0.787,
            0.684,
            height,
            "Pearl" if k else "Red",
            bevel=0.023,
        )
        lathe(
            s,
            at + UP * height,
            (
                (0, 0.149),
                (0.057, 0.147),
                (0.097, 0.058),
                (0.261, 0.031),
                (0.326, 0.127),
                (0.511, 0.206),
                (0.619, 0.212),
                (0.632, 0.191),
            ),
            "Brass" if not k else "Alloy",
            18,
        )
        for side in (-1, 1):
            a = at + UP * (height + 0.551) + X * side * 0.17
            b = a + X * side * 0.141 - UP * 0.023
            s.rod(a, b, 0.017, "Brass", 7)
            s.rod(b, a - UP * 0.226, 0.017, "Brass", 7)
    for sign in (-1, 1):
        for j in range(10):
            for k in range(2):
                q = p(sign * (22.141 + j * 0.219), -11.634 + 0.219 * k, 0.002)
                s.box(q, 0.215, 0.215, 0.008, "Frame" if (j + k) % 2 else "Pearl")
        s.box(p(sign * 25.646, -11.528, 0.002), 2.681, 0.081, 0.008, "Red")
        s.box(p(sign * 28.415, -11.528, 0.002), 2.518, 0.081, 0.008, "Teal")
    s.emit()
