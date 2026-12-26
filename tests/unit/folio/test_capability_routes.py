"""The capability map's routes: what is near a text, and the person's words for an entry.

A real git repository in a temp folder and the test world's Folio; no model is asked
and nothing reaches the network.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio.capabilities import CapabilityMap
from dodaios.folio.reachable import Tree
from dodaios.ui.web.folio_routes import router
from tests.unit.self_build.code_sandbox import git

from .test_reachable import commit
from .world import World, make_world

FILES = {
    "README.md": "# Boards\n\n## Share a board\n\nShare one board with a colleague.\n",
    "export.md": "# Export\n\nExport every board to a file.\n",
}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


async def mapped(world: World, tmp_path: Path) -> tuple[str, dict[str, str]]:
    """A project on the map with three entries; their ids by area."""
    folder = tmp_path / "work" / "boards"
    commit(folder, FILES)
    key = world.add(folder, threads=3)
    await world.folio.sync()
    tree = Tree(str(folder), git(folder, "rev-parse", "HEAD"))
    cmap = CapabilityMap(world.store)
    ids = {
        area: cmap.add(key, job, area, [path], tree, by_person=False).id
        for job, area, path in (
            ("share a board with a colleague", "sharing", "README.md"),
            ("export every board to a file", "export", "export.md"),
            ("see every board of the team", "boards", "README.md"),
        )
    }
    return key, ids


def clients(world: World) -> tuple[TestClient, TestClient]:
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    person, agent = TestClient(app), TestClient(app)
    agent.cookies.clear()  # an agent has no browser session
    return person, agent


async def test_nearest_names_the_closest_entry_and_no_score(world: World, tmp_path: Path) -> None:
    key, ids = await mapped(world, tmp_path)
    _person, agent = clients(world)
    url = f"/api/folio/projects/{key}/capabilities/nearest"

    found = agent.get(url, params={"text": "Let people share one board with a colleague"}).json()
    assert found["project"] == key
    assert found["entries"][0]["id"] == ids["sharing"]
    assert found["entries"][0]["job"] == "share a board with a colleague"
    # The page says which entry is near, never how near: no share reaches it.
    assert all("score" not in entry for entry in found["entries"])
    assert agent.get(url, params={"text": "play a video"}).json()["entries"] == []
    assert agent.get(url).json()["entries"] == []
    missing = agent.get("/api/folio/projects/nope/capabilities/nearest", params={"text": "x"})
    assert missing.status_code == 404 and missing.json()["detail"] == "capability_no_project"
    await world.folio.close()


async def test_only_the_person_rewords_or_removes_an_entry(world: World, tmp_path: Path) -> None:
    key, ids = await mapped(world, tmp_path)
    person, agent = clients(world)
    entry = ids["export"]

    assert agent.put(f"/api/folio/capabilities/{entry}", json={"job": "x"}).status_code == 403
    assert agent.delete(f"/api/folio/capabilities/{entry}").status_code == 403
    assert CapabilityMap(world.store).get(entry).job == "export every board to a file"  # type: ignore[union-attr]

    worded = person.put(
        f"/api/folio/capabilities/{entry}",
        json={"job": "  Export   all boards as CSV ", "area": "files"},
    )
    assert worded.status_code == 200
    assert worded.json()["job"] == "Export all boards as CSV"
    assert worded.json()["area"] == "files" and worded.json()["edited"] is True
    # A field left out stays as it was.
    kept = person.put(f"/api/folio/capabilities/{entry}", json={"area": "export"}).json()
    assert kept["job"] == "Export all boards as CSV" and kept["area"] == "export"

    empty = person.put(f"/api/folio/capabilities/{entry}", json={"job": "   "})
    assert empty.status_code == 409 and empty.json()["detail"] == "capability_needs_job"
    assert CapabilityMap(world.store).get(entry).job == "Export all boards as CSV"  # type: ignore[union-attr]

    assert person.delete(f"/api/folio/capabilities/{entry}").json() == {"ok": True}
    assert entry not in {e.id for e in CapabilityMap(world.store).entries(key)}
    # Gone from the map: it can be neither reworded nor removed again, nor found as near.
    again = person.put(f"/api/folio/capabilities/{entry}", json={"job": "export"})
    assert again.status_code == 404 and again.json()["detail"] == "capability_unknown"
    assert person.delete(f"/api/folio/capabilities/{entry}").status_code == 404
    assert person.delete("/api/folio/capabilities/unknown").status_code == 404
    near = person.get(
        f"/api/folio/projects/{key}/capabilities/nearest",
        params={"text": "export all boards as CSV"},
    ).json()["entries"]
    assert entry not in [found["id"] for found in near]
    await world.folio.close()
