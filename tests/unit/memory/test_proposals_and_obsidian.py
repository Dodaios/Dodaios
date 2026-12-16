"""Tests for controllable memory proposals, Obsidian sync & zip import (Lote 14.2)."""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from dodaios.memory.obsidian_sync import export_to_obsidian, import_from_obsidian
from dodaios.memory.proposals import ProposalStore
from dodaios.memory.vault.foreign_import import parse_upload_bytes
from dodaios.memory.vault.models import content_hash


@dataclass
class _FakeMemory:
    id: str
    text: str
    kind: str = "project"
    scope: str = "global"
    recorded_at: str = "2026-12-14T10:00:00Z"

    @property
    def content_hash(self) -> str:
        return content_hash(self.kind, self.text)


@dataclass
class _FakeVault:
    items: list[_FakeMemory] = field(default_factory=list)
    remembered: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)

    def list(self, **kwargs: Any) -> list[_FakeMemory]:
        return list(self.items)

    def get(self, memory_id: str) -> _FakeMemory | None:
        return next((item for item in self.items if item.id == memory_id), None)

    def remember(self, text: str, kind: str = "project", **kwargs: Any) -> Any:
        self.remembered.append((text, kind, kwargs))
        mem = _FakeMemory(id=f"mem-{len(self.items) + 1}", text=text, kind=kind)
        self.items.append(mem)
        return type("_Result", (), {"action": "added", "memory": mem})()


def test_proposal_store_dedup_approve_and_reject(tmp_path: Path) -> None:
    store = ProposalStore(path=tmp_path / "proposals.json")
    p1 = store.propose("Ship Dodaios v2 roadmap cleanly", kind="project", origin="imported")
    p_dup = store.propose("ship dodaios v2 roadmap cleanly", kind="project")
    p2 = store.propose("Second candidate memory note", kind="preference", origin="inferred")

    assert p_dup.id == p1.id
    assert [p.id for p in store.list()] == [p1.id, p2.id]

    vault = _FakeVault()
    result = store.approve(p1.id, vault)
    assert result.action == "added"
    assert len(vault.remembered) == 1
    assert vault.remembered[0][0] == "Ship Dodaios v2 roadmap cleanly"
    assert [p.id for p in store.list()] == [p2.id]

    assert store.reject(p2.id) is True
    assert store.reject("unknown-id") is False
    assert store.list() == []

    with pytest.raises(ValueError):
        store.propose("no")


def test_obsidian_export_and_import_proposes_only_new_notes(tmp_path: Path) -> None:
    vault = _FakeVault(
        items=[
            _FakeMemory(id="abcd1234ef56", text="Architecture decision: keep vault controllable"),
        ]
    )
    export_dir = tmp_path / "obsidian"
    export_report = export_to_obsidian(vault, export_dir)
    assert export_report.exported == 1

    # Add an external note written manually in Obsidian.
    (export_dir / "manual-idea.md").write_text(
        "---\nkind: project\n---\n\nBuild offline Obsidian bidirectional sync.",
        encoding="utf-8",
    )
    (export_dir / "tiny.md").write_text("---\nkind: project\n---\n\nhi", encoding="utf-8")

    proposals = ProposalStore(path=tmp_path / "proposals.json")
    import_report = import_from_obsidian(
        export_dir,
        vault,
        lambda text, **kw: proposals.propose(text, **kw),
    )
    assert import_report.unchanged == 1
    assert import_report.proposed == 1
    assert import_report.skipped == ["tiny.md"]
    staged = proposals.list()
    assert len(staged) == 1
    assert "Obsidian bidirectional sync" in staged[0].text

    # Editing the note body in Obsidian must come back as a proposal: the
    # stale frontmatter hash alone cannot mark it unchanged.
    note = next(export_dir.glob("2026-12-14-*.md"))
    head, _, _ = note.read_text(encoding="utf-8").partition("\n\n")
    note.write_text(head + "\n\nEdited in Obsidian: vault stays controllable.", encoding="utf-8")

    second = import_from_obsidian(
        export_dir,
        vault,
        lambda text, **kw: proposals.propose(text, **kw),
    )
    assert second.unchanged == 0
    assert any("Edited in Obsidian" in p.text for p in proposals.list())


def test_parse_upload_bytes_unpacks_chatgpt_zip_and_rejects_corrupt_zip() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "conversations.json",
            json.dumps(
                [
                    {
                        "mapping": {
                            "n1": {
                                "message": {
                                    "author": {"role": "user"},
                                    "content": {
                                        "parts": [
                                            "I prefer TypeScript strict mode in frontend apps."
                                        ]
                                    },
                                }
                            }
                        }
                    }
                ]
            ),
        )
    parsed = parse_upload_bytes("export.zip", buf.getvalue())
    assert any("TypeScript strict mode" in line for line in parsed.said)

    bad = parse_upload_bytes("broken.zip", b"not-a-zip")
    assert bad.said == [] and bad.facts == []
