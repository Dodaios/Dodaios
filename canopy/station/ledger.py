"""Small atomic checkpoints of owned work. No names, links or source text."""

from __future__ import annotations

from collections import deque
import json
import logging
import os
from pathlib import Path
import tempfile

from station.delivery import _file_stamp, _replace_catalogue
from station.live_files import read_local
from station.production import (
    MEDIA,
    SOLIDS,
    ORIGINS,
    Work,
    Production,
    number,
    _HEX24,
    _HEX20,
)

LOG = logging.getLogger(__name__)


def encode_job(job):
    if not job or job.source == "example":
        return None
    data = job.wire()
    # Agent identities are only meaningful inside a live turn. The physical
    # object's content key survives restarts, the CAD monitor grant does not.
    return {k: v for k, v in data.items() if k not in ("owner", "receipt")}


def checkpoint(line):
    return dict(
        schema=1,
        automatic=line.automatic,
        completed=line.completed,
        printed=line.printed,
        bays=[encode_job(j) for j in line.bays],
        paper=encode_job(line.paper),
        models=[encode_job(j) for j in line.models],
        images=[encode_job(j) for j in line.images],
        finished=[encode_job(j) for j in line.finished],
        gallery=[encode_job(j) for j in line.gallery],
    )


class Checkpoints:
    def __init__(self, base: Path):
        self.target = base / "Workshop.json"
        self.last = None
        self.stamp = None
        self.writable = False

    def load(self, shelf):
        result = Production()
        try:
            self.stamp = _file_stamp(self.target)
            if self.stamp is None:
                self.writable = True
                return result
            packet = read_local(self.target.parent, self.target.name, 65536)
            if not packet or self.stamp != _file_stamp(self.target):
                raise ValueError("Invalid workshop data")
            data = json.loads(packet)
            if (
                not isinstance(data, dict)
                or data.get("schema") != 1
                or type(data.get("automatic")) is not bool
            ):
                raise ValueError("Unknown workshop state")
            bays, finished, models, images, gallery = (
                data.get(k) for k in ("bays", "finished", "models", "images", "gallery")
            )
            if (
                not all(
                    isinstance(row, list)
                    for row in (bays, finished, models, images, gallery)
                )
                or len(bays) != 3
                or max(len(finished), len(gallery)) > 3
                or max(len(models), len(images)) > 18
            ):
                raise ValueError("Unbounded workshop state")
            used = set()

            def job(item, formats, done=False):
                if item is None:
                    return None
                if not isinstance(item, dict) or set(item) != {
                    "id",
                    "format",
                    "ticket",
                    "fraction",
                    "source",
                }:
                    raise ValueError("Invalid job data")
                uid = item["id"]
                fmt = item["format"]
                fraction = item["fraction"]
                ticket = item["ticket"]
                if (
                    not isinstance(uid, str)
                    or not _HEX24.fullmatch(uid)
                    or fmt not in formats
                    or not isinstance(ticket, str)
                    or not _HEX20.fullmatch(ticket)
                    or ticket in used
                    or not number(fraction, 0, 1)
                    or (done and fraction != 1)
                    or item["source"] not in ORIGINS
                ):
                    raise ValueError("Invalid workshop job")
                used.add(ticket)
                try:
                    if formats is MEDIA:
                        if not shelf.prints.verified(uid):
                            return None
                    else:
                        verified = shelf._verified(uid)
                        if not verified or verified[0]["format"] != fmt:
                            return None
                except OSError:
                    return None  # An offline object cannot be reconstructed.
                return Work(uid, fmt, item["source"], ticket=ticket, fraction=fraction)

            result.automatic = data["automatic"]
            for key in ("completed", "printed"):
                if type(data.get(key)) is not int or not 0 <= data[key] < 2**48:
                    raise ValueError("Invalid completion count")
                setattr(result, key, data[key])
            result.bays = [job(j, SOLIDS) for j in bays]
            result.paper = job(data.get("paper"), MEDIA)
            result.models = deque(a for j in models if (a := job(j, SOLIDS)))
            result.images = deque(a for j in images if (a := job(j, MEDIA)))
            result.finished = [a for j in finished if (a := job(j, SOLIDS, True))]
            result.gallery = [a for j in gallery if (a := job(j, MEDIA, True))]
            result._admit()
            self.last = data
            self.writable = True
            return result
        except (ValueError, OSError, TypeError, OverflowError, RecursionError) as err:
            LOG.warning("Workshop checkpoint unavailable (%s)", type(err).__name__)
            # Do not silently resume automatic intake after a damaged preference.
            result = Production()
            result.automatic = False
            return result

    def write(self, snapshot):
        if not self.writable or snapshot == self.last:
            return
        if not self.last and snapshot == checkpoint(Production()):
            return
        base = self.target.parent
        try:
            with tempfile.TemporaryDirectory(prefix=".workshop-", dir=base) as root:
                stage = Path(root) / "state"
                with stage.open("x", encoding="utf-8") as file:
                    json.dump(snapshot, file, separators=(",", ":"), allow_nan=False)
                    file.flush()
                    os.fsync(file.fileno())
                stamp = _file_stamp(stage)
                _replace_catalogue(
                    stage, self.target, background=True, previous=self.stamp
                )
                self.stamp = stamp
                self.last = snapshot
        except OSError as err:
            LOG.warning("Workshop checkpoint deferred (%s)", type(err).__name__)
