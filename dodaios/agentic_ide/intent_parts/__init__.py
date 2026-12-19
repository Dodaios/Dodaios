"""Parts of :mod:`dodaios.agentic_ide.intent`, the spoken-request recogniser.

Importing the package loads ``intent`` first, so any part can be imported on its
own: the parts read the patterns ``intent`` rebuilds at run time through it.
"""

from dodaios.agentic_ide import intent

__all__ = ["intent"]
