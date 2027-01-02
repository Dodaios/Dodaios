"""The learning book: one read-only page over the four learning loops.

The assistant learns in four places, each with its own page: its memory (the
learning notebook and the vault), "Built for you" (the self-build ledger),
Self-improvement (the self-change registry) and Ideas & Implementation
(``folio.db``). This package reads each of them through the read path it
already has and gives every finding one shape, so one page can answer "what
did it learn, why, what was it expected to do, and what did it do".

It keeps no store and changes no loop: a loop that cannot be read is named and
its entries are missing. docs/learning-book.md.
"""

from __future__ import annotations

from .book import LOOPS, PAGE_SIZE, build
from .entries import STATES, TRACKS, LoopRead

__all__ = ["LOOPS", "PAGE_SIZE", "STATES", "TRACKS", "LoopRead", "build"]
