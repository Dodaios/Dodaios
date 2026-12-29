"""What the bets page (#2360) needs of the routes: a "not this" keeps the person's reason
word for word, and a bet's candidate can be read long after its round.

The test world's Folio on a real git repository behind the real routes; no model is asked
and nothing reaches the network.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio import bets
from dodaios.folio import opportunities as opp
from dodaios.ui.web.folio_routes import router
from tests.unit.self_build.code_sandbox import git, sandbox

from .test_bets import case
from .world import World, make_world


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def clients(world: World) -> tuple[TestClient, TestClient]:
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    person, agent = TestClient(app), TestClient(app)
    agent.cookies.clear()  # an agent has no browser session
    return person, agent


async def project(world: World, tmp_path: Path) -> str:
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    key = world.add(work, threads=1)
    await world.folio.sync()
    return key


# ------------------------------------------------------------------ the reason of a "not this"


async def test_a_not_this_keeps_the_reason_word_for_word_on_the_bet(
    world: World, tmp_path: Path
) -> None:
    key = await project(world, tmp_path)
    person, agent = clients(world)
    written = person.post(f"/api/folio/projects/{key}/bets", json=case()).json()
    # Exactly what the page sends: the text as typed, spaces and the line break kept.
    said = "  Not now:\n  crews need search first.  "

    assert (
        agent.post(f"/api/folio/bets/{written['id']}/drop", json={"reason": said}).status_code
        == 403
    )
    answer = person.post(f"/api/folio/bets/{written['id']}/drop", json={"reason": said})
    assert answer.status_code == 200
    assert answer.json()["stage"] == "dropped"
    assert answer.json()["result"] == {"code": "dropped", "reason": said}
    (decision,) = answer.json()["decisions"]
    assert decision["step"] == "drop" and decision["reason"] == said

    # Read again as the page reads it: the same words, in both places.
    (shown,) = person.get(f"/api/folio/projects/{key}/bets").json()["bets"]
    assert shown["result"]["reason"] == said
    assert [d["reason"] for d in shown["decisions"] if d["step"] == "drop"] == [said]
    await world.folio.close()


async def test_a_not_this_without_words_or_with_too_many(world: World, tmp_path: Path) -> None:
    key = await project(world, tmp_path)
    person, _agent = clients(world)

    def new_case(title: str) -> str:
        return str(
            person.post(f"/api/folio/projects/{key}/bets", json=case(title=title)).json()["id"]
        )

    bare = person.post(f"/api/folio/bets/{new_case('Print the week')}/drop")
    assert bare.status_code == 200 and bare.json()["result"]["reason"] == ""
    blank = person.post(
        f"/api/folio/bets/{new_case('Mail the week')}/drop", json={"reason": " \n "}
    )
    assert blank.status_code == 200 and blank.json()["result"]["reason"] == ""

    long_one = new_case("Read the week aloud")
    refused = person.post(
        f"/api/folio/bets/{long_one}/drop", json={"reason": "y" * (bets.MAX_REASON_CHARS + 1)}
    )
    assert refused.status_code == 409 and refused.json()["detail"] == "bet_reason_too_long"
    assert bets.get(world.store, long_one).stage == "case"  # type: ignore[union-attr]
    at_most = person.post(
        f"/api/folio/bets/{long_one}/drop", json={"reason": "y" * bets.MAX_REASON_CHARS}
    )
    assert (
        at_most.status_code == 200
        and len(at_most.json()["result"]["reason"]) == bets.MAX_REASON_CHARS
    )
    await world.folio.close()


# ------------------------------------------------------------------ a bet's candidate, any round


def candidate(key: str, round_id: str, n: int, **fields: Any) -> opp.Candidate:
    base: dict[str, Any] = {
        "id": f"{round_id}-{n}",
        "project": key,
        "round": round_id,
        "n": n,
        "source": "need",
        "move": "automate",
        "job": "export the week as a calendar file",
        "text": "People copy their week by hand.",
        "state": "chosen",
        "created_ms": 1_000 * n,
    }
    base.update(fields)
    return opp.Candidate(**base)


def round_of(world: World, key: str, round_id: str, at_ms: int, rows: list[opp.Candidate]) -> None:
    opp._save(world.store, rows, {"project": key, "id": round_id, "at_ms": at_ms})


async def test_a_bets_candidate_is_read_by_its_id_after_a_newer_round(
    world: World, tmp_path: Path
) -> None:
    key = await project(world, tmp_path)
    person, agent = clients(world)
    round_of(world, key, "r1", 1_000, [candidate(key, "r1", 1, source="adjacent", move="combine")])
    round_of(world, key, "r2", 2_000, [candidate(key, "r2", 1, job="share a board")])
    # What GET /api/folio carries for the project: the newest round only.
    assert [row["id"] for row in opp.page(world.store, key)["candidates"]] == ["r2-1"]

    found = agent.get(f"/api/folio/projects/{key}/opportunities/r1-1")
    assert found.status_code == 200
    assert (found.json()["source"], found.json()["move"]) == ("adjacent", "combine")
    assert found.json()["title"] == "export the week as a calendar file"

    unknown = person.get(f"/api/folio/projects/{key}/opportunities/r9-9")
    assert unknown.status_code == 404 and unknown.json()["detail"] == "opportunity_unknown"
    elsewhere = person.get("/api/folio/projects/nope/opportunities/r1-1")
    assert elsewhere.status_code == 404 and elsewhere.json()["detail"] == "opportunity_no_project"
    await world.folio.close()


async def test_a_candidate_is_read_only_within_its_own_project(
    world: World, tmp_path: Path
) -> None:
    key = await project(world, tmp_path)
    other_folder = tmp_path / "other"
    other_folder.mkdir()
    other = world.add(sandbox(other_folder), threads=1)
    await world.folio.sync()
    person, _agent = clients(world)
    round_of(world, other, "o1", 1_000, [candidate(other, "o1", 1)])

    assert person.get(f"/api/folio/projects/{other}/opportunities/o1-1").status_code == 200
    theirs = person.get(f"/api/folio/projects/{key}/opportunities/o1-1")
    assert theirs.status_code == 404 and theirs.json()["detail"] == "opportunity_unknown"

    world.store.mark_gone({key})
    gone = person.get(f"/api/folio/projects/{other}/opportunities/o1-1")
    assert gone.status_code == 404 and gone.json()["detail"] == "opportunity_no_project"
    await world.folio.close()
