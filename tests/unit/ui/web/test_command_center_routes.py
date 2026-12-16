"""Route tests for ``dodaios.ui.web.command_center_routes`` (Lote 14.1/14.2)."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.companies.store import CompanyStore
from dodaios.memory.proposals import ProposalStore
from dodaios.ui.web import command_center_routes


@dataclass
class _StubMem:
    id: str
    text: str
    kind: str = "project"
    scope: str = "global"
    recorded_at: str = "2026-12-14T10:00:00Z"
    content_hash: str = "hash1"


@dataclass
class _StubVault:
    items: list[_StubMem] = field(default_factory=list)

    def remember(self, text: str, kind: str = "project", **kwargs: Any) -> Any:
        mem = _StubMem(id="mem-1", text=text, kind=kind)
        self.items.append(mem)
        return type("_R", (), {"action": "added", "memory": mem})()

    def list(self, **kwargs: Any) -> list[_StubMem]:
        return list(self.items)

    def get(self, memory_id: str) -> _StubMem | None:
        return next((m for m in self.items if m.id == memory_id), None)


def _make_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, profile: str = "work"
) -> TestClient:
    vault = _StubVault()
    monkeypatch.setattr("dodaios.memory.vault.runtime.active", lambda: vault)
    monkeypatch.setattr("dodaios.memory.vault.runtime.changed", lambda: None)

    app = FastAPI()
    app.state.config = {"product": {"profile": profile}}
    app.state.company_store = CompanyStore(root=tmp_path / "companies")
    app.state.proposal_store = ProposalStore(path=tmp_path / "proposals.json")
    app.include_router(command_center_routes.router)
    app.include_router(command_center_routes.companies_router)
    return TestClient(app)


def test_command_center_intake_proposals_and_companies_crud(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _make_app(tmp_path, monkeypatch, profile="work")

    brief = client.get("/api/command-center/briefing")
    assert brief.status_code == 200
    assert brief.json()["entries"] == []

    intake = client.post(
        "/api/command-center/intake",
        json={"title": "Mobile Sync", "idea": "Sync notes offline", "tags": ["mobile"]},
    )
    assert intake.status_code == 200
    assert intake.json()["memory_id"] == "mem-1"
    assert "Mobile Sync" in intake.json()["composer_text"]

    # Seed a proposal directly and approve it via HTTP
    prop = client.app.state.proposal_store.propose("Remember ACME preference for Python 3.12")
    listed = client.get("/api/command-center/proposals")
    assert listed.status_code == 200
    assert len(listed.json()["proposals"]) == 1

    approved = client.post(f"/api/command-center/proposals/{prop.id}/approve")
    assert approved.status_code == 200
    assert approved.json()["action"] == "added"
    assert client.get("/api/command-center/proposals").json()["proposals"] == []

    # Companies CRUD + file vault roundtrip
    created = client.post("/api/companies", json={"name": "ACME", "notes": "Client A"})
    assert created.status_code == 200
    cid = created.json()["id"]

    payload_b64 = base64.b64encode(b"hello vault").decode("ascii")
    uploaded = client.post(
        f"/api/companies/{cid}/files",
        json={"name": "readme.txt", "data_b64": payload_b64},
    )
    assert uploaded.status_code == 200

    content = client.get(f"/api/companies/{cid}/files/content", params={"name": "readme.txt"})
    assert content.status_code == 200
    assert base64.b64decode(content.json()["data_b64"]) == b"hello vault"

    assert client.delete(f"/api/companies/{cid}").status_code == 200


def test_consumer_profile_gates_command_center_and_companies_with_404(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _make_app(tmp_path, monkeypatch, profile="consumer")
    assert client.get("/api/command-center/briefing").status_code == 404
    assert client.get("/api/companies").status_code == 404
