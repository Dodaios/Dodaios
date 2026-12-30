"""Independent checks of delegated work: the lead's "did it really happen" step.

A worker that reports "done" is a claim. These checks read the evidence the
work left behind (the repository's diff, the file on disk, the evidence refs of
a society result) and answer ``verified`` / ``unverified`` / ``failed``. They
only read: nothing is run, started or changed, and no model is asked.

``verified``    every check passed and the work shows proof it works
``unverified``  nothing contradicts the claim but nothing proves it either
``failed``      a check found the claim false (empty diff, missing file, dead ref)
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal

from dodaios.core.git_safe import all_but_args, not_checked, unchecked_edits, unchecked_files

__all__ = ["Check", "DelegateRecord", "Verification", "verify_record"]

log = logging.getLogger(__name__)

Verdict = Literal["verified", "unverified", "failed"]
#: ``(git arguments, folder) -> stdout`` of a read-only git call, ``None`` when it did not work.
GitReader = Callable[[list[str], Path], str | None]

_MAX_ARTIFACT_BYTES = 16_000_000
_MAGIC: dict[str, bytes] = {
    ".png": b"\x89PNG",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".gif": b"GIF8",
    ".pdf": b"%PDF",
}
_EVENT_REF = re.compile(r"^(?:event:)?[0-9a-f]{32}$|^event:\S+$", re.I)


@dataclass(frozen=True, slots=True)
class Check:
    """One check. ``ok`` is ``None`` when it could not be made."""

    name: str
    ok: bool | None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"check": self.name, "ok": self.ok, "detail": self.detail}


@dataclass(slots=True)
class DelegateRecord:
    """What a job left behind, as far as the caller could resolve it."""

    job_id: str
    kind: Literal["coding", "artifact", "society"]
    #: Folder the coding work ran in.
    cwd: str = ""
    artifact_path: str = ""
    #: The ``evidence`` refs a society result listed.
    evidence: list[str] = field(default_factory=list)
    #: The test command the job recorded and its outcome (``passed`` / ``failed``).
    test_command: str = ""
    test_result: str = ""
    #: Resolves a society event ref; ``None`` when no board is reachable.
    event_exists: Callable[[str], bool] | None = None


@dataclass(slots=True)
class Verification:
    job_id: str
    kind: str
    verdict: Verdict
    summary: str
    checks: list[Check] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "verdict": self.verdict,
            "summary": self.summary,
            "evidence": [c.to_dict() for c in self.checks],
        }


def _verdict(checks: list[Check], *, proven: bool) -> Verdict:
    if any(c.ok is False for c in checks):
        return "failed"
    if proven and checks and all(c.ok for c in checks):
        return "verified"
    return "unverified"


def _diff_stat(folder: Path, git_out: GitReader) -> tuple[list[str] | None, str]:
    """What ``git diff --stat`` and, for the files Git cannot check, the index say; and a note."""
    try:
        hidden = unchecked_files(folder)
        shown = all_but_args(hidden)
        edits = unchecked_edits(folder, hidden)
    except (OSError, subprocess.SubprocessError) as exc:
        log.info("verify: %s cannot be compared: %s", folder, exc)
        return None, str(exc)
    stat = git_out(["diff", "--stat", "HEAD", *shown], folder)
    if stat is None:
        return None, not_checked(edits)
    parts = stat.strip().splitlines()[-1:]
    if hidden:
        names = [f":(top,literal){name}" for name in sorted(hidden)]
        staged = git_out(["diff", "--cached", "--name-only", "HEAD", "--", *names], folder)
        if staged:
            parts.append(f"{len(staged.splitlines())} staged file(s)")
    return parts, not_checked(edits)


def _changes(
    folder: Path, git_out: GitReader, stat: list[str], status: str, hidden: str
) -> Check:
    ahead = (git_out(["rev-list", "--count", "origin/main..HEAD"], folder) or "0").strip()
    untracked = [ln for ln in status.splitlines() if ln.startswith("??")]
    parts = list(stat)
    if untracked:
        parts.append(f"{len(untracked)} new file(s)")
    if ahead not in ("", "0"):
        parts.append(f"{ahead} commit(s) ahead of main")
    if parts:
        return Check("changes", True, "; ".join([*parts, hidden] if hidden else parts))
    if hidden:
        return Check("changes", None, hidden)
    return Check("changes", False, "no diff, new file or commit")


def _check_coding(record: DelegateRecord, git_out: GitReader) -> Verification:
    checks: list[Check] = []
    folder = Path(record.cwd) if record.cwd else None
    if folder is None or not folder.is_dir():
        checks.append(Check("workspace", None, "the folder the job ran in is not reachable"))
        return Verification(
            record.job_id, "coding", "unverified", "The job's folder cannot be read.", checks
        )
    stat, hidden = _diff_stat(folder, git_out)
    status = git_out(["status", "--porcelain"], folder)
    if stat is None and status is None:
        checks.append(Check("git", None, "not a git repository or git is unavailable"))
        return Verification(
            record.job_id, "coding", "unverified", "The folder's changes cannot be read.", checks
        )
    changes = _changes(folder, git_out, stat or [], status or "", hidden)
    checks.append(changes)
    tests_ok: bool | None = None
    if record.test_command and record.test_result:
        tests_ok = record.test_result.lower() in ("passed", "pass", "ok", "success")
        checks.append(Check("tests", tests_ok, f"{record.test_command}: {record.test_result}"))
    else:
        checks.append(Check("tests", None, "no test run was recorded for this job"))
    verdict = _verdict(checks, proven=tests_ok is True)
    summary = {
        "verified": "Changes exist and the recorded tests passed.",
        "unverified": "Nothing shows whether the job changed anything."
        if changes.ok is None
        else "Changes exist, but nothing proves they work (no recorded passing test).",
        "failed": "The claim does not hold; see the failed check.",
    }[verdict]
    return Verification(record.job_id, "coding", verdict, summary, checks)


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags = 0
        self.text = 0
        self.media = False
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags += 1
        if tag in ("script", "style"):
            self._skip += 1
        if tag in ("img", "svg", "canvas", "video", "iframe"):
            self.media = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.text += len(data.strip())


def _check_artifact(record: DelegateRecord) -> Verification:
    path = Path(record.artifact_path)
    checks: list[Check] = []
    if not path.is_file():
        checks.append(Check("exists", False, f"no file at {path}"))
        return Verification(record.job_id, "artifact", "failed", "The file does not exist.", checks)
    size = path.stat().st_size
    checks.append(Check("exists", True, f"{size} bytes"))
    if size == 0:
        checks.append(Check("not_empty", False, "the file is empty"))
        return Verification(record.job_id, "artifact", "failed", "The file is empty.", checks)
    suffix = path.suffix.lower()
    if size > _MAX_ARTIFACT_BYTES:
        checks.append(Check("renders", None, "too large to inspect"))
    elif suffix in (".html", ".htm"):
        page = _Page()
        try:
            page.feed(path.read_text(encoding="utf-8", errors="replace"))
            page.close()
            sane = page.tags > 0 and (page.text > 0 or page.media)
            checks.append(
                Check(
                    "renders",
                    sane,
                    f"{page.tags} elements, {page.text} characters of text"
                    if sane
                    else "the page has no visible content",
                )
            )
        except Exception as exc:  # noqa: BLE001 - an unparsable page is the finding
            log.info("delegate verify: %s does not parse: %s", path, exc)
            checks.append(Check("renders", False, f"the page does not parse: {exc}"))
    elif suffix == ".json":
        try:
            json.loads(path.read_text(encoding="utf-8"))
            checks.append(Check("renders", True, "valid JSON"))
        except ValueError as exc:
            log.info("delegate verify: %s is not valid JSON: %s", path, exc)
            checks.append(Check("renders", False, f"invalid JSON: {exc}"))
    elif suffix in _MAGIC:
        ok = path.read_bytes()[:8].startswith(_MAGIC[suffix])
        checks.append(Check("renders", ok, f"{suffix} header {'matches' if ok else 'is wrong'}"))
    elif suffix in (".md", ".txt", ".csv", ".svg", ".css", ".js", ".py"):
        checks.append(Check("renders", True, "non-empty text file"))
    else:
        checks.append(Check("renders", None, f"{suffix or 'this'} type is not inspected"))
    verdict = _verdict(checks, proven=True)
    summary = {
        "verified": "The file exists, is not empty and looks sound.",
        "unverified": "The file exists and is not empty; its content could not be judged.",
        "failed": "The file is missing, empty or broken.",
    }[verdict]
    return Verification(record.job_id, "artifact", verdict, summary, checks)


def _ref_check(ref: str, record: DelegateRecord) -> Check:
    ref = ref.strip()
    if re.match(r"^https?://", ref, re.I):
        return Check(ref, None, "web link: not fetched")
    if _EVENT_REF.match(ref):
        if record.event_exists is None:
            return Check(ref, None, "the board is not reachable")
        found = record.event_exists(ref.removeprefix("event:"))
        return Check(ref, found, "board event found" if found else "no such board event")
    candidate = Path(ref)
    if not candidate.is_absolute() and record.cwd:
        candidate = Path(record.cwd) / ref
    if candidate.exists():
        return Check(ref, True, "exists")
    return Check(ref, False, "does not exist")


def _check_society(record: DelegateRecord) -> Verification:
    if not record.evidence:
        return Verification(
            record.job_id,
            "society",
            "unverified",
            "The result lists no evidence to check.",
            [Check("evidence", None, "no evidence refs listed")],
        )
    checks = [_ref_check(str(ref), record) for ref in record.evidence]
    verdict = _verdict(checks, proven=True)
    dead = [c.name for c in checks if c.ok is False]
    summary = {
        "verified": f"All {len(checks)} evidence ref(s) exist.",
        "unverified": "No evidence ref is wrong, but some could not be checked.",
        "failed": "Evidence ref(s) do not exist: " + ", ".join(dead[:5]),
    }[verdict]
    return Verification(record.job_id, "society", verdict, summary, checks)


def verify_record(record: DelegateRecord, *, git_out: GitReader) -> Verification:
    """Run the checks for the job's kind. Blocking: call it off the event loop.

    ``git_out`` runs one read-only git command in a folder and returns its output,
    or ``None`` when git is missing or the command fails; only a coding job uses it.
    """
    if record.kind == "coding":
        return _check_coding(record, git_out)
    if record.kind == "artifact":
        return _check_artifact(record)
    return _check_society(record)
