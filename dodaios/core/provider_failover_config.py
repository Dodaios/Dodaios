"""Cross-provider automatic failover configuration fields for ``[agentic_ide]``."""

from __future__ import annotations

import logging
from pathlib import Path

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


def set_agentic_ide_provider_failover(
    *,
    enabled: bool | None = None,
    order: list[str] | None = None,
    thresholds: dict[str, float] | None = None,
    weekly_thresholds: dict[str, float] | None = None,
    return_policy: str | None = None,
    wait_if_reset_under_s: int | None = None,
    path: Path | None = None,
) -> None:
    """Persist ``[agentic_ide] provider_failover*`` settings atomically."""
    from dodaios.core.config_writer import DEFAULT_CONFIG_FILE, _patch_table  # noqa: PLC0415

    path = path or DEFAULT_CONFIG_FILE
    if enabled is not None:
        _patch_table(path, "agentic_ide", "provider_failover", bool(enabled))
    if order is not None:
        clean_order = [str(item).strip().lower() for item in order if str(item).strip()]
        _patch_table(path, "agentic_ide", "provider_failover_order", clean_order)
    if thresholds is not None:
        clean_t = {
            str(k).strip().lower(): max(50.0, min(100.0, float(v)))
            for k, v in thresholds.items()
            if str(k).strip()
        }
        _patch_table(path, "agentic_ide", "provider_failover_thresholds", clean_t)
    if weekly_thresholds is not None:
        clean_w = {
            str(k).strip().lower(): max(50.0, min(100.0, float(v)))
            for k, v in weekly_thresholds.items()
            if str(k).strip()
        }
        _patch_table(path, "agentic_ide", "provider_failover_weekly_thresholds", clean_w)
    if return_policy is not None:
        policy = str(return_policy).strip().lower()
        if policy in {"stay", "return_on_reset"}:
            _patch_table(path, "agentic_ide", "provider_failover_return_policy", policy)
    if wait_if_reset_under_s is not None:
        clamped = max(0, min(1800, int(wait_if_reset_under_s)))
        _patch_table(path, "agentic_ide", "provider_failover_wait_if_reset_under_s", clamped)
