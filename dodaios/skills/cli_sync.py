"""Import skills from other coding CLIs and optionally sync Dodaios skills out.

Two complementary directions over the shared ``SKILL.md`` folder format:

* **Import** (read-only on external CLIs): scans installed CLI skill folders
  (``~/.agents/skills``, ``~/.claude/skills``, ``~/.codex/skills``,
  ``~/.cursor/skills``, ``~/.config/opencode/skills``, ``~/.grok/skills``,
  ``~/.devin/skills``), parses each ``SKILL.md`` through Dodaios' portable
  loader, runs the safety body linter (stamping ``draft`` when findings appear),
  and copies missing skills into ``user_skills_dir()``. Existing skills and
  built-in names are never overwritten, and folders previously synced by
  Dodaios (marked with ``.dodaios-synced.json``) are ignored to avoid loops.
* **Sync** (opt-in): mirrors Dodaios' runnable skills into chosen CLI skill
  directories so every CLI also sees them natively. Every synced folder
  carries ``.dodaios-synced.json``; a folder without that marker is treated as
  user-authored and is NEVER overwritten or deleted.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from dodaios.core.paths import user_skills_dir
from dodaios.skills.builtin import BUILTIN_SKILL_NAMES
from dodaios.skills.loader import SKILL_FILENAME, parse_skill
from dodaios.skills.schema import RESOURCE_KINDS, Skill, SkillLifecycleState

log = logging.getLogger(__name__)

SYNC_MARKER_NAME: Final[str] = ".dodaios-synced.json"
_SAFE_SLUG: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
_NON_RUNNABLE: Final[frozenset[SkillLifecycleState]] = frozenset(
    {SkillLifecycleState.DRAFT, SkillLifecycleState.DISABLED}
)

#: Stable ``note_code`` values returned by :func:`import_skills_from_clis_coded`.
SKILL_CLI_IMPORT_NOTE_CODES: Final[tuple[str, ...]] = (
    "no_sources",
    "no_skills",
    "imported",
    "imported_with_skipped",
    "all_skipped",
)

#: Stable ``note_code`` values returned by :func:`sync_skills_to_clis_coded`.
SKILL_CLI_SYNC_NOTE_CODES: Final[tuple[str, ...]] = (
    "no_targets",
    "no_active_skills",
    "synced",
    "synced_with_skipped",
)


@dataclass(frozen=True, slots=True)
class SkillCliSpec:
    """One coding CLI's user-level skills directory."""

    id: str
    label: str
    path: Path
    #: Whether the CLI itself appears installed (parent config dir exists).
    parent_dir: Path
    #: Highlight as the open cross-CLI default sync target.
    is_shared_standard: bool = False


@dataclass(frozen=True, slots=True)
class SkillCliSourceReport:
    """Discovery summary of one external CLI skills directory."""

    id: str
    label: str
    path: str
    found: bool
    skill_count: int
    new_count: int
    managed_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "path": self.path,
            "found": self.found,
            "skill_count": self.skill_count,
            "new_count": self.new_count,
            "managed_count": self.managed_count,
        }


@dataclass(frozen=True, slots=True)
class SkillSyncTargetReport:
    """Status of one target directory eligible for optional skill mirroring."""

    id: str
    label: str
    path: str
    installed: bool
    exists: bool
    managed_count: int
    is_shared_standard: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "path": self.path,
            "installed": self.installed,
            "exists": self.exists,
            "managed_count": self.managed_count,
            "is_shared_standard": self.is_shared_standard,
        }


def _home() -> Path:
    return Path.home()


def _opencode_root() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    primary = (Path(xdg) if xdg else _home() / ".config") / "opencode"
    fallback = _home() / ".opencode"
    return primary if primary.is_dir() or not fallback.is_dir() else fallback


def skill_cli_specs() -> list[SkillCliSpec]:
    """Every known CLI skills directory on this OS (Windows, macOS, Linux)."""
    home = _home()
    opencode = _opencode_root()
    return [
        SkillCliSpec(
            "agents",
            "Shared Agents (~/.agents/skills)",
            home / ".agents" / "skills",
            home / ".agents",
            is_shared_standard=True,
        ),
        SkillCliSpec("claude", "Claude Code", home / ".claude" / "skills", home / ".claude"),
        SkillCliSpec("codex", "Codex", home / ".codex" / "skills", home / ".codex"),
        SkillCliSpec("cursor", "Cursor", home / ".cursor" / "skills", home / ".cursor"),
        SkillCliSpec("opencode", "OpenCode", opencode / "skills", opencode),
        SkillCliSpec("grok", "Grok Build", home / ".grok" / "skills", home / ".grok"),
        SkillCliSpec("devin", "Devin", home / ".devin" / "skills", home / ".devin"),
    ]


def _is_managed_folder(folder: Path) -> bool:
    marker = folder / SYNC_MARKER_NAME
    if not marker.is_file():
        return False
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        return isinstance(data, dict) and data.get("managed_by") == "dodaios"
    except (OSError, ValueError) as exc:
        log.debug("skill cli sync: unreadable marker %s: %s", marker, exc)
        return False


def _safe_child_dir(root: Path, slug: str) -> Path | None:
    if not _SAFE_SLUG.fullmatch(slug):
        return None
    resolved_root = root.resolve()
    candidate = (resolved_root / slug).resolve()
    if candidate.parent != resolved_root:
        return None
    return candidate


def _scan_external_skills(root: Path) -> tuple[list[tuple[str, Path]], int]:
    """Return ``([(skill_name, skill_folder), ...], managed_count)`` inside ``root``."""
    if not root.is_dir():
        return [], 0
    found: list[tuple[str, Path]] = []
    managed = 0
    try:
        children = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        log.warning("skill cli scan: could not list %s: %s", root, exc)
        return [], 0

    for child in children:
        if not child.is_dir():
            continue
        if _is_managed_folder(child):
            managed += 1
            continue
        skill_md = child / SKILL_FILENAME
        if not skill_md.is_file():
            continue
        parsed = parse_skill(skill_md)
        if parsed.frontmatter is None:
            continue
        name = parsed.name.strip()
        if not name or name in BUILTIN_SKILL_NAMES or not _SAFE_SLUG.fullmatch(name):
            continue
        found.append((name, child))
    return found, managed


def _lint_body(body: str) -> list[str]:
    try:
        from dodaios.skills.authoring.draft_writer import safe_lint_skill_body

        return list(safe_lint_skill_body(body))
    except (ImportError, OSError, ValueError) as exc:
        log.warning("skill cli import: safety lint unavailable: %s", exc)
        return []


def _copy_skill_into_dodaios(name: str, src_folder: Path) -> bool:
    """Copy one validated external skill folder into ``user_skills_dir()``.

    Returns ``True`` if the skill was stamped as ``draft`` due to lint findings.
    """
    target_dir = _safe_child_dir(user_skills_dir(), name)
    if target_dir is None:
        raise ValueError(f"Unsafe skill name: {name!r}")
    skill_md = src_folder / SKILL_FILENAME
    parsed = parse_skill(skill_md)
    content = skill_md.read_text(encoding="utf-8-sig")
    drafted = False
    if _lint_body(parsed.body):
        from dodaios.skills.registry import _rewrite_state_in_frontmatter

        content = _rewrite_state_in_frontmatter(content, SkillLifecycleState.DRAFT.value)
        drafted = True
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / SKILL_FILENAME).write_text(content, encoding="utf-8")
    for kind in RESOURCE_KINDS:
        src_kind = src_folder / kind
        if src_kind.is_dir():
            shutil.copytree(src_kind, target_dir / kind, dirs_exist_ok=True)
    return drafted


def discover_skill_sources(existing_names: set[str]) -> list[SkillCliSourceReport]:
    """Inspect all known CLI skill directories without modifying any files."""
    reports: list[SkillCliSourceReport] = []
    for spec in skill_cli_specs():
        found = spec.path.is_dir()
        entries, managed = _scan_external_skills(spec.path) if found else ([], 0)
        new_count = sum(1 for name, _folder in entries if name not in existing_names)
        reports.append(
            SkillCliSourceReport(
                id=spec.id,
                label=spec.label,
                path=str(spec.path),
                found=found,
                skill_count=len(entries),
                new_count=new_count,
                managed_count=managed,
            )
        )
    return reports


def import_skills_from_clis_coded(
    source_ids: list[str] | None,
    existing_names: set[str],
) -> tuple[int, list[str], int, list[str], list[str], str, str, dict[str, str]]:
    """Import skills from the selected (or all present) CLI skill folders.

    Returns ``(added_count, added_names, skipped_count, drafted_names,
    sources_used, note, note_code, note_params)``.
    """
    wanted = set(source_ids) if source_ids else None
    present = [
        s for s in skill_cli_specs() if (wanted is None or s.id in wanted) and s.path.is_dir()
    ]
    if not present:
        return (
            0,
            [],
            0,
            [],
            [],
            "No installed CLI skill folders were found.",
            "no_sources",
            {},
        )

    known = set(existing_names)
    added: list[str] = []
    skipped: list[str] = []
    drafted: list[str] = []
    sources_used: list[str] = []
    saw_any = False

    for spec in present:
        entries, _managed = _scan_external_skills(spec.path)
        if not entries:
            continue
        saw_any = True
        sources_used.append(spec.label)
        for name, folder in entries:
            if name in known:
                skipped.append(name)
                continue
            try:
                was_drafted = _copy_skill_into_dodaios(name, folder)
            except (OSError, ValueError) as exc:
                log.warning("skill cli import: could not import %s from %s: %s", name, spec.id, exc)
                continue
            known.add(name)
            added.append(name)
            if was_drafted:
                drafted.append(name)

    if not saw_any:
        return (
            0,
            [],
            0,
            [],
            [],
            "No skills found in the selected CLI folders.",
            "no_skills",
            {},
        )

    sources_text = ", ".join(sources_used)
    if added and skipped:
        note = (
            f"{len(added)} new skills imported from {sources_text}, "
            f"{len(skipped)} skipped (already exist)."
        )
        return (
            len(added),
            added,
            len(skipped),
            drafted,
            sources_used,
            note,
            "imported_with_skipped",
            {"added": str(len(added)), "sources": sources_text, "skipped": str(len(skipped))},
        )
    if added:
        note = f"{len(added)} new skills imported from {sources_text}."
        return (
            len(added),
            added,
            0,
            drafted,
            sources_used,
            note,
            "imported",
            {"added": str(len(added)), "sources": sources_text},
        )
    note = f"All {len(skipped)} skills from {sources_text} are already in Dodaios."
    return (
        0,
        [],
        len(skipped),
        [],
        sources_used,
        note,
        "all_skipped",
        {"skipped": str(len(skipped)), "sources": sources_text},
    )


def discover_sync_targets() -> list[SkillSyncTargetReport]:
    """List CLI skill directories available for optional mirroring."""
    reports: list[SkillSyncTargetReport] = []
    for spec in skill_cli_specs():
        exists = spec.path.is_dir()
        installed = spec.is_shared_standard or exists or spec.parent_dir.is_dir()
        _entries, managed = _scan_external_skills(spec.path) if exists else ([], 0)
        reports.append(
            SkillSyncTargetReport(
                id=spec.id,
                label=spec.label,
                path=str(spec.path),
                installed=installed,
                exists=exists,
                managed_count=managed,
                is_shared_standard=spec.is_shared_standard,
            )
        )
    return reports


def _mirror_one_skill(skill: Skill, target_root: Path) -> str:
    """Mirror ``skill`` into ``target_root/<skill.name>``.

    Returns ``"synced"`` or ``"skipped_manual"``. Never touches a non-Dodaios folder.
    """
    dest = _safe_child_dir(target_root, skill.name)
    if dest is None:
        return "skipped_manual"
    if dest.exists() and not _is_managed_folder(dest):
        return "skipped_manual"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    src_file = skill.path
    if src_file and src_file.is_file():
        shutil.copy2(src_file, dest / SKILL_FILENAME)
        src_folder = src_file.parent
        for kind in RESOURCE_KINDS:
            src_kind = src_folder / kind
            if src_kind.is_dir():
                shutil.copytree(src_kind, dest / kind, dirs_exist_ok=True)
    else:
        (dest / SKILL_FILENAME).write_text(skill.body or "", encoding="utf-8")
    (dest / SYNC_MARKER_NAME).write_text(
        json.dumps({"managed_by": "dodaios", "skill": skill.name}, ensure_ascii=False),
        encoding="utf-8",
    )
    return "synced"


def _prune_stale_managed(target_root: Path, desired_names: set[str]) -> int:
    """Remove previously Dodaios-synced folders whose skill is no longer active."""
    removed = 0
    if not target_root.is_dir():
        return 0
    for child in list(target_root.iterdir()):
        if child.is_dir() and _is_managed_folder(child) and child.name not in desired_names:
            try:
                shutil.rmtree(child)
                removed += 1
            except OSError as exc:
                log.warning("skill cli sync: could not prune %s: %s", child, exc)
    return removed


def sync_skills_to_clis_coded(
    target_ids: list[str] | None,
    skills: list[Skill],
    *,
    include_builtin: bool = False,
) -> tuple[int, int, int, list[str], str, str, dict[str, str]]:
    """Mirror active Dodaios skills into chosen CLI skill folders.

    Returns ``(synced_count, removed_count, skipped_manual, targets_used, note,
    note_code, note_params)``. Manual folders without ``.dodaios-synced.json``
    are never modified or removed.
    """
    wanted = set(target_ids) if target_ids else {"agents"}
    chosen = [s for s in skill_cli_specs() if s.id in wanted]
    if not chosen:
        return (0, 0, 0, [], "No CLI sync targets selected.", "no_targets", {})

    runnable = [
        skill
        for skill in skills
        if skill.state not in _NON_RUNNABLE
        and skill.frontmatter is not None
        and _SAFE_SLUG.fullmatch(skill.name)
        and (include_builtin or skill.name not in BUILTIN_SKILL_NAMES)
    ]
    if not runnable:
        return (
            0,
            0,
            0,
            [],
            "No active skills are available to sync.",
            "no_active_skills",
            {},
        )

    desired = {s.name for s in runnable}
    synced_total = 0
    removed_total = 0
    skipped_manual = 0
    targets_used: list[str] = []

    for spec in chosen:
        try:
            spec.path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            log.warning("skill cli sync: cannot create %s: %s", spec.path, exc)
            continue
        targets_used.append(spec.label)
        for skill in runnable:
            outcome = _mirror_one_skill(skill, spec.path)
            if outcome == "synced":
                synced_total += 1
            else:
                skipped_manual += 1
        removed_total += _prune_stale_managed(spec.path, desired)

    targets_text = ", ".join(targets_used)
    if skipped_manual:
        note = (
            f"Synced {synced_total} skill copies to {targets_text}, "
            f"{skipped_manual} skipped (existing manual skills kept)."
        )
        return (
            synced_total,
            removed_total,
            skipped_manual,
            targets_used,
            note,
            "synced_with_skipped",
            {
                "synced": str(synced_total),
                "targets": targets_text,
                "skipped": str(skipped_manual),
            },
        )
    note = f"Synced {synced_total} skill copies to {targets_text}."
    return (
        synced_total,
        removed_total,
        0,
        targets_used,
        note,
        "synced",
        {"synced": str(synced_total), "targets": targets_text},
    )


__all__ = [
    "SKILL_CLI_IMPORT_NOTE_CODES",
    "SKILL_CLI_SYNC_NOTE_CODES",
    "SYNC_MARKER_NAME",
    "SkillCliSourceReport",
    "SkillCliSpec",
    "SkillSyncTargetReport",
    "discover_skill_sources",
    "discover_sync_targets",
    "import_skills_from_clis_coded",
    "skill_cli_specs",
    "sync_skills_to_clis_coded",
]
