"""Single reusable coast redwood, rooted at the origin and twenty metres tall."""

from garden_mesh import Swatches, p
from garden_redwood import redwood


def build():
    tree = redwood(Swatches().timber(), p(), 20.0, 0.449, 3.245, 2477, compact=True)
    tree.emit("Forest | Coast redwood")
