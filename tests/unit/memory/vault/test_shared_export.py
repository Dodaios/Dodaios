"""Shared agent-memory export bridge (SDD-AGENT-MEMORY-002 WS1)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from dodaios.memory.vault import MemoryVault, shared_export
from dodaios.memory.vault.shared_export import ReadOnlyVault


def _clock() -> str:
    return "2026-03-01T10:00:00+00:00"


@pytest.fixture
def data_dir(tmp_path) -> Path:
    root = tmp_path / "data"
    (root / "memory").mkdir(parents=True)
    (root / "workspace").mkdir(parents=True)
    (root / "agent_instructions").mkdir(parents=True)
    (root / "agents" / "society" / "jarvis").mkdir(parents=True)
    (root / "workspace" / "SOUL.md").write_text("# Soul\nBe helpful.\n", encoding="utf-8")
    (root / "workspace" / "USER.md").write_text("# User\nLikes terse answers.\n", encoding="utf-8")
    (root / "agent_instructions" / "Nelson.md").write_text(
        "# Nelson\nExecutive assistant.\n", encoding="utf-8"
    )
    (root / "agents" / "society" / "jarvis" / "MEMORY.md").write_text(
        "# Jarvis memory\n", encoding="utf-8"
    )
    return root


@pytest.fixture
def vault(data_dir) -> MemoryVault:
    v = MemoryVault(data_dir / "memory" / "vault.db", clock=_clock)
    yield v
    v.close()


def _fake_submit(recorded: list[dict]):
    def _submit(payload: dict, payload_path: Path) -> dict:
        recorded.append(payload)
        return {"status": "persisted", "id": f"id-{len(recorded)}"}

    return _submit


def test_export_submits_each_document_once_then_skips_unchanged(vault, data_dir, tmp_path):
    vault.remember("I live in Hamburg.", "profile")
    vault.remember("Prefers German replies.", "preference", pinned=True)
    export_dir = tmp_path / "export"
    recorded: list[dict] = []

    first = shared_export.export(
        data_dir=data_dir,
        export_dir=export_dir,
        memory_ps1=tmp_path / "memory.ps1",
        submit=_fake_submit(recorded),
    )
    assert first["status"] == "ok"
    # 2 memories + 4 static docs
    assert first["documents"] == 6 and first["persisted"] == 6
    kinds = {p["type"] for p in recorded}
    assert {"convention", "fact", "requirement", "learning"} <= kinds
    assert all(p["agent"] == "nelson" and p["project"] == "personal" for p in recorded)
    assert (export_dir / "pages" / "MEMORY.md").exists()
    assert (export_dir / "pages" / "profile.md").exists()

    second = shared_export.export(
        data_dir=data_dir,
        export_dir=export_dir,
        memory_ps1=tmp_path / "memory.ps1",
        submit=_fake_submit(recorded),
    )
    assert second["unchanged"] == 6 and second["submitted"] == 0
    assert len(recorded) == 6


def test_private_sensitive_and_unsafe_never_export(vault, data_dir, tmp_path):
    vault.remember("Shared fact.", "project")
    vault.remember("Therapy notes.", "episode", scope="private")
    vault.remember("Health detail.", "profile", sensitivity="sensitive")
    vault.remember("My CPF is 123.456.789-10.", "reference")
    export_dir = tmp_path / "export"
    recorded: list[dict] = []

    report = shared_export.export(
        data_dir=data_dir,
        export_dir=export_dir,
        memory_ps1=tmp_path / "memory.ps1",
        submit=_fake_submit(recorded),
    )
    reasons = {s["reason"] for s in report["skipped"]}
    assert "skipped-private" in reasons and "skipped-sensitive" in reasons
    texts = [p["content"] for p in recorded]
    assert not any("Therapy" in t or "Health detail" in t or "CPF" in t for t in texts)
    assert any("Shared fact." in t for t in texts)


def test_read_only_vault_lists_only_current(vault, data_dir):
    old = vault.remember("I live in Hamburg.", "profile").memory
    vault.supersede(old.id, "I live in Berlin.")
    gone = vault.remember("Temporary note.", "episode").memory
    vault.forget(gone.id)

    with ReadOnlyVault(data_dir / "memory" / "vault.db") as ro:
        texts = {m.text for m in ro.list()}
        assert texts == {"I live in Berlin."}
        assert ro.stats()["current"] == 1
        assert ro.vault_id == vault.vault_id


def test_missing_static_docs_are_skipped_not_fatal(vault, data_dir, tmp_path):
    vault.remember("Only memory.", "project")
    (data_dir / "workspace" / "SOUL.md").unlink()
    (data_dir / "workspace" / "USER.md").unlink()
    (data_dir / "agent_instructions" / "Nelson.md").unlink()
    (data_dir / "agents" / "society" / "jarvis" / "MEMORY.md").unlink()
    recorded: list[dict] = []
    report = shared_export.export(
        data_dir=data_dir,
        export_dir=tmp_path / "export",
        memory_ps1=tmp_path / "memory.ps1",
        submit=_fake_submit(recorded),
    )
    assert report["status"] == "ok" and report["documents"] == 1
    assert all(s["reason"] == "missing" for s in report["skipped"])


def test_pending_submission_is_retried_next_run(vault, data_dir, tmp_path):
    vault.remember("Retry me.", "project")
    export_dir = tmp_path / "export"
    calls: list[dict] = []

    def flaky(payload: dict, payload_path: Path) -> dict:
        calls.append(payload)
        return {"status": "pending", "id": "p1", "error": "VAULT_UNAVAILABLE"}

    first = shared_export.export(
        data_dir=data_dir, export_dir=export_dir,
        memory_ps1=tmp_path / "memory.ps1", submit=flaky,
    )
    assert first["status"] == "degraded" and first["pending"] == first["documents"]
    second = shared_export.export(
        data_dir=data_dir, export_dir=export_dir,
        memory_ps1=tmp_path / "memory.ps1",
        submit=_fake_submit(calls),
    )
    assert second["persisted"] == second["documents"]
    assert len(calls) == first["documents"] * 2


def test_export_never_writes_to_vault_db(vault, data_dir, tmp_path):
    vault.remember("Read only.", "project")
    db = data_dir / "memory" / "vault.db"
    before = sqlite3.connect(f"file:{db}?mode=ro", uri=True).execute(
        "SELECT COUNT(*) FROM memory"
    ).fetchone()[0]
    shared_export.export(
        data_dir=data_dir,
        export_dir=tmp_path / "export",
        memory_ps1=tmp_path / "memory.ps1",
        submit=_fake_submit([]),
    )
    after = sqlite3.connect(f"file:{db}?mode=ro", uri=True).execute(
        "SELECT COUNT(*) FROM memory"
    ).fetchone()[0]
    assert before == after
