"""A session's record is read from where the last read stopped.

A CLI appends to its record; nothing in it changes once written. A record is
tens of megabytes after a day's work, and every reader that wanted the recent
conversation parsed all of it again: the pane's timeline, the follow-through
check every ten seconds, the work timer once per adopted pane at each start.
Reading and parsing 20 MB of JSON takes between a tenth of a second and
several seconds on a machine that is busy, and it was paid again for a record
that had grown by one line.

This module keeps, per record, the place the last read ended at and the state
the parser was in. The next read parses only the lines added since. The
answer is the same as a read from the first line: the state is the parser's
own, carried on, and a caller gets a copy of it to finish.

A record that was replaced, cut, or rewritten is read from its first line
again. Whether it is still the file this module read before is decided by
the file's identity, by its size (it may only have grown) and by the bytes
right before the remembered place, which must be the ones read last time.
"""

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, TypeVar

Log = TypeVar("Log")

#: How many records keep their place. A window shows a handful of panes; a
#: record that fell out is read from its first line once and has a place again.
KEPT = 24

#: The bytes before the remembered place that must be unchanged.
_GUARD_BYTES = 96


def rows_of(chunk: bytes) -> Iterator[dict[str, Any]]:
    """Every JSON object among the lines of ``chunk``, in order.

    A line that does not parse is skipped, as in a read of the whole file:
    transcripts interleave plain text with JSONL.
    """
    for raw in chunk.splitlines():
        stripped = raw.decode("utf-8", "replace").strip()
        if not stripped.startswith("{"):
            continue
        try:
            payload = json.loads(stripped)
        except (ValueError, TypeError):
            # Not a JSON line: the parse contract, not a swallowed failure.
            continue
        if isinstance(payload, dict):
            yield payload


@dataclass(slots=True)
class _Place(Generic[Log]):
    identity: tuple[int, int]
    log: Log
    offset: int = 0
    guard: bytes = b""
    lock: threading.Lock = field(default_factory=threading.Lock)


class Resumer(Generic[Log]):
    """Reads records incrementally; one parser state per ``(path, key)``."""

    def __init__(self, *, kept: int = KEPT) -> None:
        self._kept = kept
        self._places: OrderedDict[tuple[str, Hashable], _Place[Log]] = OrderedDict()
        self._guard = threading.Lock()
        #: Bytes parsed by the last read of each kind; tests and diagnostics read it.
        self.parsed_bytes = 0

    def forget(self) -> None:
        with self._guard:
            self._places.clear()

    def _place(
        self, slot: tuple[str, Hashable], identity: tuple[int, int], new_log: Callable[[], Log]
    ) -> _Place[Log]:
        with self._guard:
            place = self._places.get(slot)
            if place is None or place.identity != identity:
                place = _Place(identity=identity, log=new_log())
                self._places[slot] = place
            self._places.move_to_end(slot)
            while len(self._places) > self._kept:
                self._places.popitem(last=False)
            return place

    def read(
        self,
        path: Path,
        key: Hashable,
        *,
        new_log: Callable[[], Log],
        feed: Callable[[Log, dict[str, Any]], None],
        copy_of: Callable[[Log], Log],
        settle: Callable[[Log], None] | None = None,
    ) -> Log:
        """The parser state of ``path`` at its current end, as the caller's own copy.

        ``feed`` adds one record to a state. ``settle`` runs on the kept state
        after new lines were added (to drop what no answer needs any more).
        The last line may be one the CLI is midway through writing: it is
        added to the caller's copy when it parses and is read again, whole,
        by the next read. Raises ``OSError`` as a read of the file would.
        """
        info = path.stat()
        place = self._place((str(path), key), (info.st_dev, info.st_ino), new_log)
        with place.lock, path.open("rb") as handle:
            size = handle.seek(0, 2)
            if place.offset:
                start = max(0, place.offset - len(place.guard))
                handle.seek(start)
                before = handle.read(place.offset - start)
                unchanged = size >= place.offset and before == place.guard
                if not unchanged:
                    place.log, place.offset, place.guard = new_log(), 0, b""
            handle.seek(place.offset)
            added = handle.read()
            self.parsed_bytes = len(added)
            cut = added.rfind(b"\n") + 1
            whole, rest = added[:cut], added[cut:]
            if whole:
                for row in rows_of(whole):
                    feed(place.log, row)
                if settle is not None:
                    settle(place.log)
                place.guard = (place.guard + whole)[-_GUARD_BYTES:]
                place.offset += len(whole)
            answer = copy_of(place.log)
        for row in rows_of(rest):
            feed(answer, row)
        return answer
