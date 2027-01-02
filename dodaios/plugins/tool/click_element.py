"""click_element tool: click a UIA element by its NAME (and optional role).

Instead of guessing pixel coordinates, this tool observes the live
UIAutomation tree, finds the matching element, and clicks the center of
its bounds. This removes the most common computer-use failure mode: the
planner mentally computing click coordinates from a bounding box.

Matching rules:
  - ``automation_id`` (if given) is an exact match and takes precedence.
  - ``name`` is matched case-insensitively as a substring of UIANode.name.
  - ``role`` (if given) is matched case-insensitively (exact role string).
Disabled elements and zero-area elements are skipped.

Risk-Tier: ``monitor`` — a click is often not reversible (buttons,
submits, file operations). Toast notification is shown, no approval gate.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.plugins.tool.click import (
    _click_windows,
    _window_signature_matches,
)
from dodaios.plugins.tool.click import (
    _foreground_window_signature as _click_foreground_window_signature,
)

log = logging.getLogger(__name__)

# Re-export ``_click_windows`` as a module global so tests can patch it via
# ``monkeypatch.setattr("dodaios.plugins.tool.click_element._click_windows", ...)``.
__all__ = ["ClickElementTool", "_click_windows"]

_VALID_BUTTONS = ("left", "right", "middle")
_MAX_AVAILABLE_NAMES = 15

#: Roles worth a deeper look when the standard (depth-6) snapshot has no match.
#: Web content inside browsers often lives at depth 8–12.
_DEEP_ROLES = (
    "Hyperlink", "Button", "Edit", "TabItem", "MenuItem",
    "CheckBox", "RadioButton", "ListItem", "Text",
)
_DEEP_MAX_NODES = 400
_DEEP_TIMEOUT_S = 6.0


def _match_candidates(
    nodes: Any,
    *,
    name_needle: str,
    role_needle: str,
    automation_id: str,
) -> list[Any]:
    """Filter enabled, non-empty-bounds nodes using the shared matching rules."""
    name_lower = name_needle.strip().lower()
    role_lower = role_needle.strip().lower()
    candidates: list[Any] = []
    for node in nodes:
        if not node.enabled:
            continue
        _, _, w, h = node.bounds
        if w <= 0 or h <= 0:
            continue
        if automation_id:
            if node.automation_id != automation_id:
                continue
        elif name_lower and name_lower not in (node.name or "").lower():
            continue
        if role_lower and (node.role or "").lower() != role_lower:
            continue
        candidates.append(node)
    return candidates


def _format_uia_evidence(
    matched: Any,
    observed_signature: tuple[Any, ...],
    *,
    match_count: int,
    deep_used: bool,
) -> str:
    """Privacy-safe UIA match evidence (geometry & identity only, never values)."""
    signature_handle = "n/a"
    if observed_signature and observed_signature[0] == "handle" and len(observed_signature) > 1:
        signature_handle = str(observed_signature[1])
    elif observed_signature and observed_signature[0] == "app" and len(observed_signature) > 2:
        signature_handle = str(observed_signature[2])
    x, y, w, h = matched.bounds
    matched_role = str(getattr(matched, "role", "") or "")
    stability = "deep" if deep_used else "shallow"
    return (
        f"role={matched_role or '?'} rect=({x},{y},{w},{h}) "
        f"window={signature_handle} matches={match_count} stability={stability}"
    )


async def _deep_web_lookup(
    name_needle: str,
    role_needle: str,
    automation_id: str,
) -> list[Any]:
    """One bounded deep-tree pass for web content the shallow snapshot misses."""
    try:
        from dodaios.vision.tree_factory import make_ui_tree_source
    except ImportError:
        log.debug("click_element: deep lookup skipped (tree_factory unavailable)")
        return []
    source = make_ui_tree_source(
        max_nodes=_DEEP_MAX_NODES,
        interesting_roles=_DEEP_ROLES,
        depth_ladder=(12,),
    )
    try:
        try:
            obs = await asyncio.wait_for(source.observe(), timeout=_DEEP_TIMEOUT_S)
        finally:
            try:
                await source.close()
            except Exception:  # broad-except: cleanup must not mask lookup result
                log.debug("click_element: deep lookup source close failed", exc_info=True)
    except Exception as exc:  # broad-except: timeout/overflow/COM hiccup degrades to []
        log.debug("click_element: deep lookup skipped (%s)", type(exc).__name__)
        return []
    return _match_candidates(
        obs.nodes,
        name_needle=name_needle,
        role_needle=role_needle,
        automation_id=automation_id,
    )


def _foreground_window_signature() -> tuple[Any, ...]:
    """Re-exported seam for tests; implementation is shared with raw click."""
    return _click_foreground_window_signature()


class ClickElementTool:
    name: str = "click_element"
    risk_tier: str = "monitor"
    description: str = (
        "Clicks a UI element identified by its NAME (case-insensitive "
        "substring) and optional role (e.g. Button, Edit, ListItem) or "
        "automation_id. Observes the live UIAutomation tree and clicks the "
        "center of the matched element — no pixel coordinates required. "
        "Prefer this over the raw 'click' tool whenever the target has a "
        "visible label."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": (
                    "Element label, matched case-insensitively as a substring "
                    "of the UIA Name property"
                ),
            },
            "role": {
                "type": "string",
                "description": (
                    "Optional UIA control type, matched case-insensitively "
                    "(e.g. Button, Edit, ListItem)"
                ),
            },
            "automation_id": {
                "type": "string",
                "description": (
                    "Optional exact AutomationId match (takes precedence over name)"
                ),
            },
            "button": {
                "type": "string",
                "enum": list(_VALID_BUTTONS),
                "default": "left",
            },
            "double": {
                "type": "boolean",
                "default": False,
                "description": "Double-click instead of single click",
            },
            "nth": {
                "type": "integer",
                "default": 0,
                "description": "When several elements match, pick the nth (0-based)",
            },
        },
        "required": ["name"],
    }

    def __init__(self, vision_source: Any | None = None) -> None:
        self._vision_source = vision_source

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        name_needle = (args.get("name") or "").strip()
        role_needle = (args.get("role") or "").strip()
        automation_id = (args.get("automation_id") or "").strip()
        button = str(args.get("button", "left")).lower()
        double = bool(args.get("double", False))
        try:
            nth = int(args.get("nth", 0))
        except (TypeError, ValueError):
            nth = 0
        nth = max(nth, 0)

        if not name_needle and not automation_id:
            return ToolResult(
                success=False,
                output=None,
                error="Provide at least one of 'name' or 'automation_id'",
            )
        if button not in _VALID_BUTTONS:
            return ToolResult(
                success=False,
                output=None,
                error=f"Unknown button={button!r}. Allowed: left/right/middle",
            )

        # 1. Observe the live UI-element tree (per-OS source via the factory).
        try:
            from dodaios.vision.tree_factory import make_ui_tree_source
        except ImportError as exc:
            return ToolResult(
                success=False,
                output=None,
                error=f"UI-tree source unavailable: {exc}",
            )

        source = self._vision_source or make_ui_tree_source()
        observed_signature = _foreground_window_signature()
        if observed_signature[0] == "none":
            return ToolResult(
                success=False,
                output=None,
                error=(
                    "Refusing click_element: the foreground window identity "
                    "is unavailable."
                ),
            )
        expected_raw = args.get("_expected_window_signature")
        if expected_raw is not None:
            if not isinstance(expected_raw, (list, tuple)):
                return ToolResult(
                    success=False,
                    output=None,
                    error="Refusing click_element: invalid captured-window identity.",
                )
            expected_signature = tuple(expected_raw)
            if observed_signature != expected_signature:
                return ToolResult(
                    success=False,
                    output=None,
                    error=(
                        "Refusing click_element: the foreground window changed "
                        "after the screenshot."
                    ),
                )
        else:
            expected_signature = observed_signature
        try:
            obs = await source.observe()
        except Exception as exc:  # broad-except: failed; carrying on with the fallback
            log.warning("execute: failed; carrying on with the fallback", exc_info=True)
            return ToolResult(
                success=False,
                output=None,
                error=f"UIA observation failed: {exc}",
            )

        # 2. Build the candidate list using shared matching rules.
        candidates = _match_candidates(
            obs.nodes,
            name_needle=name_needle,
            role_needle=role_needle,
            automation_id=automation_id,
        )

        # 3. On a shallow miss, run one bounded deep-tree pass for web content.
        deep_used = False
        if not candidates and (name_needle or automation_id):
            try:
                deep = await _deep_web_lookup(name_needle, role_needle, automation_id)
            except Exception:  # broad-except: deep lookup must never break clicks
                log.debug("click_element: deep lookup raised unexpectedly", exc_info=True)
                deep = []
            if deep:
                log.info(
                    "click_element: deep-tree match for %r (%d candidate(s))",
                    name_needle or automation_id,
                    len(deep),
                )
                candidates.extend(deep)
                deep_used = True

        # 4. No candidates -> list visible enabled labels to help the planner.
        if not candidates:
            available = [
                (n.name or "").strip()
                for n in obs.nodes
                if n.enabled and n.bounds[2] > 0 and n.bounds[3] > 0 and (n.name or "").strip()
            ][:_MAX_AVAILABLE_NAMES]
            wanted = automation_id and f"automation_id={automation_id!r}" or f"name~{name_needle!r}"
            if role_needle:
                wanted += f", role={role_needle!r}"
            return ToolResult(
                success=False,
                output=None,
                error=(
                    f"No matching element ({wanted}). "
                    f"Available labels: {available}"
                ),
            )

        # 4. Pick the nth match and compute its center.
        matched = candidates[min(nth, len(candidates) - 1)]
        x, y, w, h = matched.bounds
        cx = x + w // 2
        cy = y + h // 2
        uia_evidence = _format_uia_evidence(
            matched,
            observed_signature,
            match_count=len(candidates),
            deep_used=deep_used,
        )

        # Observation is asynchronous (AX/UIA can block). Bind the selected
        # node to the window current before observation and, for CU, to the
        # exact window captured by the engine. A same-labelled control in a
        # newly focused app must never receive the stale click.
        if _foreground_window_signature() != expected_signature:
            return ToolResult(
                success=False,
                output=None,
                error=(
                    "Refusing click_element: the foreground window changed "
                    "while its UI tree was being observed."
                ),
            )

        # 5. Click — native on Windows, pyautogui fallback elsewhere.
        if os.name == "nt":
            try:
                await asyncio.to_thread(
                    _click_windows,
                    cx,
                    cy,
                    button,
                    double,
                    expected_window_signature=expected_signature,
                )
            except (ValueError, OSError) as exc:
                return ToolResult(
                    success=False,
                    output=None,
                    error=f"Click on '{matched.name}' at ({cx},{cy}) failed: {exc}",
                )
        else:
            # Capability probe instead of a raw pyautogui import: Wayland /
            # headless / missing-deps hosts get the actionable
            # ActuationUnavailable message (§3 honest degradation).
            from dodaios.cu.actuate.base import (
                ActuationUnavailable,
                get_actuator,
                verified_click,
            )

            try:
                actuator = get_actuator()
            except ActuationUnavailable as exc:
                return ToolResult(success=False, output=None, error=str(exc))
            try:
                landing = await asyncio.to_thread(
                    verified_click,
                    actuator,
                    cx,
                    cy,
                    button=button,
                    double=double,
                    pre_action_check=lambda: _window_signature_matches(
                        expected_signature,
                    ),
                )
                if not landing.ok:
                    return ToolResult(
                        success=False, output=None, error=landing.detail,
                    )
            except Exception as exc:  # broad-except: failed; carrying on with the fallback
                log.warning("execute: failed; carrying on with the fallback", exc_info=True)
                return ToolResult(success=False, output=None, error=str(exc))

        # 6. Success.
        return ToolResult(
            success=True,
            output=(
                f"Clicked {role_needle or 'element'} '{matched.name}' "
                f"at ({cx},{cy}) [{uia_evidence}]"
            ),
        )
