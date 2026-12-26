"""A connected developer plugin handles its own requests inline."""
from __future__ import annotations

import re

from dodaios.brain.manager import BrainManager

_NEVER = re.compile(r"(?!)")  # matches nothing


def _mgr() -> BrainManager:
    m = BrainManager.__new__(BrainManager)  # bypass heavy __init__
    m._force_spawn_pattern = _NEVER  # no explicit heavy-work vehicle phrase
    return m


def _surface() -> dict:
    return {
        "linear/list_issues": object(),
        "search_web": object(),
        "spawn_worker": object(),
        "multi_spawn": object(),
    }


def test_project_turn_hides_spawn_keeps_tool():
    m = _mgr()
    out = m._hide_spawn_when_plugin_tool_handles_turn(
        _surface(), "Which tickets are in my backlog?"
    )
    assert "linear/list_issues" in out
    assert "search_web" in out  # inline answer path stays open
    assert "spawn_worker" not in out
    assert "multi_spawn" not in out


def test_explicit_plugin_request_hides_spawn():
    m = _mgr()
    out = m._hide_spawn_when_plugin_tool_handles_turn(
        _surface(),
        "List my open Linear tickets",
    )
    assert "spawn_worker" not in out and "multi_spawn" not in out
    assert "linear/list_issues" in out


def test_unrelated_turn_keeps_spawn():
    m = _mgr()
    surface = _surface()
    out = m._hide_spawn_when_plugin_tool_handles_turn(surface, "Erzähl mir einen Witz")  # i18n-allow
    assert out == surface  # untouched — no plugin keyword matched


def test_artifact_build_request_keeps_spawn():
    # A request to BUILD a file/report legitimately offloads to a worker.
    m = _mgr()
    m._research_wants_artifact = lambda _t: True  # type: ignore[method-assign]
    out = m._hide_spawn_when_plugin_tool_handles_turn(
        _surface(), "Write a sprint report as a file"
    )
    assert "spawn_worker" in out


def test_explicit_subagent_vehicle_keeps_spawn():
    m = _mgr()
    m._force_spawn_pattern = re.compile(r"deep dive|subagent", re.I)
    out = m._hide_spawn_when_plugin_tool_handles_turn(
        _surface(), "Do a deep dive into my Linear tickets"
    )
    assert "spawn_worker" in out


def test_no_plugin_tool_in_surface_keeps_spawn():
    # If the plugin tool isn't available, hiding spawn would blind the turn.
    m = _mgr()
    surface = {"search_web": object(), "spawn_worker": object()}
    out = m._hide_spawn_when_plugin_tool_handles_turn(
        surface, "Was habe ich heute für Termine?"  # i18n-allow
    )
    assert "spawn_worker" in out  # no issue tool present => don't hide
