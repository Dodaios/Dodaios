"""Export and import of the personal memory vault (ADR-0044).

Two outputs:

- **Bundle** (lossless, re-importable), a Portable Memory (``.mem``) bundle,
  an open format for AI memory: ``manifest.json``, ``CHECKSUMS``,
  ``audit/tombstones.jsonl`` and one file per record type under ``items/``.
  As a folder or a zip file. The vault's own rows are in the files named
  ``items/dodaios.*.jsonl``, which a reader of the format carries along
  unchanged.
- **Markdown** (readable): ``MEMORY.md`` plus one file per kind, which opens in
  any Markdown editor, Obsidian included.

Import holds the files against the manifest, then applies the deletions (the
vault's own rows and the format's tombstones that name a memory), then inserts
every memory whose id and content are unknown, so importing the same bundle
twice changes nothing. A bundle written before the ``.mem`` layout
(``"format": "portable-memory"``) imports as it always did.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import zipfile
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dodaios import __version__
from dodaios.core.uploads import read_zip_member
from dodaios.memory.vault.models import EVERYONE, KINDS, Memory
from dodaios.memory.vault.store import SCHEMA_VERSION, MemoryVault

log = logging.getLogger(__name__)

#: The layout written before the ``.mem`` one. It is still read.
FORMAT = "portable-memory"
FORMAT_VERSION = "1.0"
APP = "dodaios"

#: The version of the Portable Memory format the export writes, and its
#: specification.
MEM_FORMAT = "1.2.0"
MEM_SPEC = "https://github.com/MacPaw/portable-memory/blob/main/Spec/portable-memory-spec.md"

# The vault's own record types. The names carry the app as a prefix because the
# format has kinds of its own called ``episode`` and ``preference``, and rows
# under those names would be read as those kinds.
_OWN = "items/dodaios."
_MEMORIES = f"{_OWN}memory.jsonl"
_ENTITIES = f"{_OWN}entity.jsonl"
_AUDIT = f"{_OWN}audit.jsonl"
_FORGOTTEN = f"{_OWN}tombstone.jsonl"
_TOMBSTONES = "audit/tombstones.jsonl"

# A bundle is text: the list of memories and a few small files. The
# limits below are far above any real vault. They keep a crafted archive from
# filling memory or keeping the import busy for minutes.
MAX_BUNDLE_FILE_BYTES = 200 * 1024 * 1024
MAX_BUNDLE_TOTAL_BYTES = 400 * 1024 * 1024
MAX_BUNDLE_ENTRIES = 2000
#: A zip's own list of its entries (the central directory). ``zipfile`` builds
#: one object per entry while it opens an archive, before any limit here could
#: count them, so the declared size of that list is checked first.
MAX_BUNDLE_DIRECTORY_BYTES = 512 * 1024

#: The files an import reads. Anything else in a bundle (the readable copy and
#: ``memories.json`` of the "everything" download, what an archive tool adds)
#: is never opened.
_BUNDLE_FILES = frozenset(
    {
        "manifest.json",
        "CHECKSUMS",
        "entities.jsonl",
        "audit/log.jsonl",
        "audit/tombstones.jsonl",
    }
)
# Not a name that starts with a dot: ``._name`` is what macOS writes next to a
# file on a volume of another kind, and an archive tool packs it along.
_ITEMS_FILE = re.compile(r"items/(?!\.)[a-z0-9_.-]{1,64}\.jsonl")
_MEM_VERSION = re.compile(r"\d+\.\d+\.\d+")

_KIND_TITLES = {
    "profile": "About me",
    "preference": "Preferences",
    "relationship": "People",
    "project": "Projects",
    "procedural": "Standing instructions",
    "episode": "Moments",
    "reference": "Where things are",
    "ephemeral": "For now",
}


class BundleError(ValueError):
    """The bundle is not one this app can read, or it was altered."""


@dataclass
class ImportReport:
    added: int = 0
    skipped: int = 0
    forgotten: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "added": self.added,
            "skipped": self.skipped,
            "forgotten": self.forgotten,
            "errors": list(self.errors),
        }


# -- bundle --------------------------------------------------------------


def bundle_files(vault: MemoryVault) -> dict[str, bytes]:
    """Every file of a bundle, keyed by its path inside the bundle."""
    now = vault.now()
    forgotten = vault.tombstones()
    streams: dict[str, list[dict[str, Any]]] = {
        _MEMORIES: [m.to_dict() for m in vault.list(include_closed=True, subject=EVERYONE)],
        _ENTITIES: [
            {"id": e["id"], "name": e["name"], "created_at": e["created_at"]}
            for e in vault.entities()
        ],
        _AUDIT: vault.audit_log(),
        # A forgotten memory is written twice: as the tombstone every reader of
        # the format applies, and as the vault's own row, whose content hash is
        # what keeps the same sentence from being learned again.
        _TOMBSTONES: [_tombstone(row, now) for row in forgotten],
        _FORGOTTEN: forgotten,
    }
    # The format writes no empty file: a missing one means no records.
    files = {name: _jsonl(rows) for name, rows in streams.items() if rows}
    # CHECKSUMS lists the data files. The manifest is not one of them: it holds
    # the hash of CHECKSUMS.
    checksums = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in sorted(files.items())
    ).encode()
    manifest = {
        "format": MEM_FORMAT,
        "specURL": MEM_SPEC,
        "generator": f"{APP}/{__version__}",
        "conformanceLevel": "L0",
        "createdAt": _utc(now),
        "exportMode": "full",
        "schemaVersion": SCHEMA_VERSION,
        "embeddingModel": "",
        "embeddingDim": 0,
        "embeddingsIncluded": False,
        "capabilities": [],
        "counts": {_kind(name): len(rows) for name, rows in streams.items() if rows},
        "files": [
            {"path": name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
            for name, data in sorted(files.items())
        ],
        "bundleDigest": hashlib.sha256(checksums).hexdigest(),
        # The format lets an app add keys of its own.
        "app": APP,
        "vault_id": vault.vault_id,
        "kinds": list(KINDS),
    }
    files["manifest.json"] = _json(manifest).encode()
    files["CHECKSUMS"] = checksums
    return files


def _kind(name: str) -> str:
    """What the format calls the records of a file: its name under ``items/``."""
    if name == _TOMBSTONES:
        return "tombstone"
    return name.removeprefix("items/").removesuffix(".jsonl")


def _tombstone(row: dict[str, Any], now: str) -> dict[str, Any]:
    """A forgotten memory as the format's tombstone, which names its target by id."""
    try:
        deleted_at = _utc(row["forgotten_at"])
    except (ValueError, OverflowError):
        # An import stores the time its bundle gave, which can be anything: no
        # time at all, or one that leaves the calendar once it is moved to UTC.
        # The format needs a time, and one bad row must not stop every later
        # export.
        log.warning("memory export: tombstone %.80r has no usable time", row["id"])
        deleted_at = _utc(now)
    return {
        "id": f"tomb_{row['id']}",
        "op": "delete",
        "targetKind": _kind(_MEMORIES),
        "targetID": row["id"],
        "deletedAt": deleted_at,
        "actor": APP,
        "reason": row["reason"],
        # The ids of what was erased along with the target. The vault keeps no
        # such list: a forgotten memory is erased together with its versions.
        "derived": {
            "sentenceIDs": [],
            "factIDs": [],
            "edgeIDs": [],
            "entityIDs": [],
            "chunkIDs": [],
            "episodeLinkCount": 0,
            "embeddingCacheKeys": [],
        },
    }


def _utc(stamp: str) -> str:
    """``stamp`` as the format writes a time: UTC, whole seconds, ending in ``Z``."""
    moment = datetime.fromisoformat(stamp)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    # ``isoformat`` and not ``strftime``, which writes a year before 1000
    # without its leading zeros on some systems.
    return moment.astimezone(UTC).replace(microsecond=0, tzinfo=None).isoformat() + "Z"


def export_bundle(vault: MemoryVault, dest: str | Path) -> Path:
    """Write a bundle. A path ending in ``.zip`` gets a zip file, else a folder."""
    dest = Path(dest)
    files = bundle_files(vault)
    if dest.suffix.lower() == ".zip":
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(_zip(files))
        return dest
    for name, data in files.items():
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return dest


def export_zip_bytes(vault: MemoryVault) -> bytes:
    return _zip(bundle_files(vault))


def everything_zip_bytes(vault: MemoryVault) -> bytes:
    """One download with all of it: the lossless bundle (re-importable as is),
    ``memories.json`` (a plain list of the current memories) and
    ``readable/`` (the Markdown pages). The extra files sit outside
    ``CHECKSUMS``, so the zip still imports as a bundle.
    """
    files = bundle_files(vault)
    current = [
        {
            "text": m.text,
            "kind": m.kind,
            "scope": m.scope,
            "origin": m.origin,
            "pinned": m.pinned,
            "entities": list(m.entities),
            "recorded_at": m.recorded_at,
            "valid_from": m.valid_from,
            "valid_to": m.valid_to,
            "due_at": m.due_at,
            "id": m.id,
        }
        for m in vault.list()
    ]
    files["memories.json"] = json.dumps(
        {"memories": current}, ensure_ascii=False, indent=2
    ).encode()
    for name, text in markdown_files(vault).items():
        files[f"readable/{name}"] = text.encode()
    return _zip(files)


def read_bundle(src: str | Path | bytes) -> dict[str, bytes]:
    """Load a bundle from a folder, a zip path or zip bytes and verify it."""
    if isinstance(src, bytes):
        files = _unzip(src)
    else:
        path = Path(src)
        if path.is_dir():
            files = _read_folder(path)
        else:
            files = _unzip(path.read_bytes())
    _verify(files)
    return files


def import_bundle(vault: MemoryVault, src: str | Path | bytes) -> ImportReport:
    files = read_bundle(src)
    report = ImportReport()
    legacy = json.loads(files["manifest.json"]).get("format") == FORMAT
    # Everything is read before the first change to the vault, so that a
    # ``.mem`` bundle with a deletion that cannot be applied is refused whole.
    rows = _memory_rows(files, legacy)
    if legacy:
        forgotten = _rows(files.get(_TOMBSTONES, b""))
    else:
        forgotten = _deletions(vault, files, rows[_MEMORIES])
    forgotten_here = {row["content_hash"] for row in vault.tombstones()}
    for row in forgotten:
        try:
            vault.apply_tombstone(
                str(row["id"]),
                str(row["content_hash"]),
                str(row.get("forgotten_at") or vault.now()),
                str(row.get("reason") or "imported"),
            )
            report.forgotten += 1
        except (KeyError, TypeError) as exc:
            report.errors.append(f"tombstone: {exc}")
    memories: list[Memory] = []
    for name, found in rows.items():
        for row in found:
            try:
                memories.append(Memory.from_dict(row))
            except (TypeError, ValueError) as exc:
                report.errors.append(f"{name}: {exc}")
    # Older versions first, so a row is inserted after the one it replaces.
    memories.sort(key=lambda m: (m.recorded_at, m.id))
    gone = {row["id"] for row in vault.tombstones()}
    for memory in memories:
        if vault.has(memory.id) or vault.has_hash_version(memory):
            report.skipped += 1
            continue
        if isinstance(memory.supersedes_id, str) and memory.supersedes_id in gone:
            # The version it replaced is forgotten. As in a vault that held
            # both when that happened, it points at nothing from here on.
            memory = replace(memory, supersedes_id=None)
        try:
            if vault.insert_imported(memory, forgotten_here):
                report.added += 1
            else:
                report.skipped += 1
        except ValueError as exc:
            report.errors.append(f"{memory.id}: {exc}")
    return report


def _memory_rows(files: dict[str, bytes], legacy: bool) -> dict[str, list[dict[str, Any]]]:
    """The rows of every file of memories, by file.

    Before the ``.mem`` layout every file under ``items/`` held memories. In it
    only one does; the others are not memories.
    """
    if legacy:
        return {name: _rows(files[name]) for name in sorted(files) if name.startswith("items/")}
    return {_MEMORIES: _objects(files, _MEMORIES)}


def _deletions(
    vault: MemoryVault, files: dict[str, bytes], memories: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Every memory a ``.mem`` bundle says is forgotten, once, as the vault's own row.

    A deletion can be in two places. The vault's own rows carry the content
    hash. The format's tombstones are where another tool records a deletion,
    and such a tool keeps the file of memories as it found it: the row it
    deleted is still among ``memories`` and would come back if only our own
    rows were read.

    A row that does not say what it deletes, or that this version cannot
    apply, refuses the bundle.
    """
    forgotten: dict[str, dict[str, Any]] = {}
    for row in _objects(files, _FORGOTTEN):
        if not isinstance(row.get("content_hash"), str):
            raise BundleError(f"{_FORGOTTEN}: a deletion without its content_hash")
        forgotten[_named(row, "id", _FORGOTTEN)] = _storable(row, _FORGOTTEN)
    for row in _objects(files, _TOMBSTONES):
        kind = _named(row, "targetKind", _TOMBSTONES)
        if not kind.startswith(f"{APP}."):
            continue  # a record of another app; none of those is read here
        memory_id = _named(row, "targetID", _TOMBSTONES)
        # Of the vault's records only a memory can be deleted by an import, and
        # only in the two ways the format has: with ``redact`` the text goes as
        # well, which is what forgetting does here anyway.
        if kind != _kind(_MEMORIES) or row.get("op") not in ("delete", "redact"):
            raise BundleError(
                f"{_TOMBSTONES}: a deletion this version cannot apply "
                f"({kind!r:.40}, op {row.get('op')!r:.40})"
            )
        deletion = {
            "id": memory_id,
            "content_hash": "",
            "forgotten_at": row.get("deletedAt"),
            "reason": row.get("reason"),
        }
        forgotten.setdefault(memory_id, _storable(deletion, _TOMBSTONES))
    # The content hash is what keeps the sentence from being learned again. The
    # row a tool deleted still has it, in the bundle or in this vault. A
    # deletion whose row is in neither is applied by its id alone.
    stale = {
        row["id"]: row["content_hash"]
        for row in memories
        if isinstance(row.get("id"), str) and isinstance(row.get("content_hash"), str)
    }
    for row in forgotten.values():
        if not row["content_hash"]:
            held = vault.get(row["id"])
            row["content_hash"] = stale.get(row["id"]) or (held.content_hash if held else "")
    return list(forgotten.values())


def _named(row: dict[str, Any], key: str, name: str) -> str:
    """What a deletion has to say: without it there is no telling what must stay out."""
    value = row.get(key)
    if not isinstance(value, str) or not value:
        raise BundleError(f"{name}: a deletion without its {key}")
    return value


def _storable(row: dict[str, Any], name: str) -> dict[str, Any]:
    """``row`` when the vault can store what it says.

    JSON can spell half of a character (a lone surrogate, written as an
    escape). SQLite takes no such text, and it would say so only after earlier
    deletions were applied.
    """
    try:
        for key in ("id", "content_hash", "forgotten_at", "reason"):
            str(row.get(key) or "").encode("utf-8")
    except UnicodeEncodeError as exc:
        raise BundleError(f"{name}: a deletion with text that is not valid Unicode") from exc
    return row


# -- markdown ------------------------------------------------------------


def markdown_files(vault: MemoryVault) -> dict[str, str]:
    """A readable copy: ``MEMORY.md`` and one page per kind."""
    current = vault.list()
    stats = vault.stats()
    files: dict[str, str] = {}
    index = [
        "# My memory",
        "",
        f"Exported {vault.now()} · {stats['current']} current memories.",
        "",
    ]
    for kind in KINDS:
        items = [m for m in current if m.kind == kind]
        if not items:
            continue
        title = _KIND_TITLES[kind]
        index.append(f"- [{title}]({kind}.md) — {len(items)}")
        page = [
            "---",
            f"kind: {kind}",
            f"count: {len(items)}",
            "---",
            "",
            f"# {title}",
            "",
        ]
        for m in sorted(items, key=lambda m: m.recorded_at):
            line = f"- {m.text}"
            details = []
            if m.entities:
                details.append(", ".join(m.entities))
            # An imported memory's start date is the import, not when it became true.
            if m.valid_from and m.origin != "imported":
                details.append(f"since {m.valid_from[:10]}")
            if m.valid_to:
                details.append(f"until {m.valid_to[:10]}")
            if m.pinned:
                details.append("pinned")
            if details:
                line += f" *({'; '.join(details)})*"
            page.append(f"{line} <!-- {m.id} -->")
        files[f"{kind}.md"] = "\n".join(page) + "\n"
    files["MEMORY.md"] = "\n".join(index) + "\n"
    return files


def export_markdown(vault: MemoryVault, dest: str | Path) -> Path:
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for name, text in markdown_files(vault).items():
        (dest / name).write_text(text, encoding="utf-8")
    return dest


# -- helpers -------------------------------------------------------------


def _json(value: dict[str, Any]) -> str:
    """One object on one line as the format writes it: keys sorted, no spaces."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _jsonl(rows: list[dict[str, Any]]) -> bytes:
    return "".join(_json(r) + "\n" for r in rows).encode()


def _rows(data: bytes) -> list[dict[str, Any]]:
    # A record ends at a line feed and nowhere else. ``splitlines`` would also
    # cut at U+2028, U+2029 and U+0085, which JSON may hold unescaped inside a
    # string and a tool of the format writes that way.
    return [json.loads(line) for line in data.decode("utf-8").split("\n") if line.strip()]


def _objects(files: dict[str, bytes], name: str) -> list[dict[str, Any]]:
    """The rows of one file of a bundle, which has to be one JSON object per line."""
    try:
        rows = _rows(files.get(name, b""))
    except (ValueError, RecursionError) as exc:  # not UTF-8, not JSON, or nested too deep
        raise BundleError(f"{name}: not one JSON object per line") from exc
    if not all(isinstance(row, dict) for row in rows):
        raise BundleError(f"{name}: not one JSON object per line")
    return rows


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(files):
            zf.writestr(name, files[name])
    return buffer.getvalue()


def _is_bundle_file(name: str) -> bool:
    return name in _BUNDLE_FILES or _ITEMS_FILE.fullmatch(name) is not None


def _admit(name: str, size: int, total: int) -> int:
    """Count one bundle file of ``size`` bytes against the limits; the new total."""
    if size > MAX_BUNDLE_FILE_BYTES:
        raise BundleError(f"file too large in bundle: {name}")
    total += size
    if total > MAX_BUNDLE_TOTAL_BYTES:
        raise BundleError("bundle too large: its files exceed the size a memory bundle may have")
    return total


def _read_folder(path: Path) -> dict[str, bytes]:
    """The bundle files of an unpacked bundle; nothing else in the folder is read."""
    candidates = [path / name for name in sorted(_BUNDLE_FILES)]
    candidates += sorted((path / "items").glob("*.jsonl"))
    if len(candidates) > MAX_BUNDLE_ENTRIES:
        raise BundleError("too many files in bundle")
    files: dict[str, bytes] = {}
    total = 0
    for candidate in candidates:
        name = candidate.relative_to(path).as_posix()
        if not candidate.is_file() or not _is_bundle_file(name):
            continue
        if not candidate.resolve().is_relative_to(path.resolve()):
            raise BundleError(f"a link out of the bundle: {name}")
        total = _admit(name, candidate.stat().st_size, total)
        files[name] = candidate.read_bytes()
    return files


def _declared_directory_bytes(data: bytes) -> int | None:
    """How large the zip says its list of entries is; ``None`` when it cannot tell.

    Asked of the standard library's own end-record reader. It is the record
    ``ZipFile`` goes on to use, in its ZIP64 form too, so the two cannot
    disagree about which record counts.
    """
    reader = getattr(zipfile, "_EndRecData", None)
    if reader is None:  # pragma: no cover - an interpreter without the reader
        return None
    try:
        record = reader(io.BytesIO(data))
        return None if not record else int(record[getattr(zipfile, "_ECD_SIZE", 5)])
    except (zipfile.BadZipFile, OSError, IndexError, TypeError, ValueError):
        # Not a zip, or a record it cannot read: ZipFile says so below.
        return None


def _unzip(data: bytes) -> dict[str, bytes]:
    directory = _declared_directory_bytes(data)
    if directory is not None and directory > MAX_BUNDLE_DIRECTORY_BYTES:
        raise BundleError("too many files in bundle")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_BUNDLE_ENTRIES:
                raise BundleError("too many files in bundle")
            members: dict[str, zipfile.ZipInfo] = {}
            for info in infos:
                if info.is_dir():
                    continue
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/"):
                    raise BundleError(f"unsafe path in bundle: {name}")
                members[name] = info
            # A zip of the folder may wrap everything in one top folder.
            if "manifest.json" not in members:
                roots = {n.split("/", 1)[0] for n in members if "/" in n}
                if len(roots) == 1:
                    root = roots.pop() + "/"
                    members = {
                        n[len(root) :]: info for n, info in members.items() if n.startswith(root)
                    }
            files: dict[str, bytes] = {}
            total = 0
            for name, info in members.items():
                if not _is_bundle_file(name):
                    continue
                total = _admit(name, info.file_size, total)
                files[name] = read_zip_member(zf, info)
            return files
    except zipfile.BadZipFile as exc:
        raise BundleError(f"not a zip file, or a damaged one ({exc})") from exc


def _verify(files: dict[str, bytes]) -> None:
    if "manifest.json" not in files:
        raise BundleError("no manifest.json; not a memory bundle")
    try:
        manifest = json.loads(files["manifest.json"])
    except json.JSONDecodeError as exc:
        raise BundleError("manifest.json is not JSON") from exc
    # A ``.mem`` manifest gives the version of the format as its ``format``; the
    # layout before it gave a name there and the version next to it.
    declared = manifest.get("format")
    if declared == FORMAT:
        version = str(manifest.get("version", ""))
    elif isinstance(declared, str) and _MEM_VERSION.fullmatch(declared):
        version = declared
    else:
        raise BundleError(f"unknown bundle format {declared!r}")
    if version.split(".")[0] != FORMAT_VERSION.split(".")[0]:
        raise BundleError(f"unsupported bundle version {version!r}")
    ours = manifest.get("app") == APP or any(name.startswith(_OWN) for name in files)
    if declared != FORMAT and not ours:
        # Another app's ``.mem`` bundle. Its records are in the format's own
        # kinds, which this version does not read yet. Refusing it says so;
        # importing nothing from it would look like a success.
        raise BundleError(
            f"a bundle from another app ({manifest.get('generator')!r}): "
            "only this app's own bundles are read so far"
        )
    if declared != FORMAT:
        _check_against_manifest(manifest, files)
    checksums = files.get("CHECKSUMS")
    if checksums is None:
        return
    for line in checksums.decode("utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, name = line.partition("  ")
        if not _is_bundle_file(name):
            # A file this version does not read (a later format may list more):
            # there is nothing of it here to check.
            continue
        if name not in files:
            raise BundleError(f"missing file listed in CHECKSUMS: {name}")
        if hashlib.sha256(files[name]).hexdigest() != digest:
            raise BundleError(f"checksum mismatch: {name}")


def _check_against_manifest(manifest: dict[str, Any], files: dict[str, bytes]) -> None:
    """Hold what was read against the manifest of a ``.mem`` bundle.

    The manifest names every data file with its hash and gives the hash of
    ``CHECKSUMS``. The checksum lines alone say that the files fit
    ``CHECKSUMS``; they do not say that ``CHECKSUMS`` is the one that was
    exported, or that a file it leaves out belongs to the bundle.
    """
    digest = manifest.get("bundleDigest")
    if digest is not None:
        checksums = files.get("CHECKSUMS")
        if checksums is None:
            raise BundleError("missing CHECKSUMS: the manifest gives its hash")
        if hashlib.sha256(checksums).hexdigest() != digest:
            raise BundleError("checksum mismatch: CHECKSUMS")
    listed = manifest.get("files")
    if not isinstance(listed, list):
        raise BundleError("manifest.json does not list the files of the bundle")
    hashes = {
        entry["path"]: entry.get("sha256")
        for entry in listed
        if isinstance(entry, dict) and isinstance(entry.get("path"), str)
    }
    for name in hashes:
        # As with a line of CHECKSUMS: a later format may list files that are
        # not read here, and of those there is nothing to check.
        if _is_bundle_file(name) and name not in files:
            raise BundleError(f"missing file listed in manifest.json: {name}")
    for name, data in files.items():
        if name in ("manifest.json", "CHECKSUMS"):
            continue
        if name not in hashes:
            raise BundleError(f"file not listed in manifest.json: {name}")
        if hashlib.sha256(data).hexdigest() != hashes[name]:
            raise BundleError(f"checksum mismatch: {name}")
