"""Tests for multi-CLI skill import, optional native sync, and REST routes."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.skills import cli_sync
from dodaios.skills.loader import parse_skill
from dodaios.skills.schema import Skill, SkillLifecycleState
from dodaios.ui.web.skills_cli_routes import router as skills_cli_router


def _write_skill(root: Path, slug: str, *, extra_fm: str = "", body: str = "Run checks.") -> Path:
    folder = root / slug
    folder.mkdir(parents=True, exist_ok=True)
    text = (
        f"---\nname: {slug}\ndescription: Skill {slug}\n{extra_fm}---\n\n{body}\n"
    )
    (folder / "SKILL.md").write_text(text, encoding="utf-8")
    return folder


def _isolate(monkeypatch, tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "home"
    home.mkdir()
    user_dir = tmp_path / "dodaios-skills"
    user_dir.mkdir()
    monkeypatch.setattr(cli_sync, "_home", lambda: home)
    monkeypatch.setattr(cli_sync, "user_skills_dir", lambda: user_dir)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    return home, user_dir


def test_discover_and_import_external_cli_skills(monkeypatch, tmp_path: Path) -> None:
    home, user_dir = _isolate(monkeypatch, tmp_path)

    # Claude Code skill with foreign frontmatter keys + bundled reference file.
    claude_skill = _write_skill(
        home / ".claude" / "skills",
        "code-review",
        extra_fm="allowed-tools: Read, Grep\n",
        body="Review the diff carefully.",
    )
    (claude_skill / "references").mkdir()
    (claude_skill / "references" / "checklist.md").write_text("- Check tests\n", encoding="utf-8")

    # Already-synced Dodaios folder in ~/.agents/skills must be ignored (no self-loop).
    managed = _write_skill(home / ".agents" / "skills", "mirrored-one")
    (managed / cli_sync.SYNC_MARKER_NAME).write_text(
        json.dumps({"managed_by": "dodaios", "skill": "mirrored-one"}), encoding="utf-8"
    )

    # Built-in name collision must be ignored.
    _write_skill(home / ".codex" / "skills", "memory-save")
    # Valid Codex skill that already exists in Dodaios.
    _write_skill(home / ".codex" / "skills", "existing-skill")
    # OpenCode skill with a new name.
    _write_skill(home / ".config" / "opencode" / "skills", "sql-tune")

    reports = {r.id: r for r in cli_sync.discover_skill_sources({"existing-skill"})}
    assert (reports["claude"].skill_count, reports["claude"].new_count) == (1, 1)
    assert (reports["agents"].skill_count, reports["agents"].managed_count) == (0, 1)
    assert (reports["codex"].skill_count, reports["codex"].new_count) == (1, 0)
    assert (reports["opencode"].skill_count, reports["opencode"].new_count) == (1, 1)

    count, added, skipped, _drafted, used, _note, code, params = (
        cli_sync.import_skills_from_clis_coded(None, {"existing-skill"})
    )
    assert count == 2
    assert set(added) == {"code-review", "sql-tune"}
    assert skipped == 1
    assert code == "imported_with_skipped"
    assert params["added"] == "2" and params["skipped"] == "1"
    assert {"Claude Code", "Codex", "OpenCode"} <= set(used)
    assert (user_dir / "code-review" / "SKILL.md").is_file()
    assert (user_dir / "code-review" / "references" / "checklist.md").is_file()
    assert not (user_dir / "mirrored-one").exists()
    assert not (user_dir / "memory-save").exists()

    # Re-importing reports all_skipped.
    res2 = cli_sync.import_skills_from_clis_coded(
        None, {"existing-skill", "code-review", "sql-tune"}
    )
    assert (res2[0], res2[2], res2[6]) == (0, 3, "all_skipped")


def test_sync_mirrors_active_skills_protects_manual_and_prunes_stale(
    monkeypatch, tmp_path: Path
) -> None:
    home, user_dir = _isolate(monkeypatch, tmp_path)

    active_folder = _write_skill(user_dir, "release-check", body="Verify CI.")
    (active_folder / "references").mkdir()
    (active_folder / "references" / "notes.md").write_text("hi", encoding="utf-8")
    manual_collision_src = _write_skill(user_dir, "manual-skill", body="From Dodaios.")
    draft_src = _write_skill(user_dir, "draft-skill", body="WIP.")
    builtin_src = _write_skill(user_dir, "memory-save", body="Built-in.")

    def _loaded(folder: Path, state: SkillLifecycleState) -> Skill:
        parsed = parse_skill(folder / "SKILL.md")
        return Skill(
            path=folder / "SKILL.md",
            frontmatter=parsed.frontmatter,
            body=parsed.body,
            state=state,
        )

    skills = [
        _loaded(active_folder, SkillLifecycleState.ACTIVE),
        _loaded(manual_collision_src, SkillLifecycleState.ACTIVE),
        _loaded(draft_src, SkillLifecycleState.DRAFT),
        _loaded(builtin_src, SkillLifecycleState.ACTIVE),
    ]

    # Pre-existing manual folder (no marker) in ~/.agents/skills must NEVER be touched.
    manual_dest = _write_skill(home / ".agents" / "skills", "manual-skill", body="Hand-written!")
    # Pre-existing stale Dodaios-managed folder must be pruned.
    stale_dest = _write_skill(home / ".agents" / "skills", "old-removed", body="Old.")
    (stale_dest / cli_sync.SYNC_MARKER_NAME).write_text(
        json.dumps({"managed_by": "dodaios", "skill": "old-removed"}), encoding="utf-8"
    )

    synced, removed, skipped_manual, used, _note, code, _params = (
        cli_sync.sync_skills_to_clis_coded(["agents"], skills, include_builtin=False)
    )
    assert synced == 1
    assert removed == 1
    assert skipped_manual == 1
    assert code == "synced_with_skipped"
    assert used == ["Shared Agents (~/.agents/skills)"]

    # Synced folder has SKILL.md, resources and marker.
    synced_dir = home / ".agents" / "skills" / "release-check"
    assert (synced_dir / "SKILL.md").is_file()
    assert (synced_dir / "references" / "notes.md").is_file()
    assert (synced_dir / cli_sync.SYNC_MARKER_NAME).is_file()
    # Manual skill preserved verbatim.
    assert "Hand-written!" in (manual_dest / "SKILL.md").read_text(encoding="utf-8")
    assert not (manual_dest / cli_sync.SYNC_MARKER_NAME).exists()
    # Stale managed folder pruned; draft and built-in not mirrored.
    assert not stale_dest.exists()
    assert not (home / ".agents" / "skills" / "draft-skill").exists()
    assert not (home / ".agents" / "skills" / "memory-save").exists()

    # With include_builtin=True, built-in skill is mirrored too.
    synced2, _rem2, _skip2, _used2, _note2, _code2, _params2 = (
        cli_sync.sync_skills_to_clis_coded(["agents"], skills, include_builtin=True)
    )
    assert synced2 == 2
    assert (home / ".agents" / "skills" / "memory-save" / cli_sync.SYNC_MARKER_NAME).is_file()


def test_skills_cli_routes_import_reloads_and_syncs(monkeypatch, tmp_path: Path) -> None:
    home, user_dir = _isolate(monkeypatch, tmp_path)
    _write_skill(home / ".cursor" / "skills", "api-audit", body="Audit routes.")

    loaded: list[Skill] = []
    reloads = 0

    class _Registry:
        def list_all(self) -> list[Skill]:
            return list(loaded)

        async def reload(self) -> None:
            nonlocal reloads
            reloads += 1
            loaded.clear()
            for child in user_dir.iterdir():
                if (child / "SKILL.md").is_file():
                    p = parse_skill(child / "SKILL.md")
                    loaded.append(
                        Skill(
                            path=child / "SKILL.md",
                            frontmatter=p.frontmatter,
                            body=p.body,
                            state=SkillLifecycleState.ACTIVE,
                        )
                    )

    app = FastAPI()
    app.state.skill_registry = _Registry()
    app.include_router(skills_cli_router)
    client = TestClient(app)

    src_res = client.get("/api/skills/cli-sources")
    assert src_res.status_code == 200
    by_id = {row["id"]: row for row in src_res.json()["sources"]}
    assert by_id["cursor"]["found"] is True and by_id["cursor"]["new_count"] == 1

    imp_res = client.post("/api/skills/import-from-clis", json={"sources": ["cursor"]})
    assert imp_res.status_code == 200
    assert imp_res.json()["count"] == 1
    assert imp_res.json()["added"] == ["api-audit"]
    assert imp_res.json()["note_code"] == "imported"
    assert reloads == 1

    tgt_res = client.get("/api/skills/sync-targets")
    assert tgt_res.status_code == 200
    targets = {row["id"]: row for row in tgt_res.json()["targets"]}
    assert targets["agents"]["is_shared_standard"] is True

    sync_res = client.post(
        "/api/skills/sync-to-clis", json={"targets": ["agents"], "include_builtin": False}
    )
    assert sync_res.status_code == 200
    assert sync_res.json()["synced"] == 1
    assert sync_res.json()["note_code"] == "synced"
    assert (home / ".agents" / "skills" / "api-audit" / cli_sync.SYNC_MARKER_NAME).is_file()
    assert SimpleNamespace(ok=True).ok
