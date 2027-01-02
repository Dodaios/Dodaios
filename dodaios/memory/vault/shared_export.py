"""Bridge the personal memory vault into the shared agent-memory INBOX.

SDD-AGENT-MEMORY-002 WS1: a scheduled, idempotent export of the current
memories plus the static instruction documents to the Obsidian vault through
``memory.ps1 -Action contribute`` as agent ``nelson`` / project ``personal``.

The vault database is opened read-only (SQLite ``mode=ro``); nothing here
writes to it. Every rendered document passes the same sensitive-content
rules the shared runtime enforces (a Python port of ``Assert-SafeText``)
plus the vault's own classifications: ``sensitive`` memories and ``private``
scope never leave the app. Documents whose content is unchanged since the
last successful export are not re-submitted; the runtime deduplicates by
content hash anyway, so a repeated run can never create a second record.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dodaios.memory.vault.models import Memory
from dodaios.memory.vault.portable import markdown_files
from dodaios.memory.vault.store import memory_from_row

AGENT = "nelson"
PROJECT = "personal"
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"

_CURRENT = "m.expired_at IS NULL AND (m.valid_to IS NULL OR m.valid_to > ?)"

#: Static documents that carry the assistant's own guidelines. Each is
#: contributed once per content change, never per run.
_STATIC_DOCS: tuple[tuple[str, str, str, str], ...] = (
    # (path inside data/, export slug, contribution type, confidence)
    ("workspace/SOUL.md", "soul", "convention", "owner_reported"),
    ("workspace/USER.md", "user-profile", "fact", "owner_reported"),
    ("agent_instructions/Nelson.md", "nelson-instructions", "requirement", "owner_reported"),
    ("agents/society/jarvis/MEMORY.md", "jarvis-memory", "learning", "owner_reported"),
)

_KIND_TO_TYPE = {
    "profile": "convention",
    "preference": "convention",
    "relationship": "fact",
    "project": "fact",
    "reference": "fact",
    "procedural": "requirement",
    "episode": "learning",
    "ephemeral": "fact",
}

#: Port of ``Assert-SafeText`` in SharedMemory.psm1. Keep in sync: the runtime
#: re-checks every contribution, so a drift here only changes what is skipped
#: locally versus rejected remotely.
_SAFE_PATTERNS = [
    re.compile(p)
    for p in (
        r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
        r"\b(?:sk-(?:proj-|ant-)?[a-z0-9_-]{16,}|gh[pousr]_[a-z0-9]{20,}"
        r"|github_pat_[a-z0-9_]{20,}|AKIA[A-Z0-9]{16})\b",
        r"\b(?:password|passwd|senha|api[_-]?key|access[_-]?token|client[_-]?secret"
        r"|authorization)\b\s*[=:]\s*[\"']?[^\s\"']{6,}",
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b",
        r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b",
        r"\b(?:diagn[oó]stico m[ée]dico|prontu[á]rio|extrato banc[á]rio"
        r"|numero do cart[ãa]o|n[úu]mero do cart[ãa]o)\b",
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    )
]
_CARD_LIKE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def contains_sensitive_text(text: str) -> bool:
    """True when the shared runtime would block this text (Assert-SafeText port)."""
    if any(p.search(text) for p in _SAFE_PATTERNS):
        return True
    return _CARD_LIKE.search(text) is not None


class ReadOnlyVault:
    """The read side of ``MemoryVault`` over a ``mode=ro`` SQLite connection.

    Only the members ``portable.markdown_files`` and this exporter need are
    implemented; the database is never migrated, journaled or written.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        self._db.row_factory = sqlite3.Row

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> ReadOnlyVault:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @property
    def vault_id(self) -> str:
        row = self._db.execute("SELECT value FROM meta WHERE key='vault_id'").fetchone()
        return str(row["value"]) if row else ""

    def now(self) -> str:
        return utc_now()

    def _has_subject_column(self) -> bool:
        columns = self._db.execute("PRAGMA table_info(memory)")
        return any(r["name"] == "subject_ref" for r in columns)

    def list(self, *, include_closed: bool = False) -> list[Memory]:
        sql = "SELECT m.* FROM memory m"
        where: list[str] = []
        args: list[Any] = []
        if self._has_subject_column():
            # A household member's memory is theirs, never part of the owner's export.
            where.append("m.subject_ref IS NULL")
        if not include_closed:
            where.append(_CURRENT)
            args.append(self.now())
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY m.recorded_at DESC, m.id DESC"
        return [memory_from_row(self._db, row) for row in self._db.execute(sql, args)]

    def stats(self) -> dict[str, Any]:
        now = self.now()
        current = self._db.execute(
            f"SELECT COUNT(*) FROM memory m WHERE {_CURRENT}",  # noqa: S608
            (now,),
        ).fetchone()[0]
        return {"current": current}


@dataclass(frozen=True)
class ExportDoc:
    """One file the exporter writes and may contribute."""

    rel_path: str  # path inside the export dir, e.g. memories/<id>.md
    text: str
    task_id: str
    contrib_type: str
    confidence: str
    origin: str  # 'memory', 'static' or 'page'


def _task_id(prefix: str, key: str) -> str:
    """Stable slug-safe task id. Hash-derived so timestamps or digit runs in
    the source id can never trip the runtime's card-number heuristic."""
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{digest}"


def _memory_doc(memory: Memory) -> str:
    lines = [
        "---",
        f"id: {memory.id}",
        f"kind: {memory.kind}",
        f"origin: {memory.origin}",
        f"scope: {memory.scope}",
        f"recorded_at: {memory.recorded_at}",
    ]
    if memory.entities:
        lines.append("entities: " + json.dumps(list(memory.entities), ensure_ascii=False))
    if memory.valid_from:
        lines.append(f"valid_from: {memory.valid_from}")
    if memory.valid_to:
        lines.append(f"valid_to: {memory.valid_to}")
    if memory.pinned:
        lines.append("pinned: true")
    lines += ["---", "", memory.text, ""]
    return "\n".join(lines)


def iter_export_documents(
    vault: ReadOnlyVault, data_dir: Path
) -> tuple[list[ExportDoc], list[dict[str, str]]]:
    """Render every exportable document plus the portable pages.

    Returns ``(documents, skipped)``; ``skipped`` entries say why a memory or
    static file did not make it (``skipped-private``, ``skipped-sensitive``,
    ``skipped-pattern``, ``missing``).
    """
    documents: list[ExportDoc] = []
    skipped: list[dict[str, str]] = []
    for memory in vault.list():
        if memory.sensitivity == "sensitive" or memory.scope == "private":
            skipped.append({"origin": "memory", "id": memory.id, "reason": "skipped-private"})
            continue
        text = _memory_doc(memory)
        if contains_sensitive_text(text):
            skipped.append({"origin": "memory", "id": memory.id, "reason": "skipped-sensitive"})
            continue
        documents.append(
            ExportDoc(
                rel_path=f"memories/{memory.id}.md",
                text=text,
                task_id=_task_id("nelson-mem", memory.id),
                contrib_type=_KIND_TO_TYPE.get(memory.kind, "fact"),
                confidence="inferred" if memory.origin == "inferred" else "owner_reported",
                origin="memory",
            )
        )
    for rel, slug, contrib_type, confidence in _STATIC_DOCS:
        source = data_dir / rel
        if not source.is_file():
            skipped.append({"origin": "static", "id": rel, "reason": "missing"})
            continue
        text = source.read_text(encoding="utf-8")
        if contains_sensitive_text(text):
            skipped.append({"origin": "static", "id": rel, "reason": "skipped-sensitive"})
            continue
        documents.append(
            ExportDoc(
                rel_path=f"static/{slug}.md",
                text=text,
                task_id=_task_id("nelson-doc", slug),
                contrib_type=contrib_type,
                confidence=confidence,
                origin="static",
            )
        )
    return documents, skipped


def portable_pages(vault: ReadOnlyVault) -> dict[str, str]:
    """The same artifacts as the app's Markdown export (MEMORY.md + kind pages)."""
    return markdown_files(vault)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_documents(export_dir: Path, documents: list[ExportDoc]) -> dict[str, Path]:
    """Materialize every document; returns rel_path -> absolute file path."""
    written: dict[str, Path] = {}
    for doc in documents:
        target = export_dir / doc.rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(doc.text, encoding="utf-8", newline="\n")
        written[doc.rel_path] = target
    return written


def build_contribution_payload(
    doc: ExportDoc, source_path: Path, source_hash: str
) -> dict[str, Any]:
    return {
        "task_id": doc.task_id,
        "project": PROJECT,
        "agent": AGENT,
        "type": doc.contrib_type,
        "confidence": doc.confidence,
        "sensitivity": "internal",
        "source_path": str(source_path),
        "source_hash": source_hash,
        "source_commit": "",
        "content": doc.text,
        "created_at": utc_now(),
    }


SubmitFn = Callable[[dict[str, Any], Path], dict[str, Any]]


def submit_via_memory_ps1(memory_ps1: Path) -> SubmitFn:
    """The real submit: write the payload JSON and call ``memory.ps1 contribute``."""

    def _submit(payload: dict[str, Any], payload_path: Path) -> dict[str, Any]:
        payload_path.parent.mkdir(parents=True, exist_ok=True)
        payload_path.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        proc = subprocess.run(
            [
                POWERSHELL,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(memory_ps1),
                "-Action",
                "contribute",
                "-Agent",
                AGENT,
                "-InputFile",
                str(payload_path),
            ],
            capture_output=True,
            timeout=180,
        )
        out = proc.stdout.decode("utf-8", errors="replace")
        if proc.returncode == 0 and out.strip():
            return json.loads(out)
        err = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
        return {
            "status": "error",
            "error": err[-1] if err else f"exit {proc.returncode}",
        }

    return _submit


def export(
    *,
    data_dir: Path,
    export_dir: Path,
    memory_ps1: Path,
    submit: SubmitFn | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run one export pass. Returns a report; also appends to export-log.jsonl."""
    db_path = data_dir / "memory" / "vault.db"
    state_path = export_dir / "state.json"
    report: dict[str, Any] = {
        "at": utc_now(),
        "vault": str(db_path),
        "export_dir": str(export_dir),
        "dry_run": dry_run,
        "documents": 0,
        "written": 0,
        "submitted": 0,
        "unchanged": 0,
        "persisted": 0,
        "pending": 0,
        "errors": 0,
        "skipped": [],
        "results": [],
    }
    if not db_path.is_file():
        report["status"] = "error"
        report["error"] = f"vault.db not found: {db_path}"
        _append_log(export_dir, report)
        return report
    state = _load_state(state_path)
    submit_fn = submit if submit is not None else submit_via_memory_ps1(memory_ps1)
    payload_dir = export_dir / ".payloads"
    try:
        with ReadOnlyVault(db_path) as vault:
            documents, skipped = iter_export_documents(vault, data_dir)
            pages = portable_pages(vault)
            report["vault_id"] = vault.vault_id
            report["current_memories"] = vault.stats()["current"]
    except sqlite3.Error as exc:
        report["status"] = "error"
        report["error"] = f"vault.db unreadable: {exc}"
        _append_log(export_dir, report)
        return report
    report["skipped"] = skipped
    report["documents"] = len(documents)
    written = write_documents(export_dir, documents)
    report["written"] = len(written)
    pages_dir = export_dir / "pages"
    for name, text in pages.items():
        target = pages_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    new_state: dict[str, Any] = {}
    for doc in documents:
        path = written[doc.rel_path]
        digest = sha256_text(path.read_text(encoding="utf-8"))
        previous = state.get(doc.rel_path)
        entry = {
            "sha256": digest,
            "task_id": doc.task_id,
            "contrib_type": doc.contrib_type,
            "confidence": doc.confidence,
            "origin": doc.origin,
        }
        if previous and previous.get("sha256") == digest and previous.get("status") == "persisted":
            entry["status"] = "persisted"
            entry["id"] = previous.get("id")
            report["unchanged"] += 1
            new_state[doc.rel_path] = entry
            continue
        if dry_run:
            entry["status"] = "dry-run"
            report["results"].append({"path": doc.rel_path, "status": "dry-run"})
            new_state[doc.rel_path] = entry
            continue
        payload = build_contribution_payload(doc, path, digest)
        # The runtime scans the whole payload, not only the document body;
        # check the same surface locally so a metadata digit run is skipped
        # here instead of rejected remotely.
        if contains_sensitive_text(json.dumps(payload, ensure_ascii=False)):
            entry["status"] = "skipped-sensitive"
            report["results"].append(
                {"path": doc.rel_path, "status": "skipped-sensitive"}
            )
            new_state[doc.rel_path] = entry
            continue
        result = submit_fn(payload, payload_dir / f"{doc.task_id}.json")
        status = str(result.get("status", "error"))
        entry["status"] = status
        entry["id"] = result.get("id")
        entry["error"] = result.get("error")
        report["results"].append(
            {"path": doc.rel_path, "status": status, "id": result.get("id"),
             "error": result.get("error")}
        )
        if status == "persisted":
            report["persisted"] += 1
        elif status == "pending":
            report["pending"] += 1
        else:
            report["errors"] += 1
        new_state[doc.rel_path] = entry
    # Forget documents that no longer exist (memory forgotten/expired, static
    # removed): they are simply absent from new_state.
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(new_state, indent=2), encoding="utf-8")
    report["status"] = "ok" if report["pending"] == 0 and report["errors"] == 0 else "degraded"
    _append_log(export_dir, report)
    return report


def _load_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        # A missing or corrupt state file only means "export everything again";
        # the runtime deduplicates by content hash, so silence is safe here.
        return {}


def _append_log(export_dir: Path, report: dict[str, Any]) -> None:
    try:
        export_dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(report, ensure_ascii=False)
        with (export_dir / "export-log.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        # The log is best-effort telemetry; a read-only export dir must not
        # fail an otherwise successful export, so the write is dropped.
        pass
