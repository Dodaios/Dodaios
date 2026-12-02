"""REST endpoints for importing skills from other CLIs and syncing Dodaios skills out.

Mounted on ``/api/skills`` ahead of ``skills_routes`` so static subpaths
(``/cli-sources``, ``/import-from-clis``, ``/sync-targets``, ``/sync-to-clis``)
resolve before the ``/{name}`` detail route.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.skills.cli_sync import (
    discover_skill_sources,
    discover_sync_targets,
    import_skills_from_clis_coded,
    sync_skills_to_clis_coded,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/skills", tags=["skills"])


def _registry(request: Request) -> Any:
    reg = getattr(request.app.state, "skill_registry", None)
    if reg is None:
        raise HTTPException(status_code=503, detail="SkillRegistry not available")
    return reg


class ImportCliSkillsPayload(BaseModel):
    sources: list[str] | None = Field(default=None, max_length=32)


class SyncCliSkillsPayload(BaseModel):
    targets: list[str] | None = Field(default=None, max_length=32)
    include_builtin: bool = False


@router.get("/cli-sources", openapi_extra={"x-jarvis-readonly": True})
async def list_skill_cli_sources(request: Request) -> dict[str, Any]:
    """List installed CLI skill directories with discoverable external skills."""
    reg = _registry(request)
    existing = {skill.name for skill in reg.list_all()}
    reports = await asyncio.to_thread(discover_skill_sources, existing)
    return {"sources": [report.to_dict() for report in reports]}


@router.post("/import-from-clis")
async def import_skills_from_clis(
    request: Request,
    payload: ImportCliSkillsPayload | None = None,
) -> dict[str, Any]:
    """Import skills from other installed CLI skill folders into Dodaios."""
    reg = _registry(request)
    existing = {skill.name for skill in reg.list_all()}
    selected = payload.sources if payload is not None else None
    (
        count,
        added,
        skipped,
        drafted,
        sources_used,
        note,
        note_code,
        note_params,
    ) = await asyncio.to_thread(import_skills_from_clis_coded, selected, existing)

    if count > 0:
        try:
            await reg.reload()
        except (OSError, RuntimeError, ValueError) as exc:
            log.warning("skill cli import: registry reload failed: %s", exc)

    return {
        "ok": True,
        "count": count,
        "added": added,
        "skipped": skipped,
        "drafted": drafted,
        "sources_used": sources_used,
        "note": note,
        "note_code": note_code,
        "note_params": note_params,
    }


@router.get("/sync-targets", openapi_extra={"x-jarvis-readonly": True})
async def list_skill_sync_targets() -> dict[str, Any]:
    """List CLI skill directories eligible for optional Dodaios skill mirroring."""
    reports = await asyncio.to_thread(discover_sync_targets)
    return {"targets": [report.to_dict() for report in reports]}


@router.post("/sync-to-clis")
async def sync_skills_to_clis(
    request: Request,
    payload: SyncCliSkillsPayload | None = None,
) -> dict[str, Any]:
    """Mirror Dodaios' runnable skills to selected CLI skill directories."""
    reg = _registry(request)
    skills = list(reg.list_all())
    targets = payload.targets if payload is not None else None
    include_builtin = payload.include_builtin if payload is not None else False
    (
        synced,
        removed,
        skipped_manual,
        targets_used,
        note,
        note_code,
        note_params,
    ) = await asyncio.to_thread(
        sync_skills_to_clis_coded,
        targets,
        skills,
        include_builtin=include_builtin,
    )

    return {
        "ok": True,
        "synced": synced,
        "removed": removed,
        "skipped_manual": skipped_manual,
        "targets_used": targets_used,
        "note": note,
        "note_code": note_code,
        "note_params": note_params,
    }


def mount_skills_routers(app: Any) -> None:
    """Mount CLI skill sync routes ahead of ``/api/skills/{name}``."""
    from .skills_routes import router as skills_router

    app.include_router(router)
    app.include_router(skills_router)


__all__ = ["mount_skills_routers", "router"]
