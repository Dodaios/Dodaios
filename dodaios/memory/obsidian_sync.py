"""Obsidian project-memory sync (ADR-0044 vault <-> an Obsidian folder).

Export writes one Markdown note per current memory with YAML-ish frontmatter
(``memory_id``, ``content_hash``, ``kind``, ``scope``, ``recorded_at``) so a
note round-trips. Import reads ``*.md`` notes back: a note whose
``memory_id``/``content_hash`` matches a current memory is reported
``unchanged`` and skipped; anything else becomes a *proposal* — nothing is
written to the vault without the person's approval (controllable memory).
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from dodaios.memory.vault.models import content_hash

_FRONT = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)
_FIELD = re.compile(r"^([A-Za-z_]+):\s*(.*)$")
log = logging.getLogger(__name__)


class _VaultLike(Protocol):
    def list(self, **kwargs: Any) -> list[Any]: ...
    def get(self, memory_id: str) -> Any: ...


@dataclass(slots=True)
class SyncReport:
    exported: int = 0
    proposed: int = 0
    unchanged: int = 0
    skipped: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "exported": self.exported,
            "proposed": self.proposed,
            "unchanged": self.unchanged,
            "skipped": list(self.skipped),
        }


def _frontmatter(fields: dict[str, str]) -> str:
    lines = ["---"]
    for key in ("memory_id", "content_hash", "kind", "scope", "recorded_at"):
        if fields.get(key):
            lines.append(f"{key}: {fields[key]}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def _note_name(memory: Any) -> str:
    stamp = str(getattr(memory, "recorded_at", "") or "")[:10] or "note"
    kind = re.sub(r"[^a-z0-9-]+", "-", str(getattr(memory, "kind", "memory")).lower())
    return f"{stamp}-{kind}-{str(memory.id)[:8]}.md"


def export_to_obsidian(
    vault: _VaultLike, folder: str | Path, *, scope: str | None = None
) -> SyncReport:
    """Write every current memory as a Markdown note; returns the report."""
    target = Path(folder)
    target.mkdir(parents=True, exist_ok=True)
    report = SyncReport()
    kwargs: dict[str, Any] = {"include_closed": False}
    if scope:
        kwargs["scope"] = scope
    for memory in vault.list(**kwargs):
        fields = {
            "memory_id": memory.id,
            "content_hash": memory.content_hash,
            "kind": memory.kind,
            "scope": memory.scope,
            "recorded_at": memory.recorded_at,
        }
        body = _frontmatter(fields) + memory.text.strip() + "\n"
        (target / _note_name(memory)).write_text(body, encoding="utf-8")
        report.exported += 1
    return report


def _parse_note(path: Path) -> tuple[dict[str, str], str] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        log.debug("obsidian_sync skipped unreadable note %s: %s", path, exc)
        return None
    match = _FRONT.match(text)
    if not match:
        return {}, text.strip()
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        field = _FIELD.match(line.strip())
        if field:
            fields[field.group(1)] = field.group(2).strip().strip('"')
    return fields, match.group(2).strip()


def import_from_obsidian(
    folder: str | Path,
    vault: _VaultLike,
    propose: Any,
) -> SyncReport:
    """Read notes back; ``propose(text, kind, source)`` stages new memories.

    ``propose`` is injected so this module never decides where proposals
    live — the caller wires :mod:`dodaios.memory.proposals` or a review UI.
    Notes that already match a vault memory are counted ``unchanged``;
    unparsable files are named in ``skipped``.
    """
    source = Path(folder)
    report = SyncReport()
    if not source.is_dir():
        report.skipped.append(str(source))
        return report
    known_hashes = {
        str(getattr(m, "content_hash", ""))
        for m in vault.list(include_closed=False)
    }
    for path in sorted(source.glob("*.md")):
        parsed = _parse_note(path)
        if parsed is None:
            report.skipped.append(path.name)
            continue
        fields, body = parsed
        if not body:
            report.skipped.append(path.name)
            continue
        kind = fields.get("kind") or "project"
        digest = fields.get("content_hash") or ""
        # A note is unchanged only when its body still hashes to a memory the
        # vault currently holds — an edited note body must come back as a
        # proposal, not be silently skipped on its stale frontmatter hash.
        body_digest = content_hash(kind, body)
        memory_id = fields.get("memory_id") or ""
        current = vault.get(memory_id) if memory_id else None
        current_hash = str(getattr(current, "content_hash", "") or "")
        if (digest and digest == body_digest and digest in known_hashes) or (
            current_hash and current_hash == body_digest
        ):
            report.unchanged += 1
            continue
        try:
            propose(
                body[:2000],
                kind=kind,
                source={
                    "importer": "obsidian",
                    "note": path.name,
                    "memory_id": memory_id,
                    "sha256": hashlib.sha256(body.encode()).hexdigest()[:16],
                },
            )
        except ValueError as exc:
            log.debug("obsidian_sync skipped unstageable note %s: %s", path.name, exc)
            report.skipped.append(path.name)
            continue
        report.proposed += 1
    return report
