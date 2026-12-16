"""Read-only Home Assistant entity listing for the dashboard."""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query

from dodaios.core.protocols import ExecutionContext

if TYPE_CHECKING:
    from dodaios.plugins.tool.home_assistant_rest import HomeAssistantRestTool

router = APIRouter(prefix="/api/marketplace", tags=["home-assistant"])


@lru_cache(maxsize=1)
def _home_assistant_tool() -> HomeAssistantRestTool:
    from dodaios.plugins.tool.home_assistant_rest import HomeAssistantRestTool

    return HomeAssistantRestTool()


@router.get("/plugins/home_assistant/entities")
async def home_assistant_entities(
    domain_filter: str | None = Query(
        default=None, min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$"
    ),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    args: dict[str, Any] = {"action": "list_entities", "offset": offset}
    if domain_filter is not None:
        args["domain_filter"] = domain_filter
    context = ExecutionContext(
        trace_id=uuid4(),
        user_utterance="read smart home entities",
        config={},
        memory_read=None,
    )
    result = await _home_assistant_tool().execute(args, context)
    if not result.success:
        raise HTTPException(
            status_code=503,
            detail=result.error or "Home Assistant request failed.",
        )
    output = result.output
    if (
        not isinstance(output, dict)
        or not isinstance(output.get("entities"), list)
        or type(output.get("total")) is not int
        or type(output.get("returned")) is not int
        or output["total"] < 0
        or output["returned"] != len(output["entities"])
    ):
        raise HTTPException(status_code=502, detail="Home Assistant returned invalid entity data.")
    return {
        "success": True,
        "entities": output["entities"],
        "total": output["total"],
        "returned": output["returned"],
    }
