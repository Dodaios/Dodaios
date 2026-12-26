"""Cross-provider automatic failover configuration fields for ``[agentic_ide]``."""

from __future__ import annotations

import logging

from pydantic import BaseModel, Field, field_validator

log = logging.getLogger(__name__)


class ProviderFailoverConfigMixin(BaseModel):
    """Mixin adding ``provider_failover*`` fields to :class:`AgenticIdeConfig`."""

    provider_failover: bool = Field(
        default=False,
        description=(
            "Automatically switch a coding thread to another signed-in subscription "
            "provider via context handover when its current provider reaches its "
            "usage threshold or hits a usage limit."
        ),
    )

    provider_failover_order: list[str] = Field(
        default_factory=list,
        description=(
            "Preferred cross-provider failover order of coding-agent platforms or "
            "runners (e.g. ['claude', 'codex']). Empty derives the order from "
            "signed-in subscription platforms."
        ),
    )

    provider_failover_thresholds: dict[str, float] = Field(
        default_factory=dict,
        description=(
            "Per-provider usage threshold in percent (50-100) at which coding threads "
            "switch away preemptively to preserve reserve budget (e.g. {'codex': 90})."
        ),
    )

    provider_failover_weekly_thresholds: dict[str, float] = Field(
        default_factory=dict,
        description=(
            "Optional per-provider 7-day weekly window threshold in percent (50-100), "
            "allowing tighter reserve protection on weekly quotas than on 5h windows."
        ),
    )

    provider_failover_return_policy: str = Field(
        default="stay",
        description=(
            "Whether a thread stays on its fallback provider ('stay') or returns to "
            "its original provider on the next clean turn after quota reset "
            "('return_on_reset')."
        ),
    )

    provider_failover_wait_if_reset_under_s: int = Field(
        default=180,
        ge=0,
        le=1800,
        description=(
            "When a provider hits a usage limit and resets within this many seconds, "
            "wait briefly and resume natively instead of paying a cross-provider "
            "context handover. 0 disables waiting."
        ),
    )

    @field_validator("provider_failover_order", mode="before")
    @classmethod
    def _usable_failover_order(cls, value: object) -> list[str]:
        if isinstance(value, str):
            value = value.split(",")
        if not isinstance(value, list | tuple):
            return []
        seen: set[str] = set()
        out: list[str] = []
        for item in value:
            key = str(item or "").strip().lower()
            if key and key not in seen:
                seen.add(key)
                out.append(key)
        return out

    @field_validator(
        "provider_failover_thresholds",
        "provider_failover_weekly_thresholds",
        mode="before",
    )
    @classmethod
    def _usable_failover_thresholds(cls, value: object) -> dict[str, float]:
        if not isinstance(value, dict):
            return {}
        out: dict[str, float] = {}
        for key, raw in value.items():
            name = str(key or "").strip().lower()
            if not name:
                continue
            try:
                num = float(raw)
            except (TypeError, ValueError):
                log.debug("provider_failover_config: skipping non-numeric threshold for %s", name)
                continue
            if num != num:  # NaN
                continue
            out[name] = max(50.0, min(100.0, num))
        return out

    @field_validator("provider_failover_return_policy", mode="before")
    @classmethod
    def _usable_return_policy(cls, value: object) -> str:
        text = str(value or "").strip().lower()
        return text if text in {"stay", "return_on_reset"} else "stay"
