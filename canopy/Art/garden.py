"""Furnished planting beds for the redwood and olive courtyards."""

import garden_layers
import garden_companions
from garden_ground import grove_floor, olive_floor
from garden_mesh import Swatches, p
from garden_olive import olive
from garden_redwood import redwood
from garden_tropical import planters


def build():
    swatches = Swatches().garden()
    for i, (x, y, height, radius, spread, seed) in enumerate(
        (
            (-16.244, 0.593, 31.61, 0.737, 4.27, 173),
            (-14.273, 4.234, 27.94, 0.584, 3.54, 955),
            (-10.23, 1.52, 28.893, 0.474, 3.53, 1351),
            (-12.448, 3.018, 11.31, 0.172, 1.843, 1675),
        )
    ):
        tree = redwood(
            swatches, p(x, y, 0.213), height, radius, spread, seed, sapling=i == 3
        )
        tree.emit(f"Garden | Redwood {i + 1}")
    olive(swatches).emit("Garden | Olive")
    grove_floor(swatches).emit("Garden | Fern understory")
    olive_floor(swatches).emit("Garden | Olive understory")
    planters(swatches)
    garden_layers.build(swatches)
    garden_companions.build(swatches)
