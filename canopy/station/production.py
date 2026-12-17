"""One station owns the workshop, regardless of the number of viewers.

All state is small and serializable. The renderer is authoritative for
progress. The station is authoritative for admission, order and completion.
No document, path, source excerpt or prompt is stored here.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import math
import re
import secrets

_HEX24 = re.compile(r"[a-f0-9]{24}")
_HEX20 = re.compile(r"[a-f0-9]{20}")
MEDIA = ("png", "jpg", "webp")
SOLIDS = ("obj", "glb", "stl")
ORIGINS = ("manual", "agent", "inbox")


def number(value, lower, upper):
    return (
        type(value) in (float, int) and lower <= value <= upper and math.isfinite(value)
    )


@dataclass
class Work:
    uid: str
    fmt: str
    source: str
    owner: str = ""
    receipt: str = ""
    ticket: str = field(default_factory=lambda: secrets.token_hex(10))
    fraction: float = 0.0
    detail: dict = field(default_factory=dict)
    # Session-local projection priority, never part of a saved checkpoint.
    order: int = 0

    def wire(self):
        return dict(
            id=self.uid,
            format=self.fmt,
            source=self.source,
            owner=self.owner,
            receipt=self.receipt,
            ticket=self.ticket,
            fraction=self.fraction,
        )

    def accept(self, data):
        if not isinstance(data, dict) or data.get("ticket") != self.ticket:
            return False
        progress = data.get("fraction")
        if not number(progress, 0, 1) or progress + 0.001 < self.fraction:
            return False
        self.fraction = max(self.fraction, float(progress))
        detail = {}
        for name, ceiling in (
            ("duration", 1800),
            ("layer", 20000),
            ("layers", 20000),
            ("moves", 1000000),
            ("height", 500),
            ("station", 4),
        ):
            if number(data.get(name), 0, ceiling):
                detail[name] = data[name]
        for name in ("depositing", "complete", "failed", "feeding"):
            if type(data.get(name)) is bool:
                detail[name] = data[name]
        tip = data.get("tip")
        if (
            isinstance(tip, list)
            and len(tip) == 3
            and all(number(x, -50000, 50000) for x in tip)
        ):
            detail["tip"] = [round(x, 3) for x in tip]
        self.detail = detail
        return True

    def public(self):
        return {**self.wire(), **self.detail}


class Production:
    """Three separate build plates and a serial image press."""

    def __init__(self):
        self.bays = [None, None, None]
        self.paper = None
        self.models = deque()
        self.images = deque()
        self.finished = []
        self.gallery = []
        self.errors = 0
        self.revision = 0
        self.automatic = True
        self.completed = 0
        self.printed = 0
        self.focus = None
        self.recorded = deque(maxlen=1024)
        self.changed = True

    def _changed(self):
        self.changed = True
        self.revision += 1

    def _admit(self):
        for i, job in enumerate(self.bays):
            if job is None and self.models:
                self.bays[i] = self.models.popleft()
        if self.paper is None and self.images:
            self.paper = self.images.popleft()

    def model(self, entry, source="manual", *, owner="", receipt="", key=""):
        return self._add(entry, SOLIDS, source, owner, receipt, key)

    def image(self, entry, source="manual", *, owner="", receipt="", key=""):
        if source == "inbox" and any(w.uid == entry.get("id") for w in self.gallery):
            return True
        return self._add(entry, MEDIA, source, owner, receipt, key)

    def _add(self, entry, formats, source, owner, receipt, key):
        uid, fmt = entry.get("id"), entry.get("format")
        if (
            not isinstance(uid, str)
            or not _HEX24.fullmatch(uid)
            or fmt not in formats
            or source not in ORIGINS
        ):
            raise ValueError("Invalid production item")
        if source == "agent":
            if not all(
                isinstance(k, str) and _HEX20.fullmatch(k)
                for k in (owner, receipt, key)
            ):
                raise ValueError("Incomplete production receipt")
        else:
            owner = receipt = ""
        if key and key in self.recorded:
            return False
        mesh = fmt in SOLIDS
        queue = self.models if mesh else self.images
        active = self.bays if mesh else [self.paper]
        if len(queue) >= 18:
            return False
        if key:
            self.recorded.append(key)
        for job in (*active, *queue):
            if job and job.uid == uid:
                # The inbox can be polled before an exporting tool returns.
                # Enrich a matching anonymous delivery without changing its
                # ticket, its clock or an existing agent association.
                if source == "agent" and job.source == "inbox" and not job.owner:
                    job.source, job.owner, job.receipt = source, owner, receipt
                    job.order = self.revision + 1
                    self._changed()
                # A second receipt for the same object cannot replace the
                # operator of the active print or restart its layer counter.
                if mesh:
                    self.focus = job
                    self._changed()
                return True
        work = Work(uid, fmt, source, owner, receipt, order=self.revision + 1)
        queue.append(work)
        if mesh:
            self.focus = work
        self._admit()
        self._changed()
        return True

    def select(self, uid):
        self.focus = next(
            (
                x
                for x in [*self.bays, *self.models, *self.finished]
                if x and x.uid == uid
            ),
            None,
        )
        if self.focus:
            self.focus.order = self.revision + 1
        self._changed()

    def desk_products(self):
        """One lent, resident work product per live author and turn.

        A short plotter run can finish ahead of an older model. Completion
        order therefore cannot decide which piece the author last opened.
        Waiting artwork is not resident until the press has accepted it.
        """
        latest = {}
        for job in (self.focus, *self.bays, *self.finished, self.paper, *self.gallery):
            if not job or not job.owner or not job.receipt or not job.order:
                continue
            key = job.owner, job.receipt
            if key not in latest or job.order > latest[key].order:
                latest[key] = job
        return [job.wire() for job in latest.values()]

    def example(self):
        # Reserve the demonstration for an explicit request on a free line.
        if any(self.bays) or self.models:
            return False
        self.bays[0] = Work("0" * 24, "demo", "example")
        self._changed()
        return True

    def report(self, sample):
        if not isinstance(sample, dict):
            return False
        rows = sample.get("bays")
        if not isinstance(rows, list) or len(rows) != 3:
            return False
        changed = False
        for slot, measurement in enumerate([*rows, sample.get("paper")]):
            job = self.paper if slot == 3 else self.bays[slot]
            if not job or not job.accept(measurement):
                continue
            failed = job.detail.get("failed") is True
            if not failed and (job.fraction != 1 or not job.detail.get("complete")):
                continue
            if slot == 3:
                self.paper = None
            else:
                self.bays[slot] = None
            if failed:
                self.errors += 1
                if self.focus is job:
                    self.focus = None
            elif job.source != "example":
                history = self.gallery if slot == 3 else self.finished
                history[:] = [job, *[old for old in history if old.uid != job.uid][:2]]
                if slot == 3:
                    self.printed += 1
                else:
                    self.completed += 1
            changed = True
        if changed:
            self._admit()
            self._changed()
        return changed

    def wire(self):
        return dict(
            type="workshop",
            revision=self.revision,
            bays=[w.wire() if w else None for w in self.bays],
            paper=self.paper.wire() if self.paper else None,
            finished=[w.wire() for w in self.finished],
            gallery=[w.wire() for w in self.gallery],
            focus=self.focus.wire() if self.focus else None,
        )

    def public(self):
        msg = self.wire()
        msg.pop("type")
        msg.update(
            automatic=self.automatic,
            completed=self.completed,
            printed=self.printed,
            errors=self.errors,
            queued=len(self.models),
            paperQueued=len(self.images),
            bays=[w.public() if w else None for w in self.bays],
            paper=self.paper.public() if self.paper else None,
        )
        return msg

    def disable_owner(self):
        # Already printed objects stay in the shared workshop. The selected
        # user's CAD screen must not inherit a prior occupant's assignment.
        if self.focus:
            self.focus = None
            self._changed()
