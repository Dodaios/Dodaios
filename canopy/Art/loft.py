"""Adaptive reuse of a rail works, with a valley oak and ribbon mezzanine."""

import loft_gallery
import loft_hall
import loft_oak
import loft_railway
import loft_rooms
from campus import palette
from campus_geom import Studio


def finishes(s):
    palette(s)
    for i, rgb in enumerate(
        (
            (0.217, 0.071, 0.036),
            (0.289, 0.105, 0.054),
            (0.165, 0.055, 0.033),
            (0.254, 0.081, 0.039),
            (0.325, 0.134, 0.069),
            (0.205, 0.082, 0.046),
        )
    ):
        s.finish(f"Kiln {i}", rgb, "stone", 0.82)
    s.finish("Lime", (0.209, 0.169, 0.134), "stone", 0.84)
    s.finish("Soot", (0.031, 0.032, 0.031), "metal", 0.377, 0.648)
    s.finish("Mill", (0.076, 0.070, 0.061), "metal", 0.486, 0.731)
    s.finish("Slate", (0.113, 0.114, 0.117), "metal", 0.351, 0.571)
    s.finish("Oxide", (0.202, 0.112, 0.053), "metal", 0.547, 0.536)
    s.finish("Station glass", (0.205, 0.246, 0.254), "glass", 0.138, 0.155, 0.137)
    s.finish("Rooflight", (0.111, 0.162, 0.178), "glass", 0.187, 0.296, 0.456)
    s.finish("Grout", (0.119, 0.112, 0.097), "stone", 0.58)
    for i, rgb in enumerate(
        (
            (0.326, 0.297, 0.259),
            (0.319, 0.291, 0.252),
            (0.339, 0.309, 0.271),
            (0.311, 0.281, 0.246),
        )
    ):
        s.finish(f"Honed {i}", rgb, "stone", 0.293)
    s.finish("Porphyry", (0.399, 0.353, 0.284), "stone", 0.315)
    s.finish("Travertine", (0.727, 0.649, 0.521), "stone", 0.45)
    s.finish("Rift oak", (0.422, 0.219, 0.091), "wood", 0.41)
    s.finish("Rail light", (1.0, 0.563, 0.211), "glow", glow=5.68)
    s.finish("Guide light", (1.0, 0.415, 0.138), "glow", glow=3.12)
    s.finish("Bottle", (0.061, 0.108, 0.053), "cloth", 0.837)
    s.finish("Peat", (0.112, 0.084, 0.052), "cloth", 0.867)
    s.finish("Cool steel", (0.156, 0.151, 0.142), "metal", 0.314, 0.781)


def build():
    s = Studio()
    finishes(s)
    loft_hall.build(s)
    loft_gallery.build(s)
    loft_oak.build(s)
    loft_rooms.build(s)
    loft_railway.build(s)
    s.emit()
