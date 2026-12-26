"""Shared fittings for the two small map-specific design exhibitions."""

from campus_geom import UP, Studio, X, Y, p, rounded
from campus_signs import label

PLINTH = p(-10.211, -5.748, 1.083)


def studio():
    s = Studio()
    s.group = "Variant"
    s.finish("Frame", (0.039, 0.042, 0.044), "metal", 0.341, 0.651)
    s.finish("Alloy", (0.549, 0.58, 0.614), "metal", 0.219, 0.79)
    s.finish("Brass", (0.592, 0.368, 0.122), "metal", 0.312, 0.71)
    s.finish("Oak", (0.472, 0.256, 0.104), "wood", 0.387)
    s.finish("Glass", (0.223, 0.381, 0.428), "glass", 0.089, 0.112, 0.129)
    s.finish("Pearl", (0.792, 0.756, 0.687), "paint", 0.351)
    s.finish("Library enamel", (0.944, 0.794, 0.56), "glow", glow=0.879)
    s.finish("Lamp", (1.0, 0.616, 0.284), "glow", glow=2.491)
    return s


def plinth(s, heading, field, accent):
    q = PLINTH
    s.box(q - UP * 0.977, 2.964, 1.768, 0.212, "Frame", r=0.229, bevel=0.024)
    s.box(q - UP * 0.528, 3.126, 1.906, 0.841, accent, r=0.184, bevel=0.031)
    s.box(q - UP * 0.095, 3.264, 2.017, 0.162, "Frame", r=0.212, bevel=0.021)
    s.box(q - UP * 0.018, 3.152, 1.913, 0.036, field, r=0.147, bevel=0.009)
    for i in range(18):
        x = (i - 8.5) * 0.167
        s.box(q + p(x, -0.962, -0.537), 0.083, 0.022, 0.687, "Oak", bevel=0.006)
    s.box(q + p(0, -0.979, -0.461), 2.412, 0.041, 0.354, "Frame", bevel=0.012)
    label(s, q + p(0, -1.007, -0.461), heading, 0.193, max_width=2.196)
    rim = [q + p(x, y) for x, y in rounded(3.229, 1.97, 0.201, 7)]
    s.band(rim, 0.018, 0.026, "Lamp", dz=-0.177, loop=True)
    s.film(rim, 0.008, 0.359, "Glass", loop=True)
    s.band(rim, 0.021, 0.022, "Alloy", dz=0.367, loop=True)


def exhibit(s, heading, accent):
    q = p(18.159, 12.779)
    s.box(q + UP * 0.071, 3.581, 0.974, 0.142, "Frame", r=0.086, bevel=0.011)
    s.box(q + UP * 0.401, 3.683, 1.047, 0.564, "Oak", r=0.082, bevel=0.012)
    s.box(q + UP * 0.708, 3.789, 1.123, 0.096, accent, r=0.064, bevel=0.014)
    s.box(q + UP * 1.371 + Y * 0.453, 3.692, 0.109, 1.343, "Frame", bevel=0.014)
    for sign in (-1, 1):
        s.box(
            q + X * sign * 1.814 + UP * 1.336, 0.057, 1.018, 1.253, "Brass", bevel=0.012
        )
        s.box(q + X * sign * 1.744 + UP * 1.349, 0.014, 1.007, 1.183, "Glass")
    s.box(q + UP * 1.983, 3.756, 1.079, 0.088, "Frame", r=0.041, bevel=0.008)
    s.box(q + UP * 1.928 - Y * 0.427, 3.532, 0.067, 0.041, "Lamp")
    s.box(q + UP * 1.34 - Y * 0.488, 3.661, 0.017, 1.197, "Glass")
    s.box(q + UP * 0.393 - Y * 0.524, 2.194, 0.036, 0.299, "Frame", bevel=0.012)
    label(s, q + UP * 0.395 - Y * 0.551, heading, 0.166, max_width=2.041)
    return q + UP * 0.758
