"""Export and import of the personal memory vault (ADR-0044)."""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile

import pytest

from dodaios.memory.vault import KINDS, MemoryVault
from dodaios.memory.vault.portable import (
    BundleError,
    bundle_files,
    export_bundle,
    export_markdown,
    export_zip_bytes,
    import_bundle,
    read_bundle,
)


def _clock() -> str:
    return "2026-03-01T10:00:00+00:00"


@pytest.fixture
def source(tmp_path) -> MemoryVault:
    v = MemoryVault(tmp_path / "a.db", clock=_clock)
    old = v.remember("I live in Hamburg.", "profile", entities=["Hamburg"]).memory
    v.supersede(old.id, "I live in Berlin.", entities=["Berlin"])
    v.remember("Prefers German replies.", "preference", pinned=True)
    gone = v.remember("Secret crush on Alex.", "relationship", entities=["Alex"]).memory
    v.forget(gone.id)
    yield v
    v.close()


def test_folder_round_trip_is_lossless_and_idempotent(source, tmp_path):
    bundle = export_bundle(source, tmp_path / "bundle")
    assert (bundle / "manifest.json").exists()
    assert (bundle / "items" / "dodaios.memory.jsonl").exists()

    with MemoryVault(tmp_path / "b.db", clock=_clock) as target:
        first = import_bundle(target, bundle)
        assert first.added == 3 and not first.errors
        assert {m.text for m in target.list()} == {"I live in Berlin.", "Prefers German replies."}
        current = next(m for m in target.list() if m.kind == "profile")
        assert [m.text for m in target.history(current.id)] == [
            "I live in Hamburg.",
            "I live in Berlin.",
        ]
        assert any(m.pinned for m in target.list())

        second = import_bundle(target, bundle)
        assert second.added == 0 and second.skipped == 3
        assert target.stats()["all_versions"] == 3


def test_tombstones_travel_and_erase_on_the_other_side(source, tmp_path):
    with MemoryVault(tmp_path / "b.db", clock=_clock) as target:
        target.remember("Secret crush on Alex.", "relationship")
        import_bundle(target, export_zip_bytes(source))
        assert target.search("Alex") == []
        assert target.remember(
            "Secret crush on Alex.", "relationship", origin="inferred"
        ).action == ("blocked")


def test_zip_file_export_and_wrapped_folder_zip(source, tmp_path):
    path = export_bundle(source, tmp_path / "memory.zip")
    assert read_bundle(path)["manifest.json"]

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in read_bundle(path).items():
            zf.writestr(f"my-memory/{name}", data)
    assert "manifest.json" in read_bundle(buffer.getvalue())


def test_tampered_bundle_is_rejected(source, tmp_path):
    bundle = export_bundle(source, tmp_path / "bundle")
    items = bundle / "items" / "dodaios.memory.jsonl"
    items.write_text(
        items.read_text(encoding="utf-8").replace("Berlin", "Munich"), encoding="utf-8"
    )
    with pytest.raises(BundleError, match="checksum"):
        read_bundle(bundle)


def test_foreign_or_unsafe_bundles_are_rejected(tmp_path):
    with pytest.raises(BundleError):
        read_bundle(b"not a zip")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": "other", "version": "1"}))
    with pytest.raises(BundleError, match="format"):
        read_bundle(buffer.getvalue())
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("../evil.txt", "x")
    with pytest.raises(BundleError, match="unsafe"):
        read_bundle(buffer.getvalue())


def test_markdown_export_lists_current_memories(source, tmp_path):
    out = export_markdown(source, tmp_path / "md")
    index = (out / "MEMORY.md").read_text(encoding="utf-8")
    assert "[About me](profile.md)" in index
    profile = (out / "profile.md").read_text(encoding="utf-8")
    assert "I live in Berlin." in profile and "Hamburg" not in profile
    assert "Alex" not in "".join(p.read_text(encoding="utf-8") for p in out.iterdir())


# -- the bundle is a Portable Memory (.mem) bundle ---------------------------------


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_the_bundle_follows_the_mem_format(source):
    files = bundle_files(source)
    manifest = json.loads(files["manifest.json"])
    data = {
        name: body for name, body in files.items() if name not in ("manifest.json", "CHECKSUMS")
    }

    # Every field the format requires of a manifest, and the app's own next to them.
    assert {
        "format",
        "generator",
        "conformanceLevel",
        "createdAt",
        "exportMode",
        "schemaVersion",
        "embeddingModel",
        "embeddingDim",
        "embeddingsIncluded",
        "capabilities",
        "counts",
        "files",
    } <= set(manifest)
    assert manifest["format"] == "1.2.0" and manifest["generator"].startswith("dodaios/")
    assert manifest["createdAt"] == "2026-03-01T10:00:00Z"
    assert manifest["app"] == "dodaios" and manifest["vault_id"] == source.vault_id

    # Its own rows are under its own names: the format has an ``episode`` and a
    # ``preference`` kind of its own, and rows there would be read as those.
    assert set(data) == {
        "items/dodaios.memory.jsonl",
        "items/dodaios.entity.jsonl",
        "items/dodaios.audit.jsonl",
        "items/dodaios.tombstone.jsonl",
        "audit/tombstones.jsonl",
    }
    assert manifest["counts"] == {
        "dodaios.memory": 3,
        "dodaios.entity": 2,
        "dodaios.audit": len(source.audit_log()),
        "dodaios.tombstone": 1,
        "tombstone": 1,
    }

    # The manifest and CHECKSUMS name the data files, with the same hashes, and
    # the manifest holds the hash of CHECKSUMS rather than being listed in it.
    assert manifest["files"] == [
        {"path": name, "sha256": _sha256(body), "bytes": len(body)}
        for name, body in sorted(data.items())
    ]
    assert files["CHECKSUMS"].decode() == "".join(
        f"{_sha256(body)}  {name}\n" for name, body in sorted(data.items())
    )
    assert manifest["bundleDigest"] == _sha256(files["CHECKSUMS"])

    # One object per line with its keys sorted and no spaces, which the format
    # requires of the manifest and of its own records.
    for name, body in files.items():
        if name == "CHECKSUMS":
            continue
        for line in body.decode("utf-8").splitlines():
            again = json.dumps(
                json.loads(line), ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            assert line == again, name


def test_a_forgotten_memory_is_written_as_the_formats_tombstone_and_as_our_own(source):
    files = bundle_files(source)
    (own,) = [json.loads(line) for line in files["items/dodaios.tombstone.jsonl"].splitlines()]
    (standard,) = [json.loads(line) for line in files["audit/tombstones.jsonl"].splitlines()]

    assert own == source.tombstones()[0]
    assert standard == {
        "id": f"tomb_{own['id']}",
        "op": "delete",
        "targetKind": "dodaios.memory",
        "targetID": own["id"],
        "deletedAt": "2026-03-01T10:00:00Z",
        "actor": "dodaios",
        "reason": "user request",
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


@pytest.mark.parametrize(
    "stored",
    ["last week", "0001-01-01T00:00:00+23:59", "9999-12-31T23:59:59-23:59"],
    ids=["no-time", "before-the-calendar-in-utc", "after-the-calendar-in-utc"],
)
def test_a_forgotten_at_that_is_no_usable_time_does_not_stop_the_export(tmp_path, stored):
    # An import stores what a bundle says. The format's tombstone needs a time,
    # so a value that gives none gets the export's; our own row keeps it as stored.
    with MemoryVault(tmp_path / "a.db", clock=_clock) as vault:
        vault.apply_tombstone("mem_x", "sha256:" + "0" * 64, stored, "imported")
        files = bundle_files(vault)

    assert json.loads(files["audit/tombstones.jsonl"])["deletedAt"] == "2026-03-01T10:00:00Z"
    assert json.loads(files["items/dodaios.tombstone.jsonl"])["forgotten_at"] == stored


def _files_before_mem(vault: MemoryVault) -> dict[str, bytes]:
    """The bundle of ``vault`` as it was written before the ``.mem`` layout."""

    def lines(rows) -> bytes:
        return "".join(
            json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows
        ).encode()

    memories = vault.list(include_closed=True)
    files: dict[str, bytes] = {}
    for kind in KINDS:
        rows = [m.to_dict() for m in memories if m.kind == kind]
        if rows:
            files[f"items/{kind}.jsonl"] = lines(rows)
    files["entities.jsonl"] = lines(
        {"id": e["id"], "name": e["name"], "created_at": e["created_at"]} for e in vault.entities()
    )
    files["audit/log.jsonl"] = lines(vault.audit_log())
    files["audit/tombstones.jsonl"] = lines(vault.tombstones())
    stats = vault.stats()
    manifest = {
        "format": "portable-memory",
        "version": "1.0",
        "app": "dodaios",
        "vault_id": vault.vault_id,
        "created_at": vault.now(),
        "counts": {
            "memories": len(memories),
            "current": stats["current"],
            "entities": stats["entities"],
            "tombstones": stats["forgotten"],
        },
        "kinds": list(KINDS),
    }
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
    files["CHECKSUMS"] = "".join(
        f"{_sha256(body)}  {name}\n" for name, body in sorted(files.items())
    ).encode()
    return files


def _zipped(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, body in files.items():
            zf.writestr(name, body)
    return buffer.getvalue()


def test_a_bundle_from_before_the_mem_layout_still_imports(source, tmp_path):
    old = _zipped(_files_before_mem(source))

    with MemoryVault(tmp_path / "b.db", clock=_clock) as target:
        target.remember("Secret crush on Alex.", "relationship")
        first = import_bundle(target, old)

        assert first.added == 3 and first.forgotten == 1 and not first.errors
        assert {m.text for m in target.list()} == {"I live in Berlin.", "Prefers German replies."}
        assert target.search("Alex") == []
        assert import_bundle(target, old).added == 0

    tampered = _files_before_mem(source)
    tampered["manifest.json"] += b" "
    with pytest.raises(BundleError, match="checksum"):
        read_bundle(_zipped(tampered))


def test_a_bundle_another_tool_rewrote_still_imports(source, tmp_path):
    # A reader of the format keeps files it does not know and writes a manifest
    # of its own, without this app's keys. The rows are still ours.
    files = bundle_files(source)
    manifest = json.loads(files["manifest.json"])
    for key in ("app", "vault_id", "kinds"):
        del manifest[key]
    manifest["generator"] = "another-tool/1.0"
    files["manifest.json"] = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()

    with MemoryVault(tmp_path / "b.db", clock=_clock) as target:
        report = import_bundle(target, _zipped(files))

        assert report.added == 3 and report.forgotten == 1 and not report.errors


def test_another_apps_mem_bundle_is_refused_and_says_why():
    episode = b'{"id":"ep_1","summary":"Prefers tea"}\n'
    manifest = {"format": "1.2.0", "generator": "another-app/3.1", "counts": {"episode": 1}}
    files = {"items/episode.jsonl": episode, "manifest.json": json.dumps(manifest).encode()}

    with pytest.raises(BundleError, match="another app.*another-app/3.1"):
        read_bundle(_zipped(files))

    manifest["format"] = "2.0.0"
    files["manifest.json"] = json.dumps(manifest).encode()
    with pytest.raises(BundleError, match="unsupported bundle version '2.0.0'"):
        read_bundle(_zipped(files))


# -- a bundle another tool has changed ---------------------------------------------


def _resealed(files: dict[str, bytes]) -> dict[str, bytes]:
    """``files`` with the CHECKSUMS and the manifest a tool writes after changing a file."""
    data = {n: body for n, body in files.items() if n not in ("manifest.json", "CHECKSUMS")}
    checksums = "".join(f"{_sha256(body)}  {n}\n" for n, body in sorted(data.items())).encode()
    manifest = json.loads(files["manifest.json"])
    manifest["files"] = [
        {"path": n, "sha256": _sha256(body), "bytes": len(body)} for n, body in sorted(data.items())
    ]
    manifest["counts"] = {
        "tombstone" if n == "audit/tombstones.jsonl" else n[len("items/") : -len(".jsonl")]: (
            body.count(b"\n")
        )
        for n, body in data.items()
    }
    manifest["bundleDigest"] = _sha256(checksums)
    sealed = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    return {**data, "CHECKSUMS": checksums, "manifest.json": sealed}


def _tombstone(kind: str, target: str, op: str = "delete", reason: str = "asked there") -> bytes:
    """One line of ``audit/tombstones.jsonl`` as a tool of the format writes it."""
    row = {
        "id": f"tomb_{target}",
        "op": op,
        "targetKind": kind,
        "targetID": target,
        "deletedAt": "2026-04-01T08:00:00Z",
        "actor": "another-tool",
        "reason": reason,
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
    line = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (line + "\n").encode()


def _state(vault: MemoryVault) -> tuple:
    """All a vault holds, to tell whether an import changed anything."""
    return (
        [m.to_dict() for m in vault.list(include_closed=True)],
        vault.tombstones(),
        vault.audit_log(),
    )


def test_a_deletion_another_tool_recorded_is_applied_and_its_row_stays_out(source, tmp_path):
    # A tool of the format carries our files along as they are. Asked to delete
    # one of our memories it writes a tombstone of the format: the row stays in
    # the file of memories, and our own list of forgotten memories does not
    # have it.
    files = bundle_files(source)
    gone = next(m for m in source.list() if m.kind == "preference")
    files["audit/tombstones.jsonl"] += _tombstone("dodaios.memory", gone.id)
    files["audit/tombstones.jsonl"] += _tombstone("episode", "ep_1")
    assert gone.id.encode() in files["items/dodaios.memory.jsonl"]
    assert gone.id.encode() not in files["items/dodaios.tombstone.jsonl"]
    changed = _zipped(_resealed(files))

    with MemoryVault(tmp_path / "b.db", clock=_clock) as target:
        report = import_bundle(target, changed)

        # Alex is in both lists and counts once; the episode is not ours.
        assert report.added == 2 and report.forgotten == 2 and not report.errors
        assert {m.text for m in target.list()} == {"I live in Berlin."}
        assert not target.has(gone.id)
        assert {
            "id": gone.id,
            "content_hash": gone.content_hash,
            "forgotten_at": "2026-04-01T08:00:00Z",
            "reason": "asked there",
        } in target.tombstones()
        assert target.remember(gone.text, gone.kind, origin="inferred").action == "blocked"
        assert import_bundle(target, changed).added == 0 and not target.has(gone.id)

    with MemoryVault(tmp_path / "c.db", clock=_clock) as holder:
        # A vault that has the memory, from the bundle as it was before.
        import_bundle(holder, export_zip_bytes(source))
        assert holder.has(gone.id)

        import_bundle(holder, changed)

        assert not holder.has(gone.id) and holder.search("German") == []


def test_a_deletion_whose_row_is_gone_takes_the_hash_from_the_vault_or_goes_by_id(source, tmp_path):
    before = export_zip_bytes(source)
    files = bundle_files(source)
    gone = next(m for m in source.list() if m.kind == "preference")
    # The format's other way to delete, which also removes the text: the same here.
    files["audit/tombstones.jsonl"] += _tombstone("dodaios.memory", gone.id, op="redact")
    memories = files["items/dodaios.memory.jsonl"].splitlines(keepends=True)
    files["items/dodaios.memory.jsonl"] = b"".join(
        line for line in memories if gone.id.encode() not in line
    )
    changed = _zipped(_resealed(files))

    with MemoryVault(tmp_path / "b.db", clock=_clock) as holder:
        import_bundle(holder, before)

        import_bundle(holder, changed)

        assert not holder.has(gone.id)
        assert _forgotten_hash(holder, gone.id) == gone.content_hash
        knows = export_zip_bytes(holder)

    with MemoryVault(tmp_path / "c.db", clock=_clock) as fresh:
        import_bundle(fresh, changed)
        assert _forgotten_hash(fresh, gone.id) == ""

        # The id keeps the row out when an older bundle still has it, and the
        # deletion travels on in the next export.
        assert import_bundle(fresh, before).added == 0 and not fresh.has(gone.id)
        again = export_zip_bytes(fresh)

        # A bundle that knows the hash adds it, and the sentence is blocked.
        import_bundle(fresh, knows)
        assert _forgotten_hash(fresh, gone.id) == gone.content_hash
        assert fresh.remember(gone.text, gone.kind, origin="inferred").action == "blocked"

    with MemoryVault(tmp_path / "d.db", clock=_clock) as third:
        carried = import_bundle(third, again)
        assert carried.added == 2 and carried.forgotten == 2 and not carried.errors
        assert import_bundle(third, before).added == 0 and not third.has(gone.id)


def _forgotten_hash(vault: MemoryVault, memory_id: str) -> str:
    return next(row["content_hash"] for row in vault.tombstones() if row["id"] == memory_id)


def test_a_later_version_of_a_deleted_one_can_still_be_forgotten(source, tmp_path):
    # Another tool deleted the older version only. The newer one named it as
    # the version it replaced, and a pointer at a row that is not there breaks
    # forgetting the memory in the app.
    files = bundle_files(source)
    older = next(m for m in source.list(include_closed=True) if "Hamburg" in m.text)
    files["audit/tombstones.jsonl"] += _tombstone("dodaios.memory", older.id)
    changed = _zipped(_resealed(files))

    with MemoryVault(tmp_path / "b.db", clock=_clock) as target:
        import_bundle(target, changed)
        newer = next(m for m in target.list() if m.kind == "profile")

        assert not target.has(older.id) and newer.supersedes_id is None
        assert [m.text for m in target.history(newer.id)] == ["I live in Berlin."]
        assert target.forget(newer.id) == 1 and target.search("Berlin") == []


def test_a_record_ends_at_a_line_feed_and_nowhere_else(source, tmp_path):
    # JSON may hold U+2028, U+2029 and U+0085 unescaped inside a string, and a
    # tool of the format writes them that way. They do not end a record.
    reason = "one\u2028two\u2029three\u0085four"
    files = bundle_files(source)
    gone = next(m for m in source.list() if m.kind == "preference")
    files["audit/tombstones.jsonl"] += _tombstone("episode", "ep_1", reason=reason)
    files["audit/tombstones.jsonl"] += _tombstone("dodaios.memory", gone.id, reason=reason)
    assert reason.encode() in files["audit/tombstones.jsonl"]

    with MemoryVault(tmp_path / "b.db", clock=_clock) as target:
        report = import_bundle(target, _zipped(_resealed(files)))

        assert report.forgotten == 2 and not report.errors
        assert reason in {row["reason"] for row in target.tombstones()}
        again = export_zip_bytes(target)

    # The vault's own export now has that reason in it, and reads back.
    with MemoryVault(tmp_path / "c.db", clock=_clock) as third:
        assert import_bundle(third, again).forgotten == 2


_STANDARD = "audit/tombstones.jsonl"
_OWN = "items/dodaios.tombstone.jsonl"
#: A value nested deeper than a JSON reader follows.
_DEEP = b"[" * 100_000 + b"]" * 100_000


@pytest.mark.parametrize(
    ("name", "line"),
    [
        (_STANDARD, b'{"op":"delete","targetKind":"dodaios.memory"}\n'),
        (_STANDARD, b'{"op":"delete","targetKind":"dodaios.memory","targetID":""}\n'),
        (_STANDARD, b'{"op":"delete","targetID":"mem_1"}\n'),
        (_STANDARD, b'{"op":"expire","targetKind":"dodaios.memory","targetID":"mem_1"}\n'),
        (_STANDARD, b'{"op":"delete","targetKind":"dodaios.entity","targetID":"ent_1"}\n'),
        (_STANDARD, b'{"op":"delete","targetKind":"dodaios.memory","targetID":"\\ud83d"}\n'),
        (_STANDARD, b'{"targetKind":"episode","targetID":' + _DEEP + b"}\n"),
        (_STANDARD, b'["mem_1"]\n'),
        (_STANDARD, b"mem_1\n"),
        (_OWN, b'{"content_hash":"sha256:00"}\n'),
        (_OWN, b'{"id":"mem_1"}\n'),
        (_OWN, b'{"id":"mem_1","content_hash":"sha256:00","reason":"\\ud83d"}\n'),
        ("items/dodaios.memory.jsonl", b"mem_1\n"),
    ],
    ids=[
        "no-target",
        "empty-target",
        "no-kind",
        "unknown-op",
        "another-record-of-ours",
        "half-a-character",
        "nested-too-deep",
        "not-an-object",
        "not-json",
        "own-row-without-id",
        "own-row-without-hash",
        "own-row-with-half-a-character",
        "memories-not-json",
    ],
)
def test_a_deletion_that_cannot_be_applied_refuses_the_bundle_and_changes_nothing(
    source, tmp_path, name, line
):
    files = bundle_files(source)
    files[name] += line
    unclear = _zipped(_resealed(files))

    with MemoryVault(tmp_path / "b.db", clock=_clock) as target:
        target.remember("Secret crush on Alex.", "relationship")
        before = _state(target)

        with pytest.raises(BundleError, match=re.escape(name)):
            import_bundle(target, unclear)

        # Not even the deletion the bundle has in good order was applied.
        assert _state(target) == before and target.search("Alex")


def _damaged(files: dict[str, bytes], how: str) -> dict[str, bytes]:
    """``files`` no longer as the manifest has them, in one of the ways below."""
    files = dict(files)
    manifest = json.loads(files["manifest.json"])
    memories = "items/dodaios.memory.jsonl"
    if how == "no CHECKSUMS":
        del files["CHECKSUMS"]
    elif how == "other CHECKSUMS":
        files["CHECKSUMS"] += b"0" * 64 + b"  attachments/photo.bin\n"
    elif how == "file changed":
        # The file and CHECKSUMS agree, and the manifest has the hash of that
        # CHECKSUMS: only its list of files still has the hash of the old file.
        body = files[memories].replace(b"Berlin", b"Munich")
        old, new = _sha256(files[memories]).encode(), _sha256(body).encode()
        files.update({memories: body, "CHECKSUMS": files["CHECKSUMS"].replace(old, new)})
        manifest["bundleDigest"] = _sha256(files["CHECKSUMS"])
    elif how == "file added":
        files["items/dodaios.note.jsonl"] = b'{"id":"note_1"}\n'
    elif how == "file removed":
        del files["items/dodaios.entity.jsonl"]
    elif how == "no list of files":
        del manifest["files"]
    files["manifest.json"] = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    return files


@pytest.mark.parametrize(
    ("how", "says"),
    [
        ("no CHECKSUMS", "missing CHECKSUMS"),
        ("other CHECKSUMS", "checksum mismatch: CHECKSUMS"),
        ("file changed", "checksum mismatch: items/dodaios.memory.jsonl"),
        ("file added", "file not listed in manifest.json: items/dodaios.note.jsonl"),
        ("file removed", "missing file listed in manifest.json: items/dodaios.entity.jsonl"),
        ("no list of files", "does not list the files"),
    ],
)
def test_a_bundle_that_is_not_as_its_manifest_has_it_is_refused_and_changes_nothing(
    source, tmp_path, how, says
):
    damaged = _zipped(_damaged(bundle_files(source), how))

    with MemoryVault(tmp_path / "b.db", clock=_clock) as target:
        target.remember("Secret crush on Alex.", "relationship")
        before = _state(target)

        with pytest.raises(BundleError, match=re.escape(says)):
            import_bundle(target, damaged)

        assert _state(target) == before and target.search("Alex")


def test_an_import_does_not_bring_back_a_forgotten_sentence_with_another_id(tmp_path):
    sentence = "My ex partner is called Robin Example."
    with (
        MemoryVault(tmp_path / "laptop.db") as laptop,
        MemoryVault(tmp_path / "desktop.db") as desktop,
    ):
        mine = laptop.remember(sentence, "relationship").memory
        desktop.remember(sentence, "profile")
        laptop.forget(mine.id)
        assert import_bundle(laptop, export_zip_bytes(desktop)).skipped == 1
        assert laptop.list() == []


def test_an_old_backup_does_not_bring_back_a_sentence_that_was_forgotten_twice(tmp_path):
    sentence = "My ex partner is called Robin Example."
    with MemoryVault(tmp_path / "own.db") as own:
        first = own.remember(sentence, "relationship").memory
        backup = export_zip_bytes(own)
        own.forget(first.id)
        own.forget(own.remember(sentence, "relationship").memory.id)
        import_bundle(own, backup)
        assert own.list() == []


def test_a_bundle_keeps_what_its_vault_had_saved_again(tmp_path):
    """An older vault can hold a sentence next to the tombstone of its other kind."""
    sentence = "The user likes tea."
    with MemoryVault(tmp_path / "old.db") as old, MemoryVault(tmp_path / "new.db") as new:
        old.forget(old.remember(sentence, "profile").memory.id)
        row = old.tombstones()[0]
        old.remember(sentence, "preference")
        old.apply_tombstone(row["id"], row["content_hash"], row["forgotten_at"], row["reason"])
        import_bundle(new, export_zip_bytes(old))
        assert [m.text for m in new.list()] == [sentence]
