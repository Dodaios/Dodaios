"""Metrology tools at the inspection plate. All dimensions in metres."""

from stations_kit import Shop, xf, RX, rz


def meter(b):
    b.panel((0, 0, 0), (0.295, 0.021, 0.200), "steel", 0.019, 0.005, n=5)
    b.panel((0, -0.011, 0), (0.291, 0.009, 0.196), "ink", 0.016, 0.002, n=5)
    b.panel((0, 0.011, 0), (0.288, 0.005, 0.191), "black", 0.016, 0.0018, n=5)
    b.panel((0, 0.0145, 0), (0.273, 0.003, 0.18), "display", 0.012, 0.001, n=5)
    b.panel((0, -0.016, 0), (0.052, 0.0017, 0.011), "alloy", 0.003, 0.0004)
    for x in (-0.123, -0.114):
        b.cyl((x, -0.016, 0.071), 0.0035, 0.0021, "display", n=18, b=0.0006, rot=RX)
    for x in (-0.081, -0.066):
        b.panel((x, 0, 0.101), (0.009, 0.004, 0.004), "alloy", 0.001)
    for i in range(19):
        u = (i - 9) * 0.0122
        h = 0.027 + 0.041 * (1 - (i / 10 - 1) ** 2)
        b.panel(
            (u, 0.0168, h * 0.5 - 0.041),
            (0.008, 0.0008, h),
            "ready" if i % 4 == 0 else "titan",
            0.0003,
        )
    b.panel((0, 0.017, 0.058), (0.190, 0.001, 0.005), "ready", 0.0005)


def caliper(b):
    b.box((0, 0, 0), (0.239, 0.017, 0.006), "alloy", 0.002, 0.0008)
    for i in range(22):
        b.box(
            (0.101 - i * 0.009, 0, 0.0036),
            (0.0007, 0.009 if i % 5 == 0 else 0.005, 0.0006),
            "ink",
        )
    b.box((0.029, 0, 0.004), (0.048, 0.026, 0.008), "black", 0.004, 0.001)
    b.box((0.029, 0, 0.0088), (0.037, 0.013, 0.002), "display", 0.003, 0.0006)
    for x in (-0.1, 0.014):
        b.box((x, 0.023, -0.001), (0.008, 0.043, 0.005), "steel", 0.003, 0.001)
        b.box((x, -0.013, -0.001), (0.008, 0.016, 0.005), "alloy", 0.001, 0.001)


def build():
    s = Shop()
    s.section("Inspection | Gauge reader")
    witness = xf((-12.37, -17.99, 0), -0.52)
    s.anchor("Witness", witness)
    s.instance(
        "Tolerance gauge", witness @ xf((0, -0.632, 1.08), (rz(36), 0, 0)), meter
    )
    s.instance("Machinist caliper", xf((-14.391, -20.127, 0.9771), rz(-3)), caliper)
