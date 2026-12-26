"""Completed parts displayed on three independent tool-room pedestals."""

from stations_kit import RX, xf

SUPPORT = 0.946


def plinth(b, rise):
    h = SUPPORT + rise
    for side in (-1, 1):
        for end in (-1, 1):
            b.cyl((0.548 * side, 0.405 * end, 0.041), 0.056, 0.082, "rubber", b=0.005)
    b.box((0, 0, 0.103), (1.358, 1.078, 0.094), "dark", 0.082, 0.009, n=5)
    b.box((0, 0, 0.155), (1.317, 1.014, 0.043), "brass", 0.074, 0.006, n=5)
    b.box(
        (0, 0, (h - 0.004) * 0.5), (1.342, 1.034, h - 0.336), "titan", 0.079, 0.012, n=5
    )
    for i in range(-16, 17):
        b.panel(
            (i * 0.035, -0.517, h * 0.5),
            (0.012, 0.016, h - 0.415),
            "bronze",
            0.006,
            0.002,
            n=2,
        )
    for side in (-1, 1):
        for i in range(-9, 10):
            b.box(
                (side * 0.670, i * 0.043, h * 0.5),
                (0.012, 0.023, h - 0.42),
                "bronze",
                0.005,
                0.002,
            )
    b.box((0, 0, h - 0.171), (1.399, 1.102, 0.083), "black", 0.085, 0.006, n=5)
    b.box((0, 0, h - 0.120), (1.373, 1.091, 0.024), "warm", 0.061, 0.004, n=4)
    b.box((0, 0, h - 0.075), (1.491, 1.183, 0.075), "dark", 0.084, 0.007, n=5)
    b.box((0, 0, h - 0.033), (1.475, 1.172, 0.020), "brass", 0.077, 0.005, n=5)
    b.box((0, 0, h - 0.013), (1.463, 1.162, 0.026), "slate", 0.071, 0.005, n=5)
    b.panel((0, -0.538, h - 0.332), (0.367, 0.033, 0.117), "black", 0.015, 0.004)
    b.panel((0, -0.556, h - 0.332), (0.328, 0.011, 0.090), "brass", 0.010, 0.003)
    for side in (-1, 1):
        b.socket((side * 0.139, -0.562, h - 0.331), 0.009, "dark", rot=RX)


def gallery(shop, center, y):
    shop.section("Model shop | finished work")
    for i, x in enumerate((center - 1.56, center, center + 1.56)):
        rise = 0.143 if i == 1 else 0
        base = xf((x, y + (0.19 if i == 1 else -0.095), 0))
        support = SUPPORT + rise
        shop.instance(
            "Presentation plinth",
            base,
            lambda b, r=rise: plinth(b, r),
            key=f"Part stand | {rise:g}",
        )
        shop.anchor(f"Output_{i:02}", base @ xf((0, 0, support)), 1.42, 1.02)
        # Repeated engraved bars identify bays one through three from a distance.
        for j in range(i + 1):
            shop.instance(
                "Bay index",
                base @ xf(((j - i * 0.5) * 0.042, -0.562, support - 0.331)),
                lambda b: b.panel(
                    (0, 0, 0), (0.017, 0.004, 0.050), "ink", 0.005, 0.001
                ),
            )
