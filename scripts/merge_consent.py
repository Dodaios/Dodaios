"""Local merge intent for one PR. Never a replacement for fresh GitHub checks."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

_SHA = re.compile("[0-9a-f]{40}")
# The agent still has to review behavior. Paths alone cannot establish equivalence.
_PROTECTED = re.compile(
    r"(^|/)(?:\.github|\.githooks|scripts/ci|scripts/previews|migrations?|schemas?|"
    r"permissions?|security|billing|secrets?|auth|oauth|payments?|updater|releases?)(?:[._/-]|$)"
    r"|(?:^|/)(?:AGENTS\.md|pyproject\.toml|(?:package(?:-lock)?|tsconfig)\.json|"
    r"requirements[^/]*\.txt|[^/]*\.lock|\.env[^/]*)$"
    r"|^scripts/(?:agent_land|agent_done_gate|merge_consent|follow_main_once)\.py$"
    r"|^dodaios/core/config(?:_writer)?\.py$"
    r"|(?:^|[_./-])(?:auth|permission[s]?|credential[s]?|oauth|keyring|billing|"
    r"schema|secret[s]?|migration|security|encryption|installer|signing)(?:[_./-]|$)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Consent:
    repo: str
    number: int
    branch: str
    original: str
    head: str
    source: str
    ticket: str
    reason: str = ""


def _path(common: Path, repo: str, number: int) -> Path:
    slug = hashlib.sha256(repo.casefold().encode()).hexdigest()[:20]
    return common / "dodaios-merge-consent" / slug / f"{int(number)}.json"


def _write(path: Path, value: Consent) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix("." + uuid.uuid4().hex)
    temp.write_text(json.dumps(asdict(value)), encoding="utf-8")
    temp.replace(path)


def grant(common: Path, repo: str, number: int, branch: str, head: str, source: str) -> Consent:
    if not (
        repo and branch and number > 0 and _SHA.fullmatch(head) and source in {"chat", "review"}
    ):
        raise ValueError("Invalid merge approval identity")
    value = Consent(repo.casefold(), number, branch, head, head, source, uuid.uuid4().hex)
    _write(_path(common, repo, number), value)
    return value


def revoke(common: Path, repo: str, number: int) -> None:
    _path(common, repo, number).unlink(missing_ok=True)


def lookup(common: Path | None, repo: str, number: int, branch: str, head: str) -> Consent | None:
    if not common or not repo or not _SHA.fullmatch(head):
        return None
    path = _path(common, repo, number)
    try:
        value = Consent(**json.loads(path.read_text(encoding="utf-8")))
        if (value.repo, value.number, value.branch) != (repo.casefold(), number, branch):
            return None
        if not _SHA.fullmatch(value.original) or value.head != value.original:
            return None
        if value.head == head:
            return value
        candidate = Consent(
            **json.loads(path.with_suffix(f".{head}.json").read_text(encoding="utf-8"))
        )
        if candidate.reason and candidate == replace(value, head=head, reason=candidate.reason):
            return candidate
    except (OSError, ValueError, TypeError):
        return None  # Missing or corrupt evidence cannot authorize a merge.
    return None


def repair_scope(value: Consent, head: str, reason: str, runner: Callable) -> Consent:
    """Compare with the person's original baseline, even after several repair pushes."""
    if not reason.strip() or not _SHA.fullmatch(head) or head == value.head:
        raise ValueError("A new commit and a repair explanation are required")
    if runner(["git", "merge-base", "--is-ancestor", value.head, head]).returncode:
        raise ValueError("The reviewed history has changed")
    changes = runner(
        ["git", "diff", "--name-status", "--no-renames", "-z", value.original, head, "--"]
    )
    if changes.returncode or not changes.stdout.endswith("\0"):
        raise ValueError("Cannot establish the cumulative repair scope")
    parts = changes.stdout[:-1].split("\0")
    if len(parts) % 2:
        raise ValueError("Incomplete repair diff")
    for status, path in zip(parts[::2], parts[1::2], strict=True):
        # Test-only fixes can exercise a sensitive component without changing it.
        test = (
            path.startswith("tests/")
            and path.rsplit("/", 1)[-1].startswith("test_")
            and path.endswith(".py")
        ) or path.endswith((".test.ts", ".test.tsx"))
        if status not in {"A", "M"} or (not test and _PROTECTED.search(path)):
            raise ValueError(f"Fresh review required for {path}")
    return replace(value, head=head, reason=reason.strip()[:500])


def carry(common: Path, value: Consent) -> None:
    # Each candidate references a unique grant. A concurrent revocation or later
    # approval invalidates every older candidate without needing a global lock.
    if not value.reason or not _SHA.fullmatch(value.head):
        raise ValueError("Missing repair declaration")
    path = _path(common, value.repo, value.number)
    _write(path.with_suffix(f".{value.head}.json"), value)
