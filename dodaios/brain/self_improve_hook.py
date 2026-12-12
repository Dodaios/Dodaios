"""Self-improvement loop for Dodaios's Coding-Agent Orchestrator brain.

Extracts high-signal workflow preferences, user corrections (English and German),
and recurring orchestration lessons from completed turns, persists them to a
deduplicated SQLite table (``dodaios_learnings``), and promotes high-confidence
rules into ``Dodaios.md`` under ``<!-- dodaios:learned:start -->``.
"""

from __future__ import annotations

import importlib
import logging
import os
import re
import sqlite3
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

log = logging.getLogger(__name__)

LEARNED_SECTION_START: Final[str] = "<!-- dodaios:learned:start -->"
LEARNED_SECTION_END: Final[str] = "<!-- dodaios:learned:end -->"
DEFAULT_PROMOTE_CONFIDENCE: Final[float] = 0.75
_MAX_LESSON_CHARS: Final[int] = 280
_MAX_EVIDENCE_CHARS: Final[int] = 500

# Trivial chit-chat / acknowledgements that never carry a durable rule.
_CHITCHAT_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:"
    r"hi|hey|hello|yo|sup|moin|hallo|servus|guten\s+(?:morgen|tag|abend)|"
    r"thanks?|thank\s+you|thx|danke(?:\s+dir|\s+schön|\s+sehr)?|"  # i18n-allow
    r"ok(?:ay)?|k|yep|yes|yeah|nope|no|ja|nein|klar|alles\s+klar|"
    r"cool|nice|great|awesome|super|top|perfekt|passt|gut|verstanden|got\s+it|"
    r"bye|tschüss|ciao|bis\s+dann|see\s+you"  # i18n-allow
    r")[\s!?.…]*$",
    re.IGNORECASE,
)

# Guard against persisting credentials or tokens into learnings / Dodaios.md.
_SECRET_LIKE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{20,}|"
    r"(?:api[_ -]?key|secret|password|passwort|token)\s*[:=]\s*\S{8,})",
    re.IGNORECASE,
)

# High-signal correction & preference patterns (English + German).
# Each tuple: (compiled_regex, category, base_confidence, rule_prefix)
_DIRECTIVE_PATTERNS: Final[tuple[tuple[re.Pattern[str], str, float, str], ...]] = (
    # Explicit memory / standing-rule requests (highest confidence)
    (
        re.compile(
            r"(?:^|[.!?;\n]\s*)(?:remember(?:\s+to|\s+that)?|from\s+now\s+on|going\s+forward)\s*[:,]?\s*([^.!?\n]{8,240})",
            re.IGNORECASE,
        ),
        "workflow_preference",
        0.85,
        "",
    ),
    (
        re.compile(
            r"(?:^|[.!?;\n]\s*)(?:merk(?:e)?\s+dir|ab\s+jetzt|in\s+zukunft|künftig)\s*[:,]?\s*([^.!?\n]{8,240})",  # i18n-allow
            re.IGNORECASE,
        ),
        "workflow_preference",
        0.85,
        "",
    ),
    # Prohibitions / negative corrections ("don't do X", "never X", "stop doing X")
    (
        re.compile(
            r"(?:^|[.!?;\n]\s*)(?:please\s+)?(?:don'?t|do\s+not|never|stop)\s+([^.!?\n]{6,220})",
            re.IGNORECASE,
        ),
        "user_correction",
        0.82,
        "Avoid: ",
    ),
    (
        re.compile(
            r"(?:^|[.!?;\n]\s*)(?:bitte\s+)?(?:mach(?:e)?\s+(?:nie|niemals|nicht)|hör\s+auf(?:\s+damit)?|verwende\s+(?:nie|niemals|nicht)|nutze\s+(?:nie|niemals|nicht)|benutze\s+(?:nie|niemals|nicht))\s+([^.!?\n]{6,220})",  # i18n-allow
            re.IGNORECASE,
        ),
        "user_correction",
        0.82,
        "Avoid: ",
    ),
    # Positive standing preferences ("always use Y", "prefer Z", "immer ...", "lieber ...")
    (
        re.compile(
            r"(?:^|[.!?;\n]\s*)(?:please\s+)?(?:always\s+(?:use|run|check|keep|prefer|do|write|reply|send|open|start|include|ask)|i\s+prefer\s+(?:to\s+)?|prefer\s+)([^.!?\n]{6,220})",
            re.IGNORECASE,
        ),
        "workflow_preference",
        0.80,
        "Always ",
    ),
    (
        re.compile(
            r"(?:^|[.!?;\n]\s*)(?:bitte\s+)?(?:benutze|nutze|verwende|mach(?:e)?|führe|schreib(?:e)?|antworte)\s+(?:immer|lieber|bevorzugt)\s+([^.!?\n]{6,220})",  # i18n-allow
            re.IGNORECASE,
        ),
        "workflow_preference",
        0.80,
        "Prefer: ",
    ),
    (
        re.compile(
            r"(?:^|[.!?;\n]\s*)(?:bitte\s+)?immer\s+([^.!?\n]{6,220})",
            re.IGNORECASE,
        ),
        "workflow_preference",
        0.78,
        "Always: ",
    ),
)

_SCHEMA_SQL: Final[str] = """
CREATE TABLE IF NOT EXISTS dodaios_learnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    normalized_key TEXT NOT NULL UNIQUE,
    lesson TEXT NOT NULL,
    category TEXT NOT NULL,
    evidence TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.75,
    hit_count INTEGER NOT NULL DEFAULT 1,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dodaios_learnings_active_rank
    ON dodaios_learnings (active, confidence DESC, hit_count DESC, updated_at DESC);
"""


@dataclass(frozen=True, slots=True)
class ExtractedLearning:
    """A structured learning candidate extracted from a completed turn."""

    lesson: str
    category: str
    evidence: str
    confidence: float
    normalized_key: str
    source: str = "turn_analysis"


@dataclass(frozen=True, slots=True)
class StoredLearning:
    """A persisted learning record stored in SQLite."""

    id: int
    normalized_key: str
    lesson: str
    category: str
    evidence: str
    confidence: float
    hit_count: int
    active: bool
    created_at: str
    updated_at: str
    promoted_to_doc: bool = False


def normalize_learning_key(text: str) -> str:
    """Return a stable, lowercase deduplication key for a lesson string."""
    lowered = text.strip().lower()
    lowered = re.sub(r"^(?:avoid|always|prefer)\s*:\s*", "", lowered)
    lowered = re.sub(r"[^\w\s]", " ", lowered, flags=re.UNICODE)
    lowered = re.sub(r"\s+", " ", lowered).strip()
    return lowered[:180]


def _clean_lesson(raw: str, prefix: str = "") -> str:
    cleaned = re.sub(r"\s+", " ", raw).strip(" \t\r\n,.;:-")
    if not cleaned:
        return ""
    if prefix and not cleaned.lower().startswith(prefix.lower().strip()):
        cleaned = f"{prefix}{cleaned}"
    if len(cleaned) > _MAX_LESSON_CHARS:
        cleaned = cleaned[: _MAX_LESSON_CHARS - 1].rstrip() + "…"
    return cleaned


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _extract_orchestration_lessons(
    tool_calls: Sequence[Mapping[str, Any]] | None,
    outcome: Mapping[str, Any] | str | None,
) -> list[ExtractedLearning]:
    """Extract high-signal orchestration lessons from tool execution outcomes."""
    if not tool_calls:
        return []
    lessons: list[ExtractedLearning] = []
    failures_by_tool: dict[str, list[str]] = {}
    succeeded_tools: set[str] = set()

    for call in tool_calls:
        if not isinstance(call, Mapping):
            continue
        name = str(call.get("name") or call.get("tool") or "").strip()
        if not name:
            continue
        is_error = bool(call.get("is_error")) or str(call.get("status", "")).lower() in {
            "error",
            "failed",
        }
        if is_error:
            err = str(call.get("error") or call.get("output") or "").strip()
            failures_by_tool.setdefault(name, []).append(err[:160])
        else:
            succeeded_tools.add(name)

    for tool_name, errors in failures_by_tool.items():
        if len(errors) >= 2:
            detail = errors[-1]
            lesson = _clean_lesson(
                f"Tool '{tool_name}' failed repeatedly ({len(errors)}x); "
                "validate inputs or pick an alternate tool before retrying"
                + (f" ({detail})" if detail else "")
            )
            key = normalize_learning_key(f"orchestration repeated failure {tool_name}")
            ev = f"tool={tool_name}; failures={len(errors)}; last_error={detail}"
            lessons.append(
                ExtractedLearning(
                    lesson=lesson,
                    category="orchestration_outcome",
                    evidence=ev[:_MAX_EVIDENCE_CHARS],
                    confidence=0.72,
                    normalized_key=key,
                    source="tool_outcome",
                )
            )
        elif (
            tool_name in succeeded_tools
            and isinstance(outcome, Mapping)
            and outcome.get("retried_with")
        ):
            alt = str(outcome["retried_with"]).strip()
            if alt:
                lesson = _clean_lesson(
                    f"Prefer '{alt}' when '{tool_name}' fails in this workspace"
                )
                key = normalize_learning_key(f"orchestration fallback {tool_name} to {alt}")
                lessons.append(
                    ExtractedLearning(
                        lesson=lesson,
                        category="orchestration_outcome",
                        evidence=f"tool={tool_name}; fallback={alt}"[:_MAX_EVIDENCE_CHARS],
                        confidence=0.76,
                        normalized_key=key,
                        source="tool_outcome",
                    )
                )

    return lessons


def _append_rule_to_dodaios_md(workspace_dir: Path, lesson: str) -> bool:
    """Append a learned rule to ``Dodaios.md``.

    Uses ``dodaios.memory.dodaios_doc.append_learned_rule`` when available and
    falls back to a safe marker-bounded update inside ``<workspace_dir>/Dodaios.md``.
    """
    rule_line = f"- {lesson.strip()}"
    try:
        dodaios_doc = importlib.import_module("dodaios.memory.dodaios_doc")

        fn = getattr(dodaios_doc, "append_learned_rule", None)
        if callable(fn):
            result = fn(workspace_dir, lesson.strip())
            return True if result is None else bool(result)
    except ImportError:
        log.debug("dodaios.memory.dodaios_doc not available; using safe Dodaios.md fallback")
    except Exception:  # broad-except: optional dodaios_doc helper must fall back cleanly
        log.warning(
            "dodaios_doc.append_learned_rule failed; using safe Dodaios.md fallback",
            exc_info=True,
        )

    doc_path = workspace_dir / "Dodaios.md"
    try:
        if doc_path.exists():
            existing = doc_path.read_text(encoding="utf-8")
        else:
            existing = "# Dodaios Workspace\n"
    except OSError:
        log.warning("Could not read %s for learned-rule update", doc_path, exc_info=True)
        return False

    normalized_new = normalize_learning_key(lesson)

    if LEARNED_SECTION_START in existing and LEARNED_SECTION_END in existing:
        start_idx = existing.index(LEARNED_SECTION_START)
        end_idx = existing.index(LEARNED_SECTION_END, start_idx)
        body_start = start_idx + len(LEARNED_SECTION_START)
        section_body = existing[body_start:end_idx]
        existing_lines = [ln.strip() for ln in section_body.splitlines() if ln.strip()]
        for ln in existing_lines:
            stripped = ln.lstrip("-* ").strip()
            if normalize_learning_key(stripped) == normalized_new:
                return False
        existing_lines.append(rule_line)
        new_section = "\n" + "\n".join(existing_lines) + "\n"
        updated = existing[:body_start] + new_section + existing[end_idx:]
    else:
        sep = "" if existing.endswith("\n") else "\n"
        updated = (
            f"{existing}{sep}\n"
            f"## Learned Rules\n\n"
            f"{LEARNED_SECTION_START}\n"
            f"{rule_line}\n"
            f"{LEARNED_SECTION_END}\n"
        )

    try:
        doc_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(doc_path.parent), prefix=".dodaios_md_", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(updated)
            os.replace(tmp_name, doc_path)
        except Exception:  # broad-except: remove partial temp file before re-raising
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
    except OSError:
        log.warning("Could not write learned rule to %s", doc_path, exc_info=True)
        return False
    return True


class SelfImprovementEngine:
    """Analyzes turns, stores deduplicated learnings in SQLite, and updates Dodaios.md."""

    def __init__(self, *, promote_confidence: float = DEFAULT_PROMOTE_CONFIDENCE) -> None:
        self._promote_confidence = float(promote_confidence)

    def analyze_turn(
        self,
        user_text: str,
        assistant_text: str = "",
        tool_calls: Sequence[Mapping[str, Any]] | None = None,
        outcome: Mapping[str, Any] | str | None = None,
    ) -> list[ExtractedLearning]:
        """Extract high-signal preferences, corrections, and orchestration lessons."""
        extracted: list[ExtractedLearning] = []
        seen_keys: set[str] = set()

        text = (user_text or "").strip()
        if text and not _CHITCHAT_RE.match(text) and not _SECRET_LIKE_RE.search(text):
            if len(text) >= 12 and len(text.split()) >= 3:
                for pattern, category, confidence, prefix in _DIRECTIVE_PATTERNS:
                    for match in pattern.finditer(text):
                        clause = match.group(1).strip()
                        if len(clause.split()) < 2:
                            continue
                        if _SECRET_LIKE_RE.search(clause):
                            continue
                        lesson = _clean_lesson(clause, prefix=prefix)
                        if not lesson:
                            continue
                        key = normalize_learning_key(lesson)
                        if not key or key in seen_keys:
                            continue
                        seen_keys.add(key)
                        extracted.append(
                            ExtractedLearning(
                                lesson=lesson,
                                category=category,
                                evidence=text[:_MAX_EVIDENCE_CHARS],
                                confidence=confidence,
                                normalized_key=key,
                                source="user_turn",
                            )
                        )

        for orch_item in _extract_orchestration_lessons(tool_calls, outcome):
            if orch_item.normalized_key and orch_item.normalized_key not in seen_keys:
                seen_keys.add(orch_item.normalized_key)
                extracted.append(orch_item)

        return extracted

    def record_learning(
        self,
        lesson: str,
        category: str,
        evidence: str,
        *,
        workspace_dir: str | Path | None = None,
        db_path: str | Path,
        confidence: float = 0.80,
        normalized_key: str | None = None,
    ) -> StoredLearning:
        """Persist a learning to SQLite with deduplication and optional Dodaios.md promotion."""
        cleaned_lesson = _clean_lesson(lesson)
        if not cleaned_lesson:
            raise ValueError("lesson must not be empty")
        if _SECRET_LIKE_RE.search(cleaned_lesson):
            raise ValueError("refusing to store secret-like text as a learning")

        key = normalized_key or normalize_learning_key(cleaned_lesson)
        if not key:
            raise ValueError("normalized_key could not be derived from lesson")

        db_file = Path(db_path)
        db_file.parent.mkdir(parents=True, exist_ok=True)
        now = _utc_now_iso()
        clamped_conf = max(0.1, min(1.0, float(confidence)))
        clipped_evidence = (evidence or "").strip()[:_MAX_EVIDENCE_CHARS]

        conn = sqlite3.connect(str(db_file))
        try:
            conn.row_factory = sqlite3.Row
            conn.executescript(_SCHEMA_SQL)
            existing = conn.execute(
                "SELECT * FROM dodaios_learnings WHERE normalized_key = ?",
                (key,),
            ).fetchone()

            if existing is not None:
                new_hits = int(existing["hit_count"]) + 1
                base_conf = max(float(existing["confidence"]), clamped_conf)
                new_conf = min(1.0, round(base_conf + 0.05, 4))
                chosen_lesson = (
                    cleaned_lesson
                    if len(cleaned_lesson) > len(str(existing["lesson"]))
                    else str(existing["lesson"])
                )
                merged_evidence = clipped_evidence or str(existing["evidence"])
                conn.execute(
                    """
                    UPDATE dodaios_learnings
                    SET lesson = ?, category = ?, evidence = ?, confidence = ?,
                        hit_count = ?, active = 1, updated_at = ?
                    WHERE normalized_key = ?
                    """,
                    (chosen_lesson, category, merged_evidence, new_conf, new_hits, now, key),
                )
                row_id = int(existing["id"])
                created_at = str(existing["created_at"])
            else:
                cur = conn.execute(
                    """
                    INSERT INTO dodaios_learnings
                        (normalized_key, lesson, category, evidence,
                         confidence, hit_count, active, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, 1, 1, ?, ?)
                    """,
                    (key, cleaned_lesson, category, clipped_evidence, clamped_conf, now, now),
                )
                row_id = int(cur.lastrowid or 0)
                new_hits = 1
                new_conf = clamped_conf
                chosen_lesson = cleaned_lesson
                merged_evidence = clipped_evidence
                created_at = now
            conn.commit()
        finally:
            conn.close()

        promoted = False
        if workspace_dir is not None and (new_conf >= self._promote_confidence or new_hits >= 2):
            promoted = _append_rule_to_dodaios_md(Path(workspace_dir), chosen_lesson)

        return StoredLearning(
            id=row_id,
            normalized_key=key,
            lesson=chosen_lesson,
            category=category,
            evidence=merged_evidence,
            confidence=new_conf,
            hit_count=new_hits,
            active=True,
            created_at=created_at,
            updated_at=now,
            promoted_to_doc=promoted,
        )

    def get_active_learnings(
        self,
        db_path: str | Path,
        limit: int = 15,
    ) -> list[StoredLearning]:
        """Return active learned rules ordered by confidence, hit count, and recency."""
        db_file = Path(db_path)
        if not db_file.exists():
            return []
        safe_limit = max(1, min(100, int(limit)))
        conn = sqlite3.connect(str(db_file))
        try:
            conn.row_factory = sqlite3.Row
            conn.executescript(_SCHEMA_SQL)
            rows = conn.execute(
                """
                SELECT id, normalized_key, lesson, category, evidence,
                       confidence, hit_count, active, created_at, updated_at
                FROM dodaios_learnings
                WHERE active = 1
                ORDER BY confidence DESC, hit_count DESC, updated_at DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        finally:
            conn.close()

        return [
            StoredLearning(
                id=int(r["id"]),
                normalized_key=str(r["normalized_key"]),
                lesson=str(r["lesson"]),
                category=str(r["category"]),
                evidence=str(r["evidence"]),
                confidence=float(r["confidence"]),
                hit_count=int(r["hit_count"]),
                active=bool(r["active"]),
                created_at=str(r["created_at"]),
                updated_at=str(r["updated_at"]),
            )
            for r in rows
        ]

    def process_turn(
        self,
        user_text: str,
        assistant_text: str = "",
        tool_calls: Sequence[Mapping[str, Any]] | None = None,
        outcome: Mapping[str, Any] | str | None = None,
        *,
        workspace_dir: str | Path | None = None,
        db_path: str | Path,
    ) -> list[StoredLearning]:
        """Analyze a turn and persist every extracted learning."""
        candidates = self.analyze_turn(
            user_text=user_text,
            assistant_text=assistant_text,
            tool_calls=tool_calls,
            outcome=outcome,
        )
        stored: list[StoredLearning] = []
        for item in candidates:
            stored.append(
                self.record_learning(
                    lesson=item.lesson,
                    category=item.category,
                    evidence=item.evidence,
                    workspace_dir=workspace_dir,
                    db_path=db_path,
                    confidence=item.confidence,
                    normalized_key=item.normalized_key,
                )
            )
        return stored


def format_learnings_block(learnings: Sequence[StoredLearning]) -> str:
    """Render active learnings as a compact turn-context block for Dodaios."""
    if not learnings:
        return ""
    lines = ["LEARNED WORKSPACE RULES"]
    for item in learnings:
        lines.append(f"- [{item.category}] {item.lesson}")
    return "\n".join(lines)


__all__ = [
    "DEFAULT_PROMOTE_CONFIDENCE",
    "ExtractedLearning",
    "LEARNED_SECTION_END",
    "LEARNED_SECTION_START",
    "SelfImprovementEngine",
    "StoredLearning",
    "format_learnings_block",
    "normalize_learning_key",
]
