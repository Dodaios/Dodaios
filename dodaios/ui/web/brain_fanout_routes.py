"""REST route for multi-engine fan-out (``POST /api/brain/fanout``).

Protected by Dodaios's global :class:`SurfaceSecurity` ASGI boundary. Enforces
strict input bounds (2-4 engines, bounded prompt length and timeout) and passes
through the ``local_only`` privacy gate.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.brain.fanout import (
    DEFAULT_TIMEOUT_S,
    MAX_ENGINES,
    MAX_PROMPT_CHARS,
    MAX_TIMEOUT_S,
    MIN_ENGINES,
    MIN_TIMEOUT_S,
    FanOutTarget,
    run_fanout,
)

router = APIRouter(prefix="/api/brain", tags=["brain"])


class FanOutTargetBody(BaseModel):
    provider: str = Field(..., min_length=1, max_length=100)
    model: str | None = Field(default=None, max_length=200)
    label: str = Field(default="", max_length=120)


class FanOutRequestBody(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=MAX_PROMPT_CHARS)
    targets: list[FanOutTargetBody] = Field(..., min_length=MIN_ENGINES, max_length=MAX_ENGINES)
    local_only: bool = False
    timeout_s: float = Field(default=DEFAULT_TIMEOUT_S, ge=MIN_TIMEOUT_S, le=MAX_TIMEOUT_S)
    synthesize: bool = True


@router.post("/fanout")
async def post_brain_fanout(body: FanOutRequestBody, request: Request) -> dict[str, Any]:
    """Query 2-4 engines concurrently and return per-engine answers plus summary."""
    targets = [
        FanOutTarget(provider=item.provider, model=item.model, label=item.label)
        for item in body.targets
    ]
    cfg = getattr(request.app.state, "config", None)
    brain_manager = getattr(request.app.state, "brain_manager", None)
    engine_caller = getattr(request.app.state, "fanout_engine_caller", None)
    try:
        result = await run_fanout(
            body.prompt,
            targets,
            local_only=body.local_only,
            timeout_s=body.timeout_s,
            synthesize=body.synthesize,
            config=cfg,
            brain_manager=brain_manager,
            engine_caller=engine_caller,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result.to_dict()


__all__ = ["FanOutRequestBody", "FanOutTargetBody", "post_brain_fanout", "router"]
