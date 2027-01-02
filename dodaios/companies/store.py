"""Multi-company workspaces: company records plus a persistent file vault.

Each company is a small record (name, notes, tags) in ``companies.json``;
its files live under ``<root>/<company-id>/files/`` so a company workspace
survives restarts and travels with the install's user-data folder. All
writes are atomic (temp file + replace) and file names are sanitised — a
company id or file name can never escape its directory.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dodaios.core.paths import user_data_dir

_INDEX = "companies.json"
_MAX_FILE_BYTES = 20 * 1024 * 1024
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
log = logging.getLogger(__name__)


def _safe_name(name: str) -> str:
    """A file name that cannot contain a separator or a traversal."""
    cleaned = _UNSAFE.sub("-", name.strip()).strip(".- ")
    return cleaned[:120] or "file"


def _slug(name: str) -> str:
    return _safe_name(name).lower()[:60] or "company"


@dataclass(slots=True)
class Company:
    id: str
    name: str
    slug: str
    notes: str = ""
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "slug": self.slug,
            "notes": self.notes,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Company:
        return cls(
            id=str(data["id"]),
            name=str(data.get("name") or data["id"]),
            slug=str(data.get("slug") or _slug(str(data.get("name") or data["id"]))),
            notes=str(data.get("notes") or ""),
            created_at=float(data.get("created_at") or 0.0),
        )


class CompanyStore:
    """JSON index + per-company file directories under one root."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or (user_data_dir() / "companies")
        self._index_path = self.root / _INDEX

    # ------------------------------------------------------------- records

    def _read(self) -> list[Company]:
        try:
            data = json.loads(self._index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.debug("companies._read ignored unreadable index %s: %s", self._index_path, exc)
            return []
        rows = data.get("companies") if isinstance(data, dict) else data
        return [Company.from_dict(r) for r in rows or () if isinstance(r, dict)]

    def _write(self, companies: list[Company]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"companies": [c.to_dict() for c in companies]}, ensure_ascii=False
        )
        fd, tmp = tempfile.mkstemp(prefix=".companies-", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp, self._index_path)
        except BaseException:  # broad-except: cleanup runs on any failure, then re-raises
            try:
                os.unlink(tmp)
            except OSError as exc:
                log.debug("companies._write cleanup failed for %s: %s", tmp, exc)
            raise

    def list(self) -> list[Company]:
        return sorted(self._read(), key=lambda c: c.name.casefold())

    def get(self, company_id: str) -> Company | None:
        for company in self._read():
            if company.id == company_id:
                return company
        return None

    def create(self, name: str, *, notes: str = "") -> Company:
        name = " ".join(name.split())[:200]
        if not name:
            raise ValueError("a company needs a name")
        companies = self._read()
        slug = _slug(name)
        used = {c.slug for c in companies}
        base, n = slug, 2
        while slug in used:
            slug = f"{base}-{n}"
            n += 1
        company = Company(
            id=uuid.uuid4().hex[:12],
            name=name,
            slug=slug,
            notes=notes.strip()[:4000],
        )
        companies.append(company)
        self._write(companies)
        (self._files_dir(company.id)).mkdir(parents=True, exist_ok=True)
        return company

    def update(
        self,
        company_id: str,
        *,
        name: str | None = None,
        notes: str | None = None,
    ) -> Company | None:
        companies = self._read()
        for i, company in enumerate(companies):
            if company.id != company_id:
                continue
            if name is not None:
                company.name = " ".join(name.split())[:200] or company.name
            if notes is not None:
                company.notes = notes.strip()[:4000]
            companies[i] = company
            self._write(companies)
            return company
        return None

    def delete(self, company_id: str) -> bool:
        """Remove the record; the file vault stays on disk for recovery."""
        companies = [c for c in self._read() if c.id != company_id]
        before = len(self._read())
        if len(companies) == before:
            return False
        self._write(companies)
        return True

    # ------------------------------------------------------------ file vault

    def _company_dir(self, company_id: str) -> Path:
        company = self.get(company_id)
        if company is None:
            raise KeyError(f"unknown company {company_id!r}")
        return self.root / company.id

    def _files_dir(self, company_id: str) -> Path:
        return self._company_dir(company_id) / "files"

    def _resolve(self, company_id: str, name: str) -> Path:
        target = (self._files_dir(company_id) / _safe_name(name)).resolve()
        base = self._files_dir(company_id).resolve()
        if base not in target.parents and target != base:
            raise ValueError("file name escapes the company vault")
        return target

    def save_file(self, company_id: str, name: str, data: bytes) -> dict[str, Any]:
        if len(data) > _MAX_FILE_BYTES:
            raise ValueError("file exceeds the 20 MB company vault limit")
        target = self._resolve(company_id, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return {"name": target.name, "bytes": len(data)}

    def list_files(self, company_id: str) -> list[dict[str, Any]]:
        folder = self._files_dir(company_id)
        if not folder.is_dir():
            return []
        return [
            {"name": p.name, "bytes": p.stat().st_size}
            for p in sorted(folder.iterdir(), key=lambda p: p.name.casefold())
            if p.is_file()
        ]

    def read_file(self, company_id: str, name: str) -> bytes:
        return self._resolve(company_id, name).read_bytes()

    def delete_file(self, company_id: str, name: str) -> bool:
        target = self._resolve(company_id, name)
        if not target.is_file():
            return False
        target.unlink()
        return True
