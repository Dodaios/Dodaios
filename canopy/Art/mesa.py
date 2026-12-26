"""Canyon campus. The host supplies the office, its roof garden and sky."""

from mesa_base import Desert
from mesa_canyon import Canyon, annulus, formations
from mesa_tram import gondolas, terminals
from stations_kit import xf
from mesa_botany import scatter
from mesa_access import apron, solar, services


def build():
    site = Desert()
    site.section("Mojave sediment")
    canyon = Canyon()
    site.instance("Canyon stratigraphy", xf(), canyon.mesh)
    site.instance("Basin and Range", xf(), annulus)
    formations(site, canyon)
    terminals(site)
    gondolas(site)
    walk = apron(site)
    road = solar(site, canyon)
    services(site)
    scatter(site, canyon, walk, road)
