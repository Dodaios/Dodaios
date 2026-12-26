"""Tidal port landscape and moving rail approach to the converted terminal.

The single HarborExpress root is the lead nose, running toward Blender -Y.
Its local cars trail along +Y. The host can wrap the nose from -255 to +225
metres inside the covered approaches. Both ends are hidden at that transition.
"""

import harbor_accents
import harbor_cargo
import harbor_rail
import harbor_shore
import harbor_town
import harbor_train
from harbor_mesh import Port, palette


def build():
    s = Port()
    palette(s)
    harbor_train.build(s)
    harbor_rail.build(s)
    harbor_shore.build(s)
    harbor_cargo.build(s)
    harbor_town.build(s)
    harbor_accents.build(s)
