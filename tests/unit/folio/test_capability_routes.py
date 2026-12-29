"""The capability map's routes: what is near a text, and the person's words for an entry.

A real git repository in a temp folder and the test world's Folio; no model is asked
and nothing reaches the network.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio.capabilities import AREA_LIMIT, JOB_LIMIT, CapabilityMap
from dodaios.folio.reachable import Tree
from dodaios.ui.web.folio_routes import (
    CAPABILITY_AREA_SENT,
    CAPABILITY_JOB_SENT,
    NEAREST_TEXT_SENT,
    router,
)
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


async def test_a_stale_entry_is_still_named_near_and_marked_stale(
    world: World, tmp_path: Path
) -> None:
    key, ids = await mapped(world, tmp_path)
    _person, agent = clients(world)
    folder = tmp_path / "work" / "boards"
    git(folder, "rm", "-q", "export.md")
    git(folder, "commit", "-q", "-m", "no export any more")
    went = CapabilityMap(world.store).recheck(
        key, Tree(str(folder), git(folder, "rev-parse", "HEAD"))
    )
    assert went == 1

    found = agent.get(
        f"/api/folio/projects/{key}/capabilities/nearest",
        params={"text": "export every board to a file"},
    ).json()["entries"]
    # The page marks a stale entry; it is never left out of what is near.
    assert found[0]["id"] == ids["export"] and found[0]["state"] == "stale"
    await world.folio.close()


async def test_an_entry_carries_when_it_was_found_and_last_changed(
    world: World, tmp_path: Path
) -> None:
    key, ids = await mapped(world, tmp_path)
    person, _agent = clients(world)
    before = CapabilityMap(world.store).get(ids["sharing"])
    assert before is not None and before.created_ms > 0

    worded = person.put(
        f"/api/folio/capabilities/{ids['sharing']}", json={"job": "share a board"}
    ).json()
    assert worded["created_ms"] == before.created_ms
    assert worded["updated_ms"] >= before.updated_ms > 0
    near = person.get(
        f"/api/folio/projects/{key}/capabilities/nearest", params={"text": "share a board"}
    ).json()["entries"][0]
    assert (near["created_ms"], near["updated_ms"]) == (worded["created_ms"], worded["updated_ms"])
    await world.folio.close()


async def test_a_project_that_left_the_library_has_no_map_to_answer_for(
    world: World, tmp_path: Path
) -> None:
    key, _ids = await mapped(world, tmp_path)
    _person, agent = clients(world)
    url = f"/api/folio/projects/{key}/capabilities/nearest"
    assert agent.get(url, params={"text": "share a board"}).json()["entries"]

    world.store.mark_gone(set())
    gone = agent.get(url, params={"text": "share a board"})
    assert gone.status_code == 404 and gone.json()["detail"] == "capability_no_project"
    await world.folio.close()


async def test_open_pages_are_told_after_a_reword_or_a_removal_and_only_then(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _key, ids = await mapped(world, tmp_path)
    person, _agent = clients(world)
    told: list[str] = []
    monkeypatch.setattr(world.folio, "changed", lambda: told.append("changed"))

    assert (
        person.put(f"/api/folio/capabilities/{ids['export']}", json={"job": "   "}).status_code
        == 409
    )
    assert person.put("/api/folio/capabilities/unknown", json={"job": "x"}).status_code == 404
    assert told == []
    assert (
        person.put(f"/api/folio/capabilities/{ids['export']}", json={"area": "files"}).status_code
        == 200
    )
    assert told == ["changed"]
    assert person.delete(f"/api/folio/capabilities/{ids['export']}").status_code == 200
    assert told == ["changed", "changed"]
    await world.folio.close()


async def test_a_request_too_big_for_the_map_is_refused_before_it_is_read(
    world: World, tmp_path: Path
) -> None:
    key, ids = await mapped(world, tmp_path)
    person, agent = clients(world)
    url = f"/api/folio/capabilities/{ids['boards']}"

    assert person.put(url, json={"job": "j" * (CAPABILITY_JOB_SENT + 1)}).status_code == 422
    assert person.put(url, json={"area": "a" * (CAPABILITY_AREA_SENT + 1)}).status_code == 422
    near = f"/api/folio/projects/{key}/capabilities/nearest"
    assert agent.get(near, params={"text": "t" * (NEAREST_TEXT_SENT + 1)}).status_code == 422
    assert CapabilityMap(world.store).get(ids["boards"]).job == "see every board of the team"  # type: ignore[union-attr]

    # At the cap it is taken, and the map keeps its own limits.
    kept = person.put(
        url, json={"job": "j" * CAPABILITY_JOB_SENT, "area": "a" * CAPABILITY_AREA_SENT}
    )
    assert kept.status_code == 200
    assert len(kept.json()["job"]) == JOB_LIMIT and len(kept.json()["area"]) == AREA_LIMIT
    assert agent.get(near, params={"text": "t" * NEAREST_TEXT_SENT}).status_code == 200
    await world.folio.close()
