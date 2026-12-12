"""Config-writer helpers for ``[safety]`` permission modes and ``[marketplace]`` read-only."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any


def write_approval_modes(
    patch_table: Callable[[Path, str, str, Any], None],
    *,
    app_mode: str | None = None,
    agent_mode: str | None = None,
    confirm_reversibles: bool | None = None,
    path: Path,
) -> None:
    """Validate and persist ``[safety]`` permission settings to ``path``."""
    if app_mode is not None:
        if app_mode not in ("bypass", "ask"):
            raise ValueError(f"unknown app approval mode {app_mode!r}")
        patch_table(path, "safety", "approval_mode", app_mode)
    if agent_mode is not None:
        if agent_mode not in ("bypass", "ask", "always_ask"):
            raise ValueError(f"unknown agent approval mode {agent_mode!r}")
        patch_table(path, "safety", "agent_approval_mode", agent_mode)
    if confirm_reversibles is not None:
        tiers = ["monitor", "ask"] if confirm_reversibles else ["ask"]
        patch_table(path, "safety", "always_confirm_tiers", tiers)


def write_read_only_plugins(
    patch_table: Callable[[Path, str, str, Any], None],
    plugins: list[str],
    *,
    path: Path,
) -> list[str]:
    """Persist the sorted, deduplicated ``[marketplace] read_only_plugins`` list."""
    cleaned = sorted({str(item).strip().lower() for item in plugins if str(item).strip()})
    patch_table(path, "marketplace", "read_only_plugins", cleaned)
    return cleaned
