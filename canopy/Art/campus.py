"""Signature cutaway timber pavilion. Run build() in an existing Blender scene."""

import campus_bridge
import campus_cafe
import campus_edges
import campus_gardens
import campus_layers
import campus_library
import campus_pods
import campus_shell
import campus_signs
from campus_geom import Studio


def palette(s):
    s.finish("Pearl", (0.579, 0.492, 0.401), "stone", 0.225)
    s.finish("Shell", (0.535, 0.458, 0.382), "stone", 0.257)
    s.finish("Chalk", (0.597, 0.526, 0.441), "stone", 0.243)
    s.finish("Promenade", (0.775, 0.706, 0.611), "stone", 0.241)
    s.finish("Joint", (0.36, 0.286, 0.20), "stone")
    s.finish("Bed mortar", (0.241, 0.195, 0.149), "stone")
    s.finish("Sailcloth", (0.876, 0.857, 0.814), "cloth", 0.67)
    s.finish("Ivory enamel", (0.866, 0.807, 0.711), "paint", 0.27, 0.28)
    s.finish("Pine", (0.645, 0.379, 0.166), "wood", 0.41)
    s.finish("Birch", (0.734, 0.459, 0.229), "wood", 0.39)
    s.finish("Honey", (0.502, 0.257, 0.088), "wood", 0.37)
    s.finish("Walnut", (0.197, 0.080, 0.028), "wood", 0.40)
    s.finish("Chestnut", (0.302, 0.124, 0.044), "wood", 0.38)
    s.finish("Iron", (0.047, 0.041, 0.035), "metal", 0.48, 0.71)
    s.finish("Pewter", (0.198, 0.171, 0.143), "metal", 0.34, 0.72)
    s.finish("Bronze", (0.088, 0.072, 0.054), "metal", 0.29, 0.77)
    s.finish("Brass", (0.650, 0.383, 0.119), "metal", 0.29, 0.76)
    s.finish("Champagne", (0.799, 0.605, 0.329), "metal", 0.26, 0.79)
    s.finish("Nickel", (0.630, 0.646, 0.607), "metal", 0.29, 0.82)
    s.finish("Curtain glass", (0.274, 0.437, 0.472), "glass", 0.115, 0.12, 0.143)
    s.finish("Bridge glass", (0.324, 0.514, 0.543), "glass", 0.090, 0.14, 0.192)
    s.finish("Pod glass", (0.417, 0.459, 0.415), "glass", 0.096, 0.10, 0.138)
    s.finish("Lightstrip", (1.0, 0.559, 0.211), "glow", glow=3.65)
    s.finish("Opal", (1.0, 0.748, 0.387), "glow", glow=4.75)
    s.finish("Loam", (0.069, 0.038, 0.019), "stone", 0.94)
    s.finish("Amber", (0.680, 0.183, 0.052), "cloth", 0.81)
    s.finish("Clementine", (0.577, 0.122, 0.028), "cloth", 0.81)
    s.finish("Paprika", (0.461, 0.086, 0.029), "cloth", 0.83)
    s.finish("Merlot", (0.215, 0.028, 0.017), "cloth", 0.83)
    s.finish("Sage", (0.257, 0.296, 0.147), "cloth", 0.77)
    s.finish("Olive", (0.114, 0.142, 0.077), "cloth", 0.79)
    s.finish("Canvas", (0.722, 0.609, 0.460), "cloth", 0.85)
    s.finish("Threshold edge", (0.356, 0.248, 0.151), "metal", 0.58, 0.48)
    s.finish("Flax", (0.286, 0.232, 0.163), "cloth", 0.91)
    s.finish("Twill", (0.259, 0.209, 0.145), "cloth", 0.91)
    s.finish("Porcelain", (0.830, 0.812, 0.763), "paint", 0.22)
    s.finish("Espresso", (0.026, 0.014, 0.006), "paint", 0.24)
    s.finish("Basalt", (0.119, 0.106, 0.092), "stone", 0.32)
    s.finish("Ink", (0.029, 0.031, 0.034), "rubber", 0.52)
    s.finish("Pages", (0.838, 0.729, 0.532), "paint", 0.68)
    s.finish("Ocean", (0.033, 0.108, 0.141), "paint", 0.49)
    s.finish("Ochre", (0.697, 0.375, 0.047), "paint", 0.52)
    s.finish("Lane enamel", (0.892, 0.504, 0.039), "paint", 0.41)


def build():
    s = Studio()
    palette(s)
    campus_layers.finishes(s)
    campus_shell.build(s)
    campus_bridge.build(s)
    campus_gardens.build(s)
    campus_library.build(s)
    campus_pods.build(s)
    campus_cafe.build(s)
    previous = set(s.data)
    campus_layers.build(s)
    campus_edges.build(s)
    campus_signs.build(s)
    campus_layers.batch(s, previous)
    s.emit()
