"""Export and import of the personal memory vault (ADR-0044)."""

from __future__ import annotations

import hashlib
import io
import json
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
