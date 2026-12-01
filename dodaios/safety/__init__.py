"""Lazy public exports for the safety layer.

Keeping the package initializer import-free prevents an import-order cycle:
``approval -> safety.__init__ -> risk_tier -> config -> brain -> dispatcher ->
tool_executor -> risk_tier``. Concrete modules load only when their public name
is requested, while ``from dodaios.safety import ToolExecutor`` remains stable.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dodaios import lazy_attr, lazy_names

__all__ = [
    "ActionBlocked",
    "ApprovalSurface",
    "ApprovalWorkflow",
    "RiskTierEvaluator",
    "TierDecision",
    "ToolExecutor",
    "resolve_approval_surface",
    "VOICE_CONFIRM_SENTINEL",
    "classify_command",
    "stop_holds",
]

if TYPE_CHECKING:
    from dodaios.safety.approval import ApprovalWorkflow
    from dodaios.safety.approval_surface import ApprovalSurface, resolve_approval_surface
    from dodaios.safety.command_impact import classify_command
    from dodaios.safety.risk_tier import ActionBlocked, RiskTierEvaluator, TierDecision
    from dodaios.safety.stop_hold import stop_holds
    from dodaios.safety.tool_executor import VOICE_CONFIRM_SENTINEL, ToolExecutor

_LAZY: dict[str, str] = {
    "ActionBlocked": "risk_tier",
    "ApprovalSurface": "approval_surface",
    "ApprovalWorkflow": "approval",
    "RiskTierEvaluator": "risk_tier",
    "TierDecision": "risk_tier",
    "ToolExecutor": "tool_executor",
    "VOICE_CONFIRM_SENTINEL": "tool_executor",
    "classify_command": "command_impact",
    "resolve_approval_surface": "approval_surface",
    "stop_holds": "stop_hold",
}


def __getattr__(name: str) -> Any:
    return lazy_attr(__name__, _LAZY, name)


def __dir__() -> list[str]:
    return lazy_names(__name__, _LAZY)
