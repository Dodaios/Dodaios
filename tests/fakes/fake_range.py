"""A stand-in for the kernel's sequential test, for tests that must run without numpy.

Folio's policy gate (``dodaios/folio/policy.py``) reads the range of a mean difference
from ``dodaios/rsi/sequential.py``, which needs numpy. The static-gates job of CI runs the
policy's rule tests against planted mutants with a light install that has no numpy, so
those tests put this in its place (``policy._range``): a closed form, the mean plus and
minus one over the square root of the number of differences, within -1 and 1. It is not
the kernel's test and promises nothing about it: the tests that use it pin how the gate
acts on a range, and ``tests/unit/folio/test_folio_policy.py`` pins the real test.

It also keeps every list of differences it was given, in the order given, so a test can
see the order the gate reads them in.
"""

from __future__ import annotations

import math
from collections.abc import Sequence


class FakeRange:
    """``(mean, low, high)`` of the differences: the mean plus and minus ``width / sqrt(n)``."""

    def __init__(self, width: float = 1.0) -> None:
        self.width = width
        self.given: list[list[float]] = []

    def __call__(self, differences: Sequence[float]) -> tuple[float, float, float]:
        values = [float(d) for d in differences]
        self.given.append(values)
        if not values:
            return 0.0, -1.0, 1.0
        mean = sum(values) / len(values)
        half = self.width / math.sqrt(len(values))
        return mean, max(-1.0, mean - half), min(1.0, mean + half)
