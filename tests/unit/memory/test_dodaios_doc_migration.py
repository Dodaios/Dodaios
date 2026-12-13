"""Unit tests for Dodaios.md creation, legacy migration, and learned rules."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from dodaios.memory.dodaios_doc import (
    DODAIOS_MD_FILENAME,
    LEARNED_END_MARKER,
    LEARNED_START_MARKER,
    LEGACY_MIGRATED_DIR,
    append_learned_rule,
    ensure_dodaios_doc,
    migrate_legacy_workspace_files,
    read_dodaios_doc,
    update_dodaios_doc,
)
from dodaios.memory.soul import Soul
from dodaios.memory.workspace import (
    BOOTSTRAP_MD,
    PEOPLE_DIR,
    SOUL_MD,
    USER_MD,
    Workspace,
)


def test_fresh_workspace_creates_only_dodaios_md(tmp_path: Path) -> None:
    ws_dir = tmp_path / "workspace"
    ws = Workspace.ensure(ws_dir)

    doc_path = ws_dir / DODAIOS_MD_FILENAME
    assert doc_path.is_file()
    assert ws.dodaios_doc_path == doc_path
    assert not (ws_dir / SOUL_MD).exists()
    assert not (ws_dir / USER_MD).exists()
    assert not (ws_dir / BOOTSTRAP_MD).exists()
    assert not (ws_dir / PEOPLE_DIR).exists()
    assert ws.is_bootstrap_needed() is False

    text = read_dodaios_doc(ws_dir)
    assert "# Dodaios" in text
    assert "## Identity & Role" in text
    assert "## Owner & Workflow" in text
    assert "## Active Codebases & Context" in text
    assert "## Learned Workflow & Rules" in text
    assert LEARNED_START_MARKER in text
    assert LEARNED_END_MARKER in text


def test_idempotent_migration_from_legacy_files_and_sqlite(tmp_path: Path) -> None:
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir(parents=True)
    people_dir = ws_dir / PEOPLE_DIR
    people_dir.mkdir()
    db_path = tmp_path / "vault.db"

    (ws_dir / USER_MD).write_text(
        """---
schema_version: 1
subject_type: user
identity:
  name: Ruben
  preferred_address: Ruben
  primary_language: de
  timezone: Europe/Berlin
  about: Builds Dodaios Workspace
communication:
  directness: 5
  verbosity: tldr
  emoji_ok: false
values:
  top_values:
    - speed
    - quality
---

# About the user

## Context

<!-- curator:context:start -->
- Working on orchestrator rebuild
<!-- curator:context:end -->

## Active projects

<!-- curator:projects:start -->
- Dodaios Desktop
<!-- curator:projects:end -->
""",
        encoding="utf-8",
    )

    (ws_dir / SOUL_MD).write_text(
        """---
schema_version: 1
subject_type: agent
---

# My own persona

## Who I am

- **Name:** Jarvis
- **Custom Note:** Always verify tests before claiming done.

## Calibration (learns over time)

<!-- curator:calibration:start -->
- [2026-08-03] Keep answers concise and direct
<!-- curator:calibration:end -->
""",
        encoding="utf-8",
    )

    (ws_dir / BOOTSTRAP_MD).write_text("# First-run ritual\n", encoding="utf-8")

    (people_dir / "alex.md").write_text(
        """---
schema_version: 1
subject_type: person
name: Alex
relationship: colleague
---

# Alex

## Context

- Relationship to the user: colleague
- Leads backend architecture reviews
""",
        encoding="utf-8",
    )

    # First migration pass
    result = migrate_legacy_workspace_files(ws_dir, db_path=db_path)
    assert result["migrated"] is True
    assert set(result["archived"]) == {"SOUL.md", "USER.md", "BOOTSTRAP.md", "people/alex.md"}
    assert result["people_recorded"] == 1

    # Legacy files removed from workspace root and archived safely
    assert not (ws_dir / SOUL_MD).exists()
    assert not (ws_dir / USER_MD).exists()
    assert not (ws_dir / BOOTSTRAP_MD).exists()
    assert not (ws_dir / PEOPLE_DIR).exists()

    archive = ws_dir / LEGACY_MIGRATED_DIR
    assert (archive / SOUL_MD).is_file()
    assert (archive / USER_MD).is_file()
    assert (archive / BOOTSTRAP_MD).is_file()
    assert (archive / PEOPLE_DIR / "alex.md").is_file()

    # Migrated content is present in Dodaios.md
    doc_text = read_dodaios_doc(ws_dir)
    assert "Ruben" in doc_text
    assert "Europe/Berlin" in doc_text
    assert "Working on orchestrator rebuild" in doc_text
    assert "Dodaios Desktop" in doc_text
    assert "Always verify tests before claiming done." in doc_text
    assert "Keep answers concise and direct" in doc_text
    assert "Alex" in doc_text

    # People record persisted in SQLite kv_store
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT value_json FROM kv_store WHERE namespace = 'people' AND key = 'alex'"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    payload = json.loads(row[0])
    assert payload["name"] == "Alex"
    assert payload["relationship"] == "colleague"
    assert any("backend architecture reviews" in note for note in payload["notes"])

    # Second pass is an idempotent no-op and does not recreate legacy files
    second = migrate_legacy_workspace_files(ws_dir, db_path=db_path)
    assert second == {"migrated": False, "archived": [], "people_recorded": 0}
    Workspace.ensure(ws_dir)
    assert not (ws_dir / SOUL_MD).exists()
    assert not (ws_dir / USER_MD).exists()
    assert not (ws_dir / BOOTSTRAP_MD).exists()
    assert read_dodaios_doc(ws_dir) == doc_text


def test_append_learned_rule_deduplicates(tmp_path: Path) -> None:
    ws_dir = tmp_path / "workspace"
    ensure_dodaios_doc(ws_dir)

    assert append_learned_rule(ws_dir, "Run ruff before landing changes", source="ci-loop") is True
    # Exact duplicate or case/whitespace/source variant is ignored
    assert (
        append_learned_rule(ws_dir, "  run ruff before landing changes  ", source="manual")
        is False
    )
    assert append_learned_rule(ws_dir, "- Run ruff before landing changes") is False
    assert append_learned_rule(ws_dir, "   ") is False

    # Distinct rule is added
    assert append_learned_rule(ws_dir, "Use worktrees for every coding agent") is True

    text = read_dodaios_doc(ws_dir)
    assert text.count("Run ruff before landing changes") == 1
    assert "(source: ci-loop)" in text
    assert "- Use worktrees for every coding agent" in text
    assert text.index(LEARNED_START_MARKER) < text.index("Run ruff before landing changes")
    assert text.index("Use worktrees for every coding agent") < text.index(LEARNED_END_MARKER)


def test_update_doc_and_soul_fallback_to_dodaios_md(tmp_path: Path) -> None:
    ws_dir = tmp_path / "workspace"
    ensure_dodaios_doc(ws_dir)

    custom = "# Dodaios\n\n## Identity & Role\n\n- **Role:** Custom orchestrator\n"
    update_dodaios_doc(ws_dir, custom)
    assert read_dodaios_doc(ws_dir) == custom

    # Soul.load against a missing SOUL.md path cleanly falls back to Dodaios.md
    soul = Soul.load(ws_dir / SOUL_MD)
    assert soul.path == ws_dir / DODAIOS_MD_FILENAME
    assert "Custom orchestrator" in soul.render_for_prompt()
