"""Markers the lead's quiet routines share with the code that schedules them.

A routine tagged :data:`QUIET_TAG` posts no start card, and a run that answers
exactly :data:`NOTHING` is dropped instead of delivered. Skills, nodes, rituals,
standing tasks and the lead's own checks all rely on the same two spellings, so
they live below all of them.
"""

from __future__ import annotations

from typing import Final

#: A lead routine that posts no start card; an empty / sentinel result is dropped.
QUIET_TAG: Final[str] = "lead-quiet"
#: The exact reply of a check with nothing worth saying.
NOTHING: Final[str] = "NOTHING_TO_REPORT"
