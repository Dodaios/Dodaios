"""Controllable memory proposals: nothing enters the vault unapproved.

Automatic writers (the Obsidian sync, a chat import, a background curator)
stage candidate memories here instead of writing them. The person reviews
the list note by note: ``approve`` writes through ``MemoryVault.remember``
(with origin ``imported`` or ``inferred`` as staged), ``reject`` drops the
row. The store is one JSON file under the memory folder, written atomically;
a corrupt file reads as empty rather than bricking the feature.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from dodaios.core.paths import runtime_data_dir
from dodaios.memory.vault.models import KINDS

_FILE = "memory-proposals.json"
_MAX_PROPOSALS = 500
_MAX_TEXT = 2000
log = logging.getLogger(__name__)


class _VaultLike(Protocol):
    def remember(self, text: str, kind: str = ..., **kwargs: Any) -> Any: ...


@dataclass(slots=True)
class Proposal:
    id: str
    text: str
    kind: str = "project"
    origin: str = "imported"
    source: dict[str, Any] = field(default_factory=dict)
    proposed_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "kind": self.kind,
            "origin": self.origin,
            "source": dict(self.source),
            "proposed_at": self.proposed_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Proposal:
        return cls(
            id=str(data["id"]),
            text=str(data.get("text") or ""),
            kind=str(data.get("kind") or "project"),
            origin=str(data.get("origin") or "imported"),
            source=dict(data.get("source") or {}),
            proposed_at=float(data.get("proposed_at") or 0.0),
        )


class ProposalStore:
    """JSON-file staging area for candidate memories."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (runtime_data_dir() / "memory" / _FILE)

    def _read(self) -> list[Proposal]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.debug("proposals._read ignored unreadable file %s: %s", self.path, exc)
            return []
        rows = data.get("proposals") if isinstance(data, dict) else data
        return [Proposal.from_dict(r) for r in rows or () if isinstance(r, dict)]

    def _write(self, proposals: list[Proposal]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"proposals": [p.to_dict() for p in proposals]}, ensure_ascii=False
        )
        fd, tmp = tempfile.mkstemp(prefix=".proposals-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp, self.path)
        except BaseException:  # broad-except: cleanup runs on any failure, then re-raises
            try:
                os.unlink(tmp)
            except OSError as exc:
                log.debug("proposals._write cleanup failed for %s: %s", tmp, exc)
            raise

    def propose(
        self,
        text: str,
        *,
        kind: str = "project",
        origin: str = "imported",
        source: dict[str, Any] | None = None,
    ) -> Proposal:
        """Stage one candidate; identical pending text is not duplicated."""
        text = " ".join(text.split())[:_MAX_TEXT]
        if len(text) < 4:
            raise ValueError("a proposal needs at least a few words")
        # The vault rejects unknown kinds (and ephemeral needs an end date);
        # a staged proposal must be writable when the person approves it.
        if kind not in KINDS or kind == "ephemeral":
            kind = "project"
        proposals = self._read()
        for existing in proposals:
            if existing.text.casefold() == text.casefold():
                return existing
        proposal = Proposal(
            id=uuid.uuid4().hex[:12],
            text=text,
            kind=kind,
            origin=origin if origin in ("user", "inferred", "imported") else "imported",
            source=dict(source or {}),
        )
        proposals.append(proposal)
        self._write(proposals[-_MAX_PROPOSALS:])
        return proposal

    def list(self) -> list[Proposal]:
        """Pending proposals, oldest first (review order)."""
        return sorted(self._read(), key=lambda p: p.proposed_at)

    def get(self, proposal_id: str) -> Proposal | None:
        for proposal in self._read():
            if proposal.id == proposal_id:
                return proposal
        return None

    def approve(self, proposal_id: str, vault: _VaultLike) -> Any:
        """Write the proposal into the vault, then drop it from the queue."""
        proposal = self.get(proposal_id)
        if proposal is None:
            raise KeyError(f"unknown proposal {proposal_id!r}")
        result = vault.remember(
            proposal.text,
            proposal.kind,
            origin=proposal.origin,
            source={**proposal.source, "proposal_id": proposal.id},
        )
        self.reject(proposal_id)
        return result

    def reject(self, proposal_id: str) -> bool:
        proposals = self._read()
        kept = [p for p in proposals if p.id != proposal_id]
        if len(kept) == len(proposals):
            return False
        self._write(kept)
        return True
