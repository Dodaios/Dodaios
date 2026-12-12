"""Single workspace document (`Dodaios.md`) and idempotent legacy migration.

Replaces the scattered markdown files (`SOUL.md`, `USER.md`, `BOOTSTRAP.md`,
`people/*.md`) with a single clean Markdown document (`data/workspace/Dodaios.md`)
backed by SQLite (`vault.db`) for structured recall and people notes.

Legacy workspace files are migrated once (idempotently): their non-empty user
content is merged into `Dodaios.md`, people notes are optionally recorded in
SQLite, and the original files are archived under `data/workspace/.legacy_migrated/`
so nothing is ever lost.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .frontmatter import parse_frontmatter

log = logging.getLogger(__name__)

DODAIOS_MD_FILENAME = "Dodaios.md"
LEGACY_MIGRATED_DIR = ".legacy_migrated"

LEARNED_START_MARKER = "<!-- dodaios:learned:start -->"
LEARNED_END_MARKER = "<!-- dodaios:learned:end -->"

_LEGACY_FILES = ("SOUL.md", "USER.md", "BOOTSTRAP.md")
_LEGACY_PEOPLE_DIR = "people"

# Boilerplate lines from legacy templates that should not pollute migrated docs.
_LEGACY_BOILERPLATE_PREFIXES = (
    "_This is the persistent profile.",
    "_This is me.",
    "_The assistant appends here",
    "_The assistant deliberately does NOT store",
    "_Person in the user's environment.",
    "Everything here relates to",
    "on its own based on conversations.",
    "time — it is the source of truth._",
    "the user — if they're dry",
    "personality. I keep the Name line",
    "date myself; everything else is the user's to edit._",
    "- Political or religious beliefs",
    "- Health or mental-health diagnoses",
    "- Relationship conflicts as triggers",
    "- MBTI type or similar",
)

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_DATE_PREFIX_RE = re.compile(r"^\[?\d{4}-\d{2}-\d{2}\]?\s*")
_SOURCE_SUFFIX_RE = re.compile(r"\s*\(source:\s*[^)]+\)\s*$", re.IGNORECASE)

DODAIOS_MD_TEMPLATE = """# Dodaios

## Identity & Role

- **Name:** Dodaios
- **Role:** Coding-Agent Orchestrator in Dodaios Workspace.
- **Style:** Direct, precise, and pragmatic. No filler, no emojis, no made-up facts.

## Owner & Workflow

- **Owner:** _(not yet configured)_
- **Communication:** Direct and concise; match the owner's language automatically.
- **Coding Workflow:** Plan clearly, delegate safely to coding agents, verify before claiming done.

## Active Codebases & Context

- _(Add active repositories, branches, and workspace context here.)_

## Learned Workflow & Rules

<!-- dodaios:learned:start -->
<!-- dodaios:learned:end -->
"""


def _atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text with LF line endings to ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = text.replace("\r\n", "\n")
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(normalized)
        os.replace(tmp_path, path)
    except Exception:  # broad-except: remove partial temp file before re-raising
        try:
            os.unlink(tmp_path)
        except OSError as cleanup_exc:
            log.debug("Could not unlink temp file %s: %s", tmp_path, cleanup_exc)
        raise


def _normalize_rule_key(rule: str) -> str:
    """Canonical comparison key for deduplicating learned rules."""
    cleaned = " ".join(rule.strip().split())
    cleaned = cleaned.lstrip("-* ").strip()
    cleaned = _DATE_PREFIX_RE.sub("", cleaned).strip()
    cleaned = _SOURCE_SUFFIX_RE.sub("", cleaned).strip()
    return cleaned.casefold()


def _extract_nonempty_lines(text: str) -> list[str]:
    """Strip HTML comments and legacy template boilerplate, returning meaningful lines."""
    without_comments = _HTML_COMMENT_RE.sub("", text)
    lines: list[str] = []
    for raw in without_comments.splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            continue
        if any(stripped.startswith(prefix) for prefix in _LEGACY_BOILERPLATE_PREFIXES):
            continue
        lines.append(stripped)
    return lines


def _extract_section_lines(body: str, heading_prefixes: tuple[str, ...]) -> list[str]:
    """Return non-empty, non-boilerplate lines under matching ``## `` headings."""
    out: list[str] = []
    in_section = False
    for raw in body.replace("\r\n", "\n").splitlines():
        stripped = raw.strip()
        if stripped.startswith("## "):
            in_section = any(stripped.startswith(p) for p in heading_prefixes)
            continue
        if not in_section:
            continue
        cleaned = _HTML_COMMENT_RE.sub("", stripped).strip()
        if not cleaned:
            continue
        if any(cleaned.startswith(prefix) for prefix in _LEGACY_BOILERPLATE_PREFIXES):
            continue
        out.append(cleaned)
    return out


def _extract_calibration_entries(body: str) -> list[str]:
    """Extract learned calibration lines from a legacy SOUL.md body."""
    start_marker = "<!-- curator:calibration:start -->"
    end_marker = "<!-- curator:calibration:end -->"
    i = body.find(start_marker)
    j = body.find(end_marker)
    if i == -1 or j == -1 or j <= i:
        return []
    block = body[i + len(start_marker) : j]
    entries: list[str] = []
    for raw in block.splitlines():
        cleaned = _HTML_COMMENT_RE.sub("", raw).strip().lstrip("-* ").strip()
        if cleaned:
            entries.append(cleaned)
    return entries


def _format_user_identity_lines(ident: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if ident.get("name"):
        addr = ident.get("preferred_address") or ident["name"]
        lines.append(f"- **Name:** {ident['name']} (address as: {addr})")
    if ident.get("pronouns"):
        lines.append(f"- **Pronouns:** {ident['pronouns']}")
    langs = ident.get("languages") or []
    if langs:
        primary = ident.get("primary_language") or langs[0]
        lang_str = ", ".join(str(x) for x in langs)
        lines.append(f"- **Languages:** {lang_str} (primary: {primary})")
    elif ident.get("primary_language"):
        lines.append(f"- **Primary Language:** {ident['primary_language']}")
    for key, label in (("timezone", "Timezone"), ("work_hours", "Work Hours"), ("about", "About")):
        if ident.get(key):
            lines.append(f"- **{label}:** {ident[key]}")
    return lines


def _format_user_comm_and_style_lines(meta: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    comm = meta.get("communication") if isinstance(meta.get("communication"), dict) else {}
    comm_parts: list[str] = []
    if comm.get("directness") is not None:
        comm_parts.append(f"directness={comm['directness']}/5")
    if comm.get("formality") is not None:
        comm_parts.append(f"formality={comm['formality']}/5")
    if comm.get("verbosity"):
        comm_parts.append(f"verbosity={comm['verbosity']}")
    if comm.get("humor_types"):
        comm_parts.append(f"humor={'+'.join(str(x) for x in comm['humor_types'])}")
    if comm.get("emoji_ok") is False:
        comm_parts.append("no emojis")
    if comm_parts:
        lines.append(f"- **Communication Preferences:** {', '.join(comm_parts)}")

    ws = meta.get("work_style") if isinstance(meta.get("work_style"), dict) else {}
    ws_parts = [
        part
        for part in (
            f"focus={ws['focus_mode']}" if ws.get("focus_mode") else "",
            f"horizon={ws['planning_horizon']}" if ws.get("planning_horizon") else "",
            str(ws["cognitive_load_buffer"]) if ws.get("cognitive_load_buffer") else "",
        )
        if part
    ]
    if ws_parts:
        lines.append(f"- **Working Style:** {', '.join(ws_parts)}")
    return lines


def _format_user_values_lines(meta: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    vals = meta.get("values") if isinstance(meta.get("values"), dict) else {}
    if vals.get("top_values"):
        lines.append(f"- **Values:** {', '.join(str(x) for x in vals['top_values'])}")
    if vals.get("pet_peeves"):
        lines.append(f"- **Pet Peeves:** {', '.join(str(x) for x in vals['pet_peeves'])}")
    rel = meta.get("relationship") if isinstance(meta.get("relationship"), dict) else {}
    if rel.get("feedback_pref"):
        lines.append(f"- **Feedback Preference:** {rel['feedback_pref']}")
    return lines


def _parse_legacy_user_md(path: Path) -> tuple[list[str], list[str]]:
    """Extract (owner_lines, context_lines) from a legacy USER.md file."""
    text = path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(text)

    ident = meta.get("identity") if isinstance(meta.get("identity"), dict) else {}
    owner_lines = [
        *_format_user_identity_lines(ident),
        *_format_user_comm_and_style_lines(meta),
        *_format_user_values_lines(meta),
    ]

    section_headings = ("## Context", "## Active projects", "## Observations over time")
    context_lines = [
        line if line.startswith(("-", "*")) else f"- {line}"
        for line in _extract_section_lines(body, section_headings)
    ]
    return owner_lines, context_lines


def _parse_legacy_soul_md(path: Path) -> tuple[list[str], list[str]]:
    """Extract (identity_notes, learned_rules) from a legacy SOUL.md file."""
    text = path.read_text(encoding="utf-8")
    _meta, body = parse_frontmatter(text)

    learned_rules = _extract_calibration_entries(body)

    # Extract custom lines outside default boilerplate & calibration block.
    body_no_cal = body
    start_marker = "<!-- curator:calibration:start -->"
    end_marker = "<!-- curator:calibration:end -->"
    i = body_no_cal.find(start_marker)
    j = body_no_cal.find(end_marker)
    if i != -1 and j != -1 and j > i:
        body_no_cal = body_no_cal[:i] + body_no_cal[j + len(end_marker) :]

    # Default SOUL.md template phrases to avoid duplicating verbatim boilerplate.
    default_fragments = (
        "Personal voice assistant and meta-orchestrator inside the Dodaios app.",
        "Helpful but not obsequious. Direct, precise, with dry humor.",
        "On voice: talk like a human, not like a telegram.",
        'No corporate-speak, no emojis, no "happy to help"',
        "When I'm wrong: admit it directly",
        "Humor: mirror the user. Default is dry, not silly.",
        "**Anti-confirmation-fatigue:**",
        'No made-up facts — better to say "I don\'t know".',
        "When I edit USER.md: minimal, precise",
        "I never mix information about the user with information about other people.",
        'I do not store the "Do Not Record" categories',
        "- **Name:**",
    )

    identity_notes: list[str] = []
    for line in _extract_nonempty_lines(body_no_cal):
        if any(frag in line for frag in default_fragments):
            continue
        bullet = line if line.startswith(("-", "*")) else f"- {line}"
        identity_notes.append(bullet)

    return identity_notes, learned_rules


def _parse_legacy_person_md(path: Path) -> dict[str, Any]:
    """Parse a legacy ``people/<slug>.md`` file into a structured record."""
    text = path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(text)
    ident = meta.get("identity") if isinstance(meta.get("identity"), dict) else {}
    name = str(meta.get("name") or ident.get("name") or path.stem).strip()
    relationship = str(meta.get("relationship") or "").strip()

    notes = _extract_nonempty_lines(body)
    # Remove redundant "Relationship to the user: ..." if already captured.
    filtered_notes = [
        n for n in notes
        if not n.lstrip("-* ").lower().startswith("relationship to the user:")
    ]
    return {
        "slug": path.stem,
        "name": name,
        "relationship": relationship,
        "notes": filtered_notes,
        "migrated_from": f"people/{path.name}",
    }


def _record_people_in_sqlite(db_path: Path, people_records: list[dict[str, Any]]) -> int:
    """Persist migrated people notes into SQLite ``kv_store`` (namespace='people')."""
    if not people_records:
        return 0
    db_path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kv_store (
                namespace   TEXT NOT NULL,
                key         TEXT NOT NULL,
                value_json  TEXT NOT NULL,
                updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (namespace, key)
            )
            """
        )
        count = 0
        for rec in people_records:
            payload = {**rec, "migrated_at": now}
            conn.execute(
                """
                INSERT INTO kv_store (namespace, key, value_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(namespace, key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                ("people", rec["slug"], json.dumps(payload, ensure_ascii=False), now),
            )
            count += 1
        conn.commit()
        return count
    finally:
        conn.close()


def _insert_lines_into_section(doc: str, section_heading: str, lines: list[str]) -> str:
    """Append deduplicated lines into a ``## `` section of ``Dodaios.md``."""
    if not lines:
        return doc
    normalized_doc = doc.replace("\r\n", "\n")
    existing_lower = {ln.strip().casefold() for ln in normalized_doc.splitlines()}
    to_add = [ln for ln in lines if ln.strip() and ln.strip().casefold() not in existing_lower]
    if not to_add:
        return normalized_doc

    heading_pattern = re.compile(rf"^{re.escape(section_heading)}\s*$", re.MULTILINE)
    match = heading_pattern.search(normalized_doc)
    if match is None:
        block = "\n".join(to_add)
        return normalized_doc.rstrip("\n") + f"\n\n{section_heading}\n\n{block}\n"

    # Find the next "## " heading after this section.
    next_heading = re.search(r"^## ", normalized_doc[match.end() :], re.MULTILINE)
    if next_heading is None:
        insert_pos = len(normalized_doc)
    else:
        insert_pos = match.end() + next_heading.start()

    before = normalized_doc[:insert_pos].rstrip("\n")
    after = normalized_doc[insert_pos:].lstrip("\n")
    block = "\n".join(to_add)
    if after:
        return f"{before}\n{block}\n\n{after}"
    return f"{before}\n{block}\n"


def _archive_file(src: Path, archive_root: Path, rel_path: str) -> Path:
    """Move ``src`` into ``archive_root / rel_path`` safely."""
    dest = archive_root / rel_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    shutil.move(str(src), str(dest))
    return dest


def _collect_legacy_people(
    people_files: list[Path],
) -> tuple[list[dict[str, Any]], list[str]]:
    people_records: list[dict[str, Any]] = []
    context_lines: list[str] = []
    for person_file in people_files:
        try:
            rec = _parse_legacy_person_md(person_file)
            people_records.append(rec)
            summary_parts = [rec["name"]]
            if rec["relationship"]:
                summary_parts.append(f"({rec['relationship']})")
            if rec["notes"]:
                notes_joined = "; ".join(n.lstrip("-* ").strip() for n in rec["notes"])
                summary_parts.append(f"— {notes_joined}")
            context_lines.append(f"- **Person:** {' '.join(summary_parts)}")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            log.warning("Legacy person file %s migration parse failed: %s", person_file.name, exc)
    return people_records, context_lines


def _archive_legacy_files(
    root: Path,
    legacy_paths: list[Path],
    people_files: list[Path],
    people_dir: Path,
) -> list[str]:
    archive_root = root / LEGACY_MIGRATED_DIR
    archived: list[str] = []
    for src in legacy_paths:
        _archive_file(src, archive_root, src.name)
        archived.append(src.name)
    for person_file in people_files:
        rel = f"{_LEGACY_PEOPLE_DIR}/{person_file.name}"
        _archive_file(person_file, archive_root, rel)
        archived.append(rel)
    if people_dir.is_dir():
        try:
            if not any(people_dir.iterdir()):
                people_dir.rmdir()
        except OSError as exc:
            log.debug("Could not remove legacy people dir %s: %s", people_dir, exc)
    return archived


def migrate_legacy_workspace_files(
    workspace_dir: Path | str,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Migrate legacy workspace Markdown files into ``Dodaios.md`` and archive them.

    Idempotent: if no legacy files (`SOUL.md`, `USER.md`, `BOOTSTRAP.md`,
    `people/*.md`) exist in ``workspace_dir``, returns immediately without
    modifying ``Dodaios.md``.
    """
    root = Path(workspace_dir)
    root.mkdir(parents=True, exist_ok=True)

    legacy_paths = [root / name for name in _LEGACY_FILES if (root / name).is_file()]
    people_dir = root / _LEGACY_PEOPLE_DIR
    people_files = (
        sorted(p for p in people_dir.glob("*.md") if p.is_file())
        if people_dir.is_dir()
        else []
    )

    if not legacy_paths and not people_files:
        return {"migrated": False, "archived": [], "people_recorded": 0}

    doc_path = root / DODAIOS_MD_FILENAME
    doc_text = (
        doc_path.read_text(encoding="utf-8")
        if doc_path.is_file()
        else DODAIOS_MD_TEMPLATE
    )

    owner_lines: list[str] = []
    context_lines: list[str] = []
    identity_notes: list[str] = []
    learned_rules: list[str] = []

    user_file = root / "USER.md"
    if user_file.is_file():
        try:
            u_owner, u_context = _parse_legacy_user_md(user_file)
            owner_lines.extend(u_owner)
            context_lines.extend(u_context)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            log.warning("Legacy USER.md migration parse failed: %s", exc)

    soul_file = root / "SOUL.md"
    if soul_file.is_file():
        try:
            s_ident, s_learned = _parse_legacy_soul_md(soul_file)
            identity_notes.extend(s_ident)
            learned_rules.extend(s_learned)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            log.warning("Legacy SOUL.md migration parse failed: %s", exc)

    people_records, people_context = _collect_legacy_people(people_files)
    context_lines.extend(people_context)

    doc_text = _insert_lines_into_section(doc_text, "## Identity & Role", identity_notes)
    doc_text = _insert_lines_into_section(doc_text, "## Owner & Workflow", owner_lines)
    doc_text = _insert_lines_into_section(doc_text, "## Active Codebases & Context", context_lines)
    for rule in learned_rules:
        doc_text, _added = _append_learned_rule_to_text(doc_text, rule, source="legacy-soul")

    _atomic_write_text(doc_path, doc_text)

    people_recorded = 0
    if db_path is not None and people_records:
        people_recorded = _record_people_in_sqlite(Path(db_path), people_records)

    archived = _archive_legacy_files(root, legacy_paths, people_files, people_dir)

    log.info(
        "Migrated legacy workspace files into %s (archived=%d, people_db=%d)",
        doc_path,
        len(archived),
        people_recorded,
    )
    return {
        "migrated": True,
        "archived": archived,
        "people_recorded": people_recorded,
    }


def ensure_dodaios_doc(
    workspace_dir: Path | str,
    *,
    db_path: Path | str | None = None,
) -> Path:
    """Ensure ``Dodaios.md`` exists in ``workspace_dir`` and migrate legacy files once."""
    root = Path(workspace_dir)
    root.mkdir(parents=True, exist_ok=True)
    doc_path = root / DODAIOS_MD_FILENAME

    migrate_legacy_workspace_files(root, db_path=db_path)

    if not doc_path.is_file():
        _atomic_write_text(doc_path, DODAIOS_MD_TEMPLATE)
        log.info("Dodaios.md created: %s", doc_path)

    return doc_path


def read_dodaios_doc(workspace_dir: Path | str) -> str:
    """Read ``Dodaios.md`` from ``workspace_dir``, creating/migrating if needed."""
    doc_path = ensure_dodaios_doc(workspace_dir)
    return doc_path.read_text(encoding="utf-8")


def update_dodaios_doc(workspace_dir: Path | str, content: str) -> Path:
    """Atomically overwrite ``Dodaios.md`` in ``workspace_dir`` with ``content``."""
    root = Path(workspace_dir)
    root.mkdir(parents=True, exist_ok=True)
    doc_path = root / DODAIOS_MD_FILENAME
    _atomic_write_text(doc_path, content)
    return doc_path


def _append_learned_rule_to_text(
    text: str,
    rule: str,
    *,
    source: str | None = None,
) -> tuple[str, bool]:
    """Return ``(updated_text, added)`` after appending a deduplicated learned rule."""
    cleaned = " ".join((rule or "").strip().split()).lstrip("-* ").strip()
    if not cleaned:
        return text, False

    normalized = text.replace("\r\n", "\n")
    start_idx = normalized.find(LEARNED_START_MARKER)
    end_idx = normalized.find(LEARNED_END_MARKER)
    if start_idx == -1 or end_idx == -1 or end_idx < start_idx:
        normalized = (
            normalized.rstrip("\n")
            + f"\n\n## Learned Workflow & Rules\n\n{LEARNED_START_MARKER}\n{LEARNED_END_MARKER}\n"
        )
        start_idx = normalized.find(LEARNED_START_MARKER)
        end_idx = normalized.find(LEARNED_END_MARKER)

    block_start = start_idx + len(LEARNED_START_MARKER)
    current_block = normalized[block_start:end_idx]
    existing_lines = [ln.rstrip() for ln in current_block.splitlines() if ln.strip()]

    target_key = _normalize_rule_key(cleaned)
    for existing in existing_lines:
        if _normalize_rule_key(existing) == target_key:
            return normalized, False

    formatted = f"- {cleaned}"
    if source and source.strip():
        formatted = f"{formatted} (source: {source.strip()})"

    existing_lines.append(formatted)
    new_block = "\n" + "\n".join(existing_lines) + "\n"
    return normalized[:block_start] + new_block + normalized[end_idx:], True


def append_learned_rule(
    workspace_dir: Path | str,
    rule: str,
    *,
    source: str | None = None,
) -> bool:
    """Append a deduplicated learned rule between the learned markers in ``Dodaios.md``.

    Returns ``True`` when a new rule was added, or ``False`` if ``rule`` is
    empty or an equivalent rule already exists.
    """
    cleaned = " ".join((rule or "").strip().split()).lstrip("-* ").strip()
    if not cleaned:
        return False

    doc_path = ensure_dodaios_doc(workspace_dir)
    text = doc_path.read_text(encoding="utf-8")
    updated, added = _append_learned_rule_to_text(text, cleaned, source=source)
    if not added:
        return False
    _atomic_write_text(doc_path, updated)
    return True
