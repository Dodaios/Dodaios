"""REST API for the doc section of the desktop UI.

Endpoints:
- ``GET /api/docs``                List with frontmatter metadata (no body).
- ``GET /api/docs/grouped``        Grouped by Diataxis quadrant — directly
                                   usable for the sidebar tree view.
- ``GET /api/docs/search``         FTS5 full-text search with BM25 rank + snippet.
- ``GET /api/docs/asset/{slug}/{path}`` Images/static files relative to a guide.
- ``GET /api/docs/{slug}``         Full body + frontmatter.
- ``POST /api/docs/reload``        Forces re-indexing (dev helper).

The router expects a ``DocRegistry`` on ``app.state.doc_registry`` —
``WebServer._setup_doc_registry()`` sets it at startup.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from dodaios.core.paths import repo_root
from dodaios.docs.registry import DocRegistry
from dodaios.docs.schema import Doc, DocDiataxis, DocStatus

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/docs", tags=["docs"])


# ----------------------------------------------------------------------
# Dependencies
# ----------------------------------------------------------------------


def _require_registry(request: Request) -> DocRegistry:
    reg = getattr(request.app.state, "doc_registry", None)
    if reg is None:
        raise HTTPException(status_code=503, detail="DocRegistry not available")
    return reg


async def _ready_registry(request: Request) -> DocRegistry:
    """Return a populated registry, loading it on demand when necessary."""
    reg = _require_registry(request)
    await reg.ensure_loaded()
    return reg


# ----------------------------------------------------------------------
# Serialization
# ----------------------------------------------------------------------


def _frontmatter_dump(doc: Doc) -> dict[str, Any]:
    """Pydantic ``model_dump`` with ISO date strings (instead of datetime)."""
    fm = doc.frontmatter
    return {
        "title": fm.title,
        "slug": fm.slug,
        "diataxis": fm.diataxis.value,
        "status": fm.status.value,
        "owner": fm.owner,
        "last_reviewed": fm.last_reviewed.isoformat() if fm.last_reviewed else None,
        "phase": fm.phase,
        "audience": fm.audience,
        "summary": fm.summary,
        "section": fm.section,
        "section_order": fm.section_order,
        "order": fm.order,
        "tags": list(fm.tags),
        "related": list(fm.related),
        "deprecates": fm.deprecates,
        "deprecated_by": fm.deprecated_by,
        "next_review_due": fm.next_review_due.isoformat() if fm.next_review_due else None,
        "version_min": fm.version_min,
    }


_DOC_SUMMARY_CACHE: dict[tuple[int, str, Path], dict[str, Any]] = {}
_REPO_ROOT_MEMO: tuple[int, Path] | None = None


def _cached_repo_root() -> Path:
    global _REPO_ROOT_MEMO
    fn_id = id(repo_root)
    if _REPO_ROOT_MEMO is not None and _REPO_ROOT_MEMO[0] == fn_id:
        return _REPO_ROOT_MEMO[1]
    root = repo_root()
    _REPO_ROOT_MEMO = (fn_id, root)
    return root


def _doc_to_summary(doc: Doc, *, root: Path | None = None) -> dict[str, Any]:
    """Lean representation for ``GET /api/docs`` — cached per Doc revision."""
    root_path = root if root is not None else _cached_repo_root()
    key = (id(doc), doc.body_hash, root_path)
    cached = _DOC_SUMMARY_CACHE.get(key)
    if cached is not None:
        return dict(cached)
    out = {
        **_frontmatter_dump(doc),
        "path": _safe_display_path(doc.path, root=root_path),
        "body_hash": doc.body_hash,
        "error": _safe_doc_error(doc.error),
        "heading_count": len(doc.headings),
    }
    if len(_DOC_SUMMARY_CACHE) >= 512:
        _DOC_SUMMARY_CACHE.clear()
    _DOC_SUMMARY_CACHE[key] = out
    return dict(out)


_DISPLAY_PATH_CACHE: dict[tuple[Path, Path], str] = {}
_RESOLVED_ROOT_CACHE: dict[Path, Path] = {}


def _safe_display_path(path: Path, *, root: Path | None = None) -> str:
    """Return a useful path without exposing a local user directory (cached)."""
    root_raw = root if root is not None else _cached_repo_root()
    key = (path, root_raw)
    cached = _DISPLAY_PATH_CACHE.get(key)
    if cached is not None:
        return cached
    root_resolved = _RESOLVED_ROOT_CACHE.get(root_raw)
    if root_resolved is None:
        root_resolved = root_raw.resolve()
        if len(_RESOLVED_ROOT_CACHE) >= 16:
            _RESOLVED_ROOT_CACHE.clear()
        _RESOLVED_ROOT_CACHE[root_raw] = root_resolved
    resolved = path.resolve()
    try:
        display = resolved.relative_to(root_resolved).as_posix()
    except ValueError:
        display = path.name
    if len(_DISPLAY_PATH_CACHE) >= 512:
        _DISPLAY_PATH_CACHE.clear()
    _DISPLAY_PATH_CACHE[key] = display
    return display


def _safe_doc_error(error: str | None) -> str | None:
    """Expose an actionable category without leaking a local path or content."""
    if error is None:
        return None
    category = error.partition(":")[0].strip().lower()
    if category in {
        "read failed",
        "frontmatter parse failed",
        "frontmatter schema invalid",
        "hard failure",
    }:
        return category
    return "indexing failed"


def _doc_to_nav_summary(doc: Doc) -> dict[str, Any]:
    """Compact sidebar payload used by the desktop Docs view."""
    fm = doc.frontmatter
    return {
        "title": fm.title,
        "slug": fm.slug,
        "diataxis": fm.diataxis.value,
        "summary": fm.summary,
        "section": fm.section,
        "section_order": fm.section_order,
        "order": fm.order,
        "tags": list(fm.tags),
        "related": list(fm.related),
    }


def _doc_to_detail(doc: Doc) -> dict[str, Any]:
    """Full payload for ``GET /api/docs/{slug}``."""
    out = _doc_to_summary(doc)
    out["body"] = doc.body
    out["headings"] = [{"level": lv, "text": txt, "slug": sl} for lv, txt, sl in doc.headings]
    return out


# ----------------------------------------------------------------------
# List + Filter
# ----------------------------------------------------------------------


@router.get("")
async def list_docs(
    request: Request,
    diataxis: DocDiataxis | None = None,
    status: DocStatus | None = None,
    phase: str | None = None,
    tags: list[str] = Query(default_factory=list),  # noqa: B008
) -> list[dict[str, Any]]:
    reg = await _ready_registry(request)
    docs = reg.filter(
        diataxis=diataxis,
        status=status,
        phase=phase,
        tags=tags or None,
    )
    docs.sort(key=lambda d: (d.frontmatter.diataxis.value, d.frontmatter.title.lower()))
    return [_doc_to_summary(d) for d in docs]


@router.get("/grouped")
async def grouped_docs(
    request: Request,
    compact: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """Grouped by Diataxis — sidebar tree template.

    Order: tutorial -> howto -> explanation -> reference ->
    troubleshooting -> adr -> unclassified.
    """
    reg = await _ready_registry(request)
    raw = reg.grouped_by_diataxis()
    order = [
        DocDiataxis.TUTORIAL,
        DocDiataxis.HOWTO,
        DocDiataxis.EXPLANATION,
        DocDiataxis.REFERENCE,
        DocDiataxis.TROUBLESHOOTING,
        DocDiataxis.ADR,
        DocDiataxis.UNCLASSIFIED,
    ]
    serializer = _doc_to_nav_summary if compact else _doc_to_summary
    return {
        key.value: [serializer(d) for d in raw.get(key, [])]
        for key in order
        if key in raw and raw[key]
    }


# ----------------------------------------------------------------------
# Search
# ----------------------------------------------------------------------


@router.get("/search")
async def search_docs(
    request: Request,
    q: str,
    diataxis: DocDiataxis | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 100")
    reg = await _ready_registry(request)
    results = reg.search_query(q, diataxis=diataxis, limit=limit)
    payload: list[dict[str, Any]] = []
    for result in results:
        doc = reg.get(result.slug)
        payload.append(
            {
                "slug": result.slug,
                "title": result.title,
                "diataxis": result.diataxis,
                "phase": result.phase,
                "summary": doc.frontmatter.summary if doc else "",
                "section": doc.frontmatter.section if doc else "Other",
                "snippet": result.snippet,
                "score": result.score,
            }
        )
    return payload


# ----------------------------------------------------------------------
# Asset (images relative to the doc path)
# ----------------------------------------------------------------------


@router.get("/asset/{slug}/{asset_path:path}")
async def get_asset(request: Request, slug: str, asset_path: str) -> FileResponse:
    """Returns a sibling file (image, diagram) relative to the doc path.

    Path-traversal protection: the resolved asset must live under the
    ``parent`` of the doc file. Otherwise 400.
    """
    reg = await _ready_registry(request)
    doc = reg.get(slug)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Doc '{slug}' not found")

    # Refused before anything looks the name up: a rooted name or ``\\host\share``
    # would make Windows contact that host with the person's login.
    if asset_path.startswith("/") or any(c in asset_path for c in "\\:\0"):
        raise HTTPException(status_code=400, detail="path traversal not allowed")
    base = doc.path.parent.resolve()
    target = (base / asset_path).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="path traversal not allowed",
        ) from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="asset does not exist")
    # Served from the app's own origin: an HTML or SVG sibling opened in a tab
    # would otherwise run its script with the app's session. ``sandbox`` gives
    # it an opaque origin, ``nosniff`` stops a browser re-typing a misnamed file.
    return FileResponse(
        target,
        headers={
            "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ----------------------------------------------------------------------
# Detail (must go last — otherwise ``/{slug}`` swallows the other routes)
# ----------------------------------------------------------------------


@router.get("/{slug}")
async def get_doc(request: Request, slug: str) -> dict[str, Any]:
    reg = await _ready_registry(request)
    doc = reg.get(slug)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Doc '{slug}' not found")
    return _doc_to_detail(doc)


# ----------------------------------------------------------------------
# Edit-this-page — opens the .md in the Windows default editor
# ----------------------------------------------------------------------


@router.post("/{slug}/open")
async def open_doc_in_editor(request: Request, slug: str) -> dict[str, Any]:
    """Opens the Markdown file in the OS default editor.

    Cross-platform via ``dodaios.platform.open_path.open_file`` (Windows
    ``os.startfile``, macOS ``open``, Linux ``xdg-open``). We do NOT launch
    elevated — that path is read+write for the user-owner already; the user
    already has write access to the doc repo anyway.

    Caution: on some systems Notepad is configured with BOM-save
    behavior; re-saving can mangle the frontmatter. The
    ``dodaios-doc-author`` skill remains the preferred authoring path.
    """
    from dodaios.platform import open_path

    reg = await _ready_registry(request)
    doc = reg.get(slug)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Doc '{slug}' not found")

    target = doc.path.resolve()
    if not target.is_file():
        raise HTTPException(status_code=404, detail="file no longer exists")

    opened = open_path.open_file(target)
    if not opened:
        raise HTTPException(status_code=500, detail="editor start failed")
    return {"path": _safe_display_path(target), "opened": True}


# ----------------------------------------------------------------------
# Reload (dev helper)
# ----------------------------------------------------------------------


@router.post("/reload")
async def reload_docs(request: Request) -> dict[str, Any]:
    reg = _require_registry(request)
    await reg.reload()
    return {"total": len(reg.list())}
