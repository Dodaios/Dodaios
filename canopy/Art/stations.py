"""Canopy furniture and fabrication. Call build() from the Blender scene builder."""

from guide import guide
from stations_home import offices
from stations_kit import Shop
from stations_model import modeling
from stations_print import printworks


def build():
    """Add the work islands and fabrication studios without touching scene state."""
    shop = Shop()
    offices(shop)
    modeling(shop)
    printworks(shop)
    guide(shop)
