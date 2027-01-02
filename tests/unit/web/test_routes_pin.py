"""The Agentic-IDE and settings routes keep their order, shape and guards.

Both areas used to be one module each. Route order matters: a catch-all or a path parameter
registered early shadows a literal path registered later. The pin in ``route_pins/`` was taken
from the single-file modules; every (method, path) pair, its dependencies, response model,
status code and every websocket route must stay as recorded, in the same order.
"""

from __future__ import annotations

import json

import pytest

from tests.unit.web._route_pin import load_router, pin_path, route_table

AREAS = ("agentic_ide_routes", "settings_routes")


@pytest.mark.parametrize("area", AREAS)
def test_route_table_matches_the_pin(area: str) -> None:
    pinned = json.loads(pin_path(area).read_text(encoding="utf-8"))
    actual = json.loads(json.dumps(route_table(load_router(area))))
    assert [(r.get("methods"), r["path"]) for r in actual] == [
        (r.get("methods"), r["path"]) for r in pinned
    ], "route order or path set changed"
    for position, (got, want) in enumerate(zip(actual, pinned, strict=True)):
        assert got == want, f"route #{position} {want['path']} changed"


def test_agentic_ide_websocket_route_is_pinned() -> None:
    table = route_table(load_router("agentic_ide_routes"))
    sockets = [r for r in table if r["kind"] == "websocket"]
    assert [r["path"] for r in sockets] == ["/api/agentic-ide/pty/{name}"]


@pytest.mark.parametrize("area", AREAS)
def test_a_literal_path_stays_ahead_of_the_parameter_path_that_would_swallow_it(area: str) -> None:
    """For every pair on the same method where a literal path and a parameter path overlap, the
    literal one is registered first. Checked on the pinned table, so it holds before and after."""
    table = [r for r in route_table(load_router(area)) if r["kind"] == "http"]
    for i, early in enumerate(table):
        for late in table[i + 1 :]:
            if not set(early["methods"]) & set(late["methods"]):
                continue
            a, b = early["path"].split("/"), late["path"].split("/")
            if len(a) != len(b):
                continue
            swallows = all(
                x == y or (x.startswith("{") and x.endswith("}")) for x, y in zip(a, b, strict=True)
            )
            hides_a_literal = any(
                x.startswith("{")
                and x.endswith("}")
                and not (y.startswith("{") and y.endswith("}"))
                for x, y in zip(a, b, strict=True)
            )
            assert not (swallows and hides_a_literal), (
                f"{early['path']} ({early['endpoint']}) shadows {late['path']} ({late['endpoint']})"
            )
