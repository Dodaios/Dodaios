"""Local hand-off from a modeling agent to the active gallery.

Only the explicit Canopy/Incoming slot is observed. Model bytes are handled by
the same static-geometry decoder as an interactive import. Original files are
left alone. The catalogue holds dimensions, counts and opaque content IDs only.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import time

from station.objects import MAX_BYTES, ModelError, import_model
from station.impressions import MAX_IMAGE, SUFFIXES, Impressions, PrintError

LOG = logging.getLogger(__name__)
_ID = re.compile(r"[0-9a-f]{24}")
_MAX_ENTRIES = 24
_MAX_MESH = 24 * 1024 * 1024
_BACKOFF = (0.012, 0.035, 0.085, 0.19)
_SNAPSHOT = object()


def catalogue_busy(error: OSError) -> bool:
    # Windows readers can briefly hold a handle without delete sharing.
    return getattr(error, "winerror", None) in (5, 32, 33)


def _regular(info, *, links=1):
    return (
        stat.S_ISREG(info.st_mode)
        and not getattr(info, "st_file_attributes", 0) & 0x400
        and info.st_nlink == links
    )


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _file_stamp(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not _regular(info):
        raise OSError("Unusable catalogue entry")
    return _stamp(info)


@dataclass(frozen=True, slots=True)
class _Selection:
    path: Path
    identity: os.stat_result
    links: int = 1

    def unchanged(self):
        try:
            current = self.path.lstat()
        except FileNotFoundError:
            return False
        return _regular(current, links=self.links) and _stamp(current) == _stamp(
            self.identity
        )


def _replace_catalogue(source, destination, *, background, previous, selection=None):
    original = _file_stamp(source)
    if original is None:
        raise OSError("Missing catalogue")
    # Live desk handoffs recheck their receipt in the controller instead of
    # sleeping inside its event loop. Only the worker paths wait here.
    retries = _BACKOFF if background else ()
    for attempt in range(len(retries) + 1):
        if (
            not _safe(source.parent, True)
            or not _safe(destination.parent, True)
            or _file_stamp(source) != original
            or _file_stamp(destination) != previous
            or (selection is not None and not selection.unchanged())
        ):
            raise OSError("Catalogue changed before publication")
        try:
            source.replace(destination)
            return
        except OSError as err:
            if attempt == len(retries) or not catalogue_busy(err):
                raise
            time.sleep(retries[attempt])


def _safe(p: Path, folder=False):
    rec = p.lstat()
    plain = stat.S_ISDIR(rec.st_mode) if folder else stat.S_ISREG(rec.st_mode)
    return plain and not getattr(rec, "st_file_attributes", 0) & 0x400


def _mesh_identity(path: Path):
    info = path.lstat()
    if not _regular(info) or not 0 < info.st_size <= _MAX_MESH:
        return None
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            return None
        block = stream.read(info.st_size + 1)
    if len(block) != info.st_size:
        return None
    return info, hashlib.sha256(block).hexdigest()


def _geometry(c):
    if (
        not isinstance(c, dict)
        or not isinstance(c.get("id"), str)
        or not _ID.fullmatch(c["id"])
    ):
        return False
    if c.get("format") not in ("glb", "obj", "stl") or not isinstance(
        c.get("sha256"), str
    ):
        return False
    if not re.fullmatch(r"[a-f0-9]{64}", c["sha256"]):
        return False
    for field in ("triangles", "vertices", "materials", "when", "skipped"):
        n = c.get(field, 0)
        if type(n) is not int or not 0 <= n < 1 << 48:
            return False
    for field in ("width", "length", "height"):
        n = c.get(field)
        if type(n) not in (int, float) or not 0 <= n <= 6 or not math.isfinite(n):
            return False
    for k in ("fallback", "textures_ignored", "alpha_ignored", "delivered"):
        if k in c and type(c[k]) is not bool:
            return False
    return True


def _public(entry):
    return {
        key: entry[key]
        for key in (
            "format",
            "triangles",
            "vertices",
            "materials",
            "skipped",
            "fallback",
            "textures_ignored",
            "alpha_ignored",
            "width",
            "length",
            "height",
            "id",
            "when",
            "delivered",
        )
        if key in entry
    }


@dataclass(frozen=True, slots=True)
class _Prepared:
    item: dict
    stock: list
    mesh: Path | None
    catalogue: Path
    identity: os.stat_result


class Shelf:
    def __init__(self, base: Path):
        self.home = base / "Models"
        self.prints = Impressions(base)
        self.tray = base / "Incoming"
        self.index = self.home / "catalog.json"
        self.seen = {}
        self.page_stamps = {}
        self.pending = {}
        self.stock = []
        self.latest = ""
        self.records = []
        self.error = ""
        self.scan_state = ()
        self._setup()

    def _setup(self):
        try:
            self.tray.mkdir(exist_ok=True, parents=True)
            if (self.home.exists() and not _safe(self.home, True)) or not _safe(
                self.tray, True
            ):
                self.error = "unsafe_path"
                return
            if not self.index.exists():
                return
            if not _safe(self.index) or self.index.stat().st_size > 1048576:
                self.error = "invalid_catalog"
                return
            data = json.loads(self.index.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                self.error = "invalid_catalog"
                return
            for item in data["items"][:_MAX_ENTRIES]:
                if _geometry(item) and (self.home / (item["id"] + ".cny")).is_file():
                    self.stock.append({**_public(item), "sha256": item["sha256"]})
            self.records = [_public(row) for row in self.stock]
            for key, rec in (data.get("seen") or {}).items():
                if (
                    re.fullmatch(r"[0-9a-f]{32}", key)
                    and isinstance(rec, list)
                    and len(rec) == 2
                    and all(type(n) is int for n in rec)
                ):
                    self.seen[key] = tuple(rec)
            last = data.get("last")
            if isinstance(last, str) and _ID.fullmatch(last):
                self.latest = last
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            self.error = "invalid_catalog"
            LOG.warning("Local model catalogue is unavailable")

    def _write_catalogue(self, path, stock, latest):
        with path.open("x", encoding="utf-8") as file:
            json.dump(
                {"items": stock, "last": latest, "seen": self.seen},
                file,
                ensure_ascii=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            file.flush()
            os.fsync(file.fileno())

    def catalogue_stamp(self):
        """Return the current index identity, or None before first publication."""
        if self.error or not _safe(self.home.parent, True):
            raise OSError("Unusable model directory")
        try:
            safe = _safe(self.home, True)
        except FileNotFoundError:
            return None
        if not safe:
            raise OSError("Unusable model directory")
        return _file_stamp(self.index)

    def _save(self, latest=None, *, selection=None):
        if self.error or not self.home.exists() or not _safe(self.home, True):
            return
        previous = self.catalogue_stamp()
        with self._scratch() as scratch:
            temp = Path(scratch) / "catalog.tmp"
            self._write_catalogue(
                temp, self.stock, self.latest if latest is None else latest
            )
            _replace_catalogue(
                temp,
                self.index,
                background=True,
                previous=previous,
                selection=selection,
            )

    def _verified(self, uid):
        if (
            not isinstance(uid, str)
            or not _ID.fullmatch(uid)
            or not self.home.exists()
            or not _safe(self.home, True)
        ):
            return None
        item = next((x for x in self.stock if x["id"] == uid), None)
        if not item:
            return None
        source = self.home / (uid + ".cny")
        try:
            identity = _mesh_identity(source)
            if not identity or identity[1] != item["sha256"]:
                return None
        except FileNotFoundError:
            return None
        return item, identity[0]

    def choose(self, uid, *, save=True):
        if not uid:
            if save:
                self._save("")
            self.latest = ""
            return None
        verified = self._verified(uid)
        if not verified:
            return None
        if save:
            self._save(
                uid, selection=_Selection(self.home / (uid + ".cny"), verified[1])
            )
        self.latest = uid
        return _public(verified[0])

    def _scratch(self):
        if self.error or (self.home.exists() and not _safe(self.home, True)):
            raise OSError("Unusable model directory")
        return tempfile.TemporaryDirectory(
            dir=self.home if self.home.exists() else self.home.parent,
            prefix=".model-",
        )

    def _prepare(self, scratch, blob, suffix, delivered=False):
        # A duplicate needs the same final authorization as a new mesh. Merely
        # verifying the cached object must not select it or change the index.
        digest = hashlib.sha256(suffix.encode("ascii") + b"\x00")
        digest.update(blob)
        uid = digest.hexdigest()[:24]
        verified = self._verified(uid)
        target = self.home / (uid + ".cny")
        mesh = None
        stock = self.stock
        if verified:
            item, identity = verified
        else:
            if target.exists() or target.is_symlink():
                # Never replace an unrelated file or a changed local copy.
                uid = secrets.token_hex(12)
            mesh = scratch / "geometry.cny"
            info = import_model(blob, suffix, mesh)
            checked = _mesh_identity(mesh)
            if not checked:
                raise OSError("Unusable prepared geometry")
            identity, checksum = checked
            item = {
                **info,
                "id": uid,
                "when": int(time.time()),
                "delivered": delivered,
                "sha256": checksum,
            }
            stock = [item, *self.stock[: _MAX_ENTRIES - 1]]
        catalogue = scratch / "catalog.tmp"
        self._write_catalogue(catalogue, stock, uid)
        return _Prepared(item, stock, mesh, catalogue, identity)

    @asynccontextmanager
    async def stage(self, blob, suffix):
        """Decode and sync privately. The caller owns the asset lock throughout."""
        with self._scratch() as scratch:
            work = asyncio.create_task(
                asyncio.to_thread(self._prepare, Path(scratch), blob, suffix)
            )
            try:
                pending = await asyncio.shield(work)
            except asyncio.CancelledError:
                # Do not release the directory or lock while the decoder writes.
                await asyncio.gather(work, return_exceptions=True)
                raise
            yield pending

    def commit(self, pending, *, background=False, expected_catalogue=_SNAPSHOT):
        """Only bounded filesystem switches remain after the final receipt check."""
        previous = self.catalogue_stamp()
        if expected_catalogue is not _SNAPSHOT and previous != expected_catalogue:
            raise OSError("Catalogue changed before publication")
        self.home.mkdir(exist_ok=True)
        if not _safe(self.home, True):
            raise OSError("Unusable model directory")
        uid = pending.item["id"]
        target = self.home / (uid + ".cny")
        source = pending.mesh or target
        if not _Selection(source, pending.identity).unchanged():
            raise OSError("Prepared model changed")
        links = 1
        if pending.mesh:
            if os.name == "nt":
                source.rename(target)
            else:
                # The private staging link survives until scratch cleanup.
                os.link(source, target)
                links = 2
        selection = _Selection(target, pending.identity, links)
        try:
            _replace_catalogue(
                pending.catalogue,
                self.index,
                background=background,
                previous=previous,
                selection=selection,
            )
        except OSError:
            if pending.mesh and _safe(self.home, True) and selection.unchanged():
                target.unlink()
            raise
        self.stock = pending.stock
        self.latest = uid
        self.records = [_public(row) for row in self.stock]
        return _public(pending.item)

    def receive(self, blob, suffix, delivered=False):
        previous = self.catalogue_stamp()
        with self._scratch() as scratch:
            return self.commit(
                self._prepare(Path(scratch), blob, suffix, delivered),
                background=True,
                expected_catalogue=previous,
            )

    def collect(self):
        # Wait for the same modification time and byte count on two polls.
        if self.error:
            return None
        try:
            if not _safe(self.tray, True):
                return None
            tasks = []
            found = set()
            for item in self.tray.iterdir():
                if len(found) > 256:
                    break
                suffix = item.suffix.lower().lstrip(".")
                if suffix not in {
                    "glb",
                    "obj",
                    "stl",
                    "html",
                    "htm",
                    *SUFFIXES,
                } or item.name.startswith((".", "~")):
                    continue
                try:
                    if not _safe(item):
                        continue
                    record = item.lstat()
                    cap = 1024 * 1024 if suffix in {"htm", "html"} else MAX_BYTES
                    if suffix in SUFFIXES:
                        cap = MAX_IMAGE
                    if not 0 < record.st_size <= cap or record.st_nlink != 1:
                        continue
                    key = hashlib.blake2b(
                        item.name.encode("utf-8"), digest_size=16
                    ).hexdigest()
                    found.add(key)
                    stamp = (record.st_mtime_ns, record.st_size)
                    if (
                        self.seen.get(key) == stamp
                        or self.page_stamps.get(key) == stamp
                    ):
                        continue
                    if self.pending.get(key) == stamp:
                        tasks.append((record.st_mtime_ns, key, stamp, item, suffix))
                    self.pending[key] = stamp
                except (FileNotFoundError, PermissionError):
                    continue  # An export may be in the middle of an atomic rename.
            self.pending = {k: v for k, v in self.pending.items() if k in found}
            self.seen = {k: v for k, v in self.seen.items() if k in found}
            if not tasks:
                return None
            _, key, stamp, item, suffix = min(tasks)
            if not _safe(item):
                return None
            with item.open("rb") as stream:
                info = os.fstat(stream.fileno())
                if (info.st_mtime_ns, info.st_size) != stamp or info.st_nlink != 1:
                    return None
                raw = stream.read(MAX_BYTES + 1)
            if len(raw) != stamp[1] or item.lstat().st_mtime_ns != stamp[0]:
                return None
            if suffix in SUFFIXES:
                try:
                    picture = self.prints.receive(raw, suffix)
                except PrintError:
                    self.page_stamps[key] = stamp
                    return {"error": "invalid_image"}
                self.page_stamps[key] = stamp
                return {"print": picture}
            if suffix in ("htm", "html"):
                from station.sites import SiteError, analyze_site

                self.page_stamps[key] = stamp
                try:
                    return {"site": analyze_site(raw)}
                except SiteError:
                    return {"error": "invalid_site"}
            self.seen[key] = stamp
            try:
                return self.receive(raw, suffix, True)
            except OSError:
                # This write has no catalogue receipt. The next scan may retry.
                self.seen.pop(key, None)
                raise
            except ModelError:
                self._save()
                return {"error": "invalid_model"}
        except OSError as err:
            LOG.warning(
                "The incoming model tray is temporarily unavailable (%s)",
                type(err).__name__,
            )
            return None
