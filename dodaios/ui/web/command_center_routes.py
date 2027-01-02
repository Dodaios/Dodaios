"""Command Center + company workspaces REST API (Lote 14.1/14.2).

* ``GET  /api/command-center/briefing``     WorkLedger snapshot + daily brief.
* ``POST /api/command-center/intake``       idea -> normalized project brief
  saved in the memory vault; returns the composer text to continue it.
* ``GET  /api/command-center/proposals``    staged memory proposals.
* ``POST /api/command-center/proposals/{id}/approve|reject``
* ``POST /api/command-center/obsidian/export|import``  vault <-> Obsidian folder.
* ``GET|POST|PUT|DELETE /api/companies[...]``  company records + file vault.

The Command Center and company routes answer 404 under the ``consumer``
product profile — the assistant itself keeps working.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.companies.store import CompanyStore
from dodaios.core import product_profile
from dodaios.memory.obsidian_sync import export_to_obsidian, import_from_obsidian
from dodaios.memory.proposals import ProposalStore
from dodaios.ops.work_ledger import WorkLedger

router = APIRouter(prefix="/api/command-center", tags=["command-center"])
companies_router = APIRouter(prefix="/api/companies", tags=["companies"])
log = logging.getLogger(__name__)

_MAX_IDEA = 8000
_MAX_FILE_B64 = 30 * 1024 * 1024


def _work_gate(request: Request) -> None:
    config = getattr(request.app.state, "config", None)
    if not product_profile.work_surfaces_enabled(config):
        raise HTTPException(status_code=404, detail="not found")


def _vault() -> Any:
    from dodaios.memory.vault.runtime import active

    vault = active()
    if vault is None:
        raise HTTPException(status_code=503, detail="memory vault is not running")
    return vault


def _changed() -> None:
    from dodaios.memory.vault.runtime import changed

    changed()


def _company_store(request: Request) -> CompanyStore:
    store = getattr(request.app.state, "company_store", None)
    return store if store is not None else CompanyStore()


def _proposals(request: Request) -> ProposalStore:
    store = getattr(request.app.state, "proposal_store", None)
    if store is not None:
        return store
    config = getattr(request.app.state, "config", None)
    try:
        from dodaios.memory.vault.runtime import vault_path

        path = Path(vault_path(config)).parent / "memory-proposals.json"
    except Exception as exc:  # noqa: BLE001 # broad-except: staging still works at the default path
        log.debug("command_center._proposals path fallback: %s", exc)
        path = None
    return ProposalStore(path=path)


# ------------------------------------------------------------- briefing


async def _mission_rows(request: Request) -> list[dict[str, Any]]:
    manager = getattr(request.app.state, "mission_manager", None)
    store = getattr(manager, "store", lambda: None)() if manager is not None else None
    if store is None:
        return []
    try:
        missions = await store.list_missions(limit=50)
    except Exception as exc:  # noqa: BLE001 # broad-except: the ledger must survive a half-boot
        log.debug("command_center._mission_rows unavailable: %s", exc)
        return []
    return [
        {
            "id": m.get("id"),
            "title": m.get("prompt"),
            "state": m.get("state"),
            "updated_ms": m.get("updated_ms"),
            "kind": "mission",
        }
        for m in missions
    ]


async def _workflow_rows(request: Request) -> list[dict[str, Any]]:
    store = getattr(request.app.state, "workflow_store", None)
    if store is None:
        return []
    try:
        workflows = await store.list_workflows()
    except Exception as exc:  # noqa: BLE001 # broad-except: a half-boot store must not blank the ledger
        log.debug("command_center._workflow_rows unavailable: %s", exc)
        return []
    rows: list[dict[str, Any]] = []
    for wf in workflows or ():
        enabled = bool(wf.get("enabled", True))
        state = "scheduled" if enabled else "paused"
        rows.append(
            {
                "id": wf.get("id") or wf.get("workflow_id"),
                "title": wf.get("name") or wf.get("id") or wf.get("workflow_id"),
                "state": state,
                "kind": "workflow",
                "detail": str(wf.get("schedule") or wf.get("cron") or ""),
                "updated_ms": wf.get("updated_ms") or wf.get("next_run_at_ns") or 0,
            }
        )
    return rows


def _attention_rows(request: Request) -> list[dict[str, Any]]:
    service = getattr(request.app.state, "agent_chat", None)
    approvals = getattr(service, "_approvals", None) or {}
    sessions = getattr(service, "_approval_session", None) or {}
    calls = getattr(service, "_approval_call", None) or {}
    rows: list[dict[str, Any]] = []
    for approval_id in approvals:
        call = calls.get(approval_id)
        name = str(call[0]) if call else "tool"
        rows.append(
            {
                "id": approval_id,
                "title": name,
                "state": "needs_input",
                "kind": "approval",
                "detail": str(sessions.get(approval_id) or ""),
            }
        )
    return rows


async def _ledger(request: Request) -> WorkLedger:
    missions, workflows = await asyncio.gather(_mission_rows(request), _workflow_rows(request))
    return WorkLedger.from_sources(
        missions=lambda: missions,
        workflows=lambda: workflows,
        attention=lambda: _attention_rows(request),
    )


@router.get("/briefing")
async def briefing(request: Request) -> dict[str, Any]:
    _work_gate(request)
    ledger = await _ledger(request)
    entries = [asdict(e) for e in ledger.entries()]
    return {
        "entries": entries,
        "counts": ledger.counts(),
        "briefing": ledger.daily_briefing(),
    }


# --------------------------------------------------------------- intake


class IntakeBody(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    idea: str = Field(min_length=1, max_length=_MAX_IDEA)
    tags: list[str] = Field(default_factory=list, max_length=12)


@router.post("/intake")
def intake(request: Request, body: IntakeBody) -> dict[str, Any]:
    """Idea-to-project: normalize the brief into the vault, return composer text."""
    _work_gate(request)
    vault = _vault()
    title = " ".join(body.title.split())
    idea = " ".join(body.idea.split())
    tags = [t.strip()[:40] for t in body.tags if t.strip()][:12]
    text = f"Project brief — {title}: {idea}" + (
        f" (tags: {', '.join(tags)})" if tags else ""
    )
    result = vault.remember(
        text[:2000],
        "project",
        origin="user",
        entities=tags,
        source={"importer": "command-center", "title": title},
    )
    _changed()
    memory_id = result.memory.id if result.memory is not None else ""
    composer_text = f"Continue the project \"{title}\": {idea}"
    return {
        "memory_id": memory_id,
        "action": result.action,
        "composer_text": composer_text,
    }


# ------------------------------------------------------------ proposals


@router.get("/proposals")
def list_proposals(request: Request) -> dict[str, Any]:
    _work_gate(request)
    return {"proposals": [p.to_dict() for p in _proposals(request).list()]}


@router.post("/proposals/{proposal_id}/approve")
def approve_proposal(request: Request, proposal_id: str) -> dict[str, Any]:
    _work_gate(request)
    try:
        result = _proposals(request).approve(proposal_id, _vault())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="no such proposal") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _changed()
    return {"action": getattr(result, "action", "added")}


@router.post("/proposals/{proposal_id}/reject")
def reject_proposal(request: Request, proposal_id: str) -> dict[str, Any]:
    _work_gate(request)
    if not _proposals(request).reject(proposal_id):
        raise HTTPException(status_code=404, detail="no such proposal")
    return {"ok": True}


# -------------------------------------------------------------- obsidian


class ObsidianBody(BaseModel):
    folder: str = Field(min_length=1, max_length=1000)


def _obsidian_folder(raw: str) -> Path:
    folder = Path(raw).expanduser()
    if not folder.is_absolute():
        raise HTTPException(status_code=422, detail="the Obsidian folder must be an absolute path")
    return folder


@router.post("/obsidian/export")
def obsidian_export(request: Request, body: ObsidianBody) -> dict[str, Any]:
    _work_gate(request)
    try:
        report = export_to_obsidian(_vault(), _obsidian_folder(body.folder))
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"export failed: {exc}") from exc
    return report.to_dict()


@router.post("/obsidian/import")
def obsidian_import(request: Request, body: ObsidianBody) -> dict[str, Any]:
    _work_gate(request)
    store = _proposals(request)

    def _propose(text: str, **kwargs: Any) -> None:
        store.propose(text, **kwargs)

    try:
        report = import_from_obsidian(_obsidian_folder(body.folder), _vault(), _propose)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"import failed: {exc}") from exc
    return report.to_dict()


# -------------------------------------------------------------- companies


def _company_json(company: Any) -> dict[str, Any]:
    return company.to_dict()


@companies_router.get("")
def companies_list(request: Request) -> dict[str, Any]:
    _work_gate(request)
    store = _company_store(request)
    return {"companies": [_company_json(c) for c in store.list()]}


class CompanyBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    notes: str = Field(default="", max_length=4000)


@companies_router.post("")
def companies_create(request: Request, body: CompanyBody) -> dict[str, Any]:
    _work_gate(request)
    try:
        company = _company_store(request).create(body.name, notes=body.notes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _company_json(company)


class CompanyPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=4000)


@companies_router.put("/{company_id}")
def companies_update(request: Request, company_id: str, body: CompanyPatch) -> dict[str, Any]:
    _work_gate(request)
    company = _company_store(request).update(company_id, name=body.name, notes=body.notes)
    if company is None:
        raise HTTPException(status_code=404, detail="no such company")
    return _company_json(company)


@companies_router.delete("/{company_id}")
def companies_delete(request: Request, company_id: str) -> dict[str, Any]:
    _work_gate(request)
    if not _company_store(request).delete(company_id):
        raise HTTPException(status_code=404, detail="no such company")
    return {"ok": True}


@companies_router.get("/{company_id}/files")
def company_files(request: Request, company_id: str) -> dict[str, Any]:
    _work_gate(request)
    try:
        files = _company_store(request).list_files(company_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="no such company") from exc
    return {"files": files}


class CompanyFileBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    data_b64: str = Field(min_length=1, max_length=_MAX_FILE_B64)


@companies_router.post("/{company_id}/files")
def company_file_save(request: Request, company_id: str, body: CompanyFileBody) -> dict[str, Any]:
    _work_gate(request)
    try:
        data = base64.b64decode(body.data_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail="data_b64 is not valid base64") from exc
    try:
        saved = _company_store(request).save_file(company_id, body.name, data)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="no such company") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return saved


@companies_router.get("/{company_id}/files/content")
def company_file_read(request: Request, company_id: str, name: str) -> dict[str, Any]:
    _work_gate(request)
    try:
        data = _company_store(request).read_file(company_id, name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="no such company") from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="no such file") from exc
    return {"name": name, "data_b64": base64.b64encode(data).decode("ascii")}


@companies_router.delete("/{company_id}/files/content")
def company_file_delete(request: Request, company_id: str, name: str) -> dict[str, Any]:
    _work_gate(request)
    try:
        removed = _company_store(request).delete_file(company_id, name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="no such company") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail="no such file")
    return {"ok": True}
