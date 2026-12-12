"""Permission-mode helpers backing ``/api/settings/approval-modes``."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel


class ApprovalModesBody(BaseModel):
    app_mode: Literal["bypass", "ask"] | None = None
    agent_mode: Literal["bypass", "ask", "always_ask"] | None = None
    confirm_reversibles: bool | None = None


def permission_modes_payload(cfg: object) -> dict[str, object]:
    """Serialize live ``[safety]`` permission modes for Settings -> General."""
    safety = getattr(cfg, "safety", None)
    tiers = list(getattr(safety, "always_confirm_tiers", ("ask",)) or ("ask",))
    return {
        "app_mode": str(getattr(safety, "approval_mode", "bypass") or "bypass"),
        "agent_mode": str(getattr(safety, "agent_approval_mode", "bypass") or "bypass"),
        "confirm_reversibles": "monitor" in tiers,
    }


def apply_approval_modes_in_memory(safety: Any, body: ApprovalModesBody) -> None:
    """Mutate the shared in-memory ``safety`` object so the next call honors the update."""
    if body.app_mode is not None:
        safety.approval_mode = body.app_mode
    if body.agent_mode is not None:
        safety.agent_approval_mode = body.agent_mode
    if body.confirm_reversibles is not None:
        current = [
            str(tier)
            for tier in (getattr(safety, "always_confirm_tiers", None) or ["ask"])
            if str(tier) != "monitor"
        ]
        if "ask" not in current:
            current.append("ask")
        if body.confirm_reversibles:
            current.insert(0, "monitor")
        safety.always_confirm_tiers = current
