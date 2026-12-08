"""``GET /api/learning-book`` over the loops' real stores, and "Take back" from the book.

The four loops are small real ones in a temp folder: a memory vault, a
self-build ledger, the self-improvement sandbox two rounds in, and a
``folio.db``. Nothing asks a model and nothing reaches the network.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import dodaios.folio as folio_package
import dodaios.self_build as self_build_package
from dodaios.core.config import SelfBuildConfig
from dodaios.folio.context import META_CONFIRMED, META_PAUSED
from dodaios.folio.store import FolioStore
from dodaios.learning_book import LOOPS
from dodaios.memory.learning import notebook
from dodaios.memory.vault import runtime as vault_runtime
from dodaios.memory.vault.store import MemoryVault
from dodaios.rsi import night as nights
from dodaios.self_build import Kind, SelfBuild, State
from dodaios.ui.web import folio_routes, learning_book_routes, self_build_routes, soul_routes
from dodaios.ui.web.folio_routes import router as folio_router
from dodaios.ui.web.self_build_routes import router as self_build_router
from dodaios.ui.web.self_improvement_routes import router as self_improvement_router
from tests.unit.rsi import fakeworld
from tests.unit.rsi.fakeworld import BLIND, LIMIT, SCORE


class FakeFolio:
    """Folio as the book reads it: its store and its two switches."""

    def __init__(self, store: FolioStore) -> None:
        self.store = store

    def paused(self) -> bool:
        return self.store.meta(META_PAUSED) == "1"

    def confirmed(self) -> bool:
        return self.store.meta(META_CONFIRMED) == "1"

    async def pause(self, paused: bool) -> None:
        self.store.set_meta(META_PAUSED, "1" if paused else "0")

    async def overview(self) -> dict[str, Any]:
        raise AssertionError("the book must not open Folio's page: that is the first visit")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    app = FastAPI()
    for router in (
        learning_book_routes.router,
        self_build_router,
        self_improvement_router,
        folio_router,
    ):
        app.include_router(router)
    # The routes fall back to the process-wide running loop when a state slot is
    # empty; another test in this process may have left one running, so this
    # world's app.state is the only place a loop can be found.
    for module, name in (
        (self_build_package, "current"),
        (self_build_routes, "current_service"),
        (folio_package, "current"),
        (folio_routes, "current_folio"),
    ):
        monkeypatch.setattr(module, name, lambda: None)

    vault = MemoryVault(tmp_path / "vault.db")
    vault.remember(
        "Prefers short answers.",
        "preference",
        origin="inferred",
        source={"via": "review", "evidence": "keep it short"},
    )
    monkeypatch.setattr(vault_runtime, "active", lambda: vault)
    monkeypatch.setattr(soul_routes, "_notebook_folder", lambda config: None)
    monkeypatch.setattr(notebook, "active", lambda: object())  # the learning loop runs

    cfg = SimpleNamespace(self_build=SelfBuildConfig(silent_days=0))
    builds = SelfBuild(tmp_path / "builds", lambda: cfg)
    removed: list[str] = []
    builds.undo.register(Kind.SKILL, lambda record: removed.append(record.id))
    build = builds.ledger.open_case(Kind.SKILL, "weekly", "A weekly report", case="asked 4 times")
    builds.ledger.attach_artefact(build.id, {"type": "skill", "id": "weekly-report"}, {})
    builds.ledger.set_state(build.id, State.TRIAL)
    app.state.self_build = builds
    app.state.config = cfg

    box = fakeworld.sandbox(tmp_path / "rsi", monkeypatch, plant={SCORE: BLIND})
    box.night.run()
    box.night.run()
    app.state.self_improvement = nights.NightService(box.night, lambda: True)

    store = FolioStore(tmp_path / "folio.db")
    store.set_meta(META_CONFIRMED, "1")
    store.add_lesson("p1", "Run the migration test before a schema change.")
    store.note_check("p1", "pytest tests/db", trigger="db/", origin="run")
    app.state.folio = FakeFolio(store)

    yield SimpleNamespace(
        http=TestClient(app),
        app=app,
        builds=builds,
        build=build,
        removed=removed,
        box=box,
        store=store,
    )
    builds.ledger.close()
    box.close()


def rows(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["id"]: r for track in ("learned", "changed") for r in body[track]["entries"]}


def call(http: TestClient, action: dict[str, Any]) -> Any:
    """Do what the page does with an entry's action: call the loop's own route."""
    assert action["method"] == "POST"
    return http.post(action["path"], json=action["body"])


def test_the_route_reads_all_four_loops_in_one_shape(world) -> None:
    body = world.http.get("/api/learning-book").json()

    assert body["unreadable"] == []
    assert [head["loop"] for head in body["loops"]] == list(LOOPS)
    assert all(head["readable"] and head["state"] == "running" for head in body["loops"])
    found = rows(body)
    assert {row["loop"] for row in found.values()} == set(LOOPS)

    memory = next(r for r in found.values() if r["loop"] == "memory")
    assert memory["what"] == "Prefers short answers." and memory["track"] == "learned"
    assert memory["source"]["evidence"] == "keep it short" and memory["at_ms"] > 0

    lesson = next(r for r in found.values() if r["kind"] == "lesson")
    assert lesson["what"] == "Run the migration test before a schema change."
    check = next(r for r in found.values() if r["kind"] == "check")
    assert check["what"] == "pytest tests/db" and check["at_ms"] > 0
    assert check["observed"] == {"measured": False, "kind": "runs", "passes": 0, "runs": 0}

    build = found[f"self_build:{world.build.id}"]
    assert (build["track"], build["state"], build["what"]) == (
        "changed",
        "on_trial",
        "A weekly report",
    )

    changes = [r for r in found.values() if r["loop"] == "self_improvement"]
    assert {r["facts"]["change"]["target"]: r["state"] for r in changes} == {
        SCORE: "in_effect",
        LIMIT: "on_trial",
    }
    kept = next(r for r in changes if r["facts"]["change"]["target"] == SCORE)
    assert kept["expected"]["kind"] == "admitted" and kept["expected"]["n"] > 0
    assert kept["observed"]["kind"] == "check" and kept["observed"]["verdict"] == "accept"


def test_the_route_pages_and_counts_since_the_last_look(world) -> None:
    first = world.http.get("/api/learning-book", params={"since_ms": 0, "limit": 1}).json()
    assert first["since"] == {"since_ms": 0, "learned": 3, "changed": 3}
    # One entry a page; the lesson and the check may share their millisecond and then stay together.
    assert len(first["learned"]["entries"]) < 3 and first["learned"]["total"] == 3
    assert len(first["changed"]["entries"]) == 1

    before = first["changed"]["next_before_ms"]
    older = world.http.get(
        "/api/learning-book", params={"track": "changed", "before_ms": before, "limit": 1}
    ).json()
    assert older["learned"] is None
    assert older["changed"]["entries"][0]["id"] != first["changed"]["entries"][0]["id"]
    assert world.http.get("/api/learning-book", params={"track": "goals"}).status_code == 422


@pytest.mark.parametrize("gone", ["self_build", "self_improvement", "folio"])
def test_a_loop_that_is_switched_off_is_named_and_the_rest_still_shows(world, gone: str) -> None:
    setattr(world.app.state, gone, None)
    body = world.http.get("/api/learning-book").json()
    assert body["unreadable"] == [gone]
    assert {row["loop"] for row in rows(body).values()} == set(LOOPS) - {gone}


def test_a_loop_whose_store_fails_is_named_and_the_rest_still_shows(world, monkeypatch) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise OSError("database disk image is malformed")

    monkeypatch.setattr(world.store, "lessons", broken)
    monkeypatch.setattr(vault_runtime, "active", lambda: None)  # no vault, no notebooks
    body = world.http.get("/api/learning-book").json()
    assert body["unreadable"] == ["memory", "folio"]
    assert {row["loop"] for row in rows(body).values()} == {"self_build", "self_improvement"}


def test_opening_the_book_is_not_a_first_visit_to_folio(world) -> None:
    world.store.set_meta(META_CONFIRMED, "0")
    head = next(
        h for h in world.http.get("/api/learning-book").json()["loops"] if h["loop"] == "folio"
    )
    # ``FakeFolio.overview`` fails the test if the book had opened Folio's page.
    assert (head["state"], head["reason"], head["control"]) == ("stopped", "first_visit", None)


def test_take_back_from_the_book_is_the_loops_own_undo(world) -> None:
    found = rows(world.http.get("/api/learning-book").json())

    # A learned setting: the same route, and so the same effect, as on Self-improvement.
    trial = next(r for r in found.values() if r["facts"].get("change", {}).get("target") == LIMIT)
    change_id = trial["source"]["ref"]
    assert trial["actions"]["take_back"]["path"] == (
        f"/api/self-improvement/changes/{change_id}/undo"
    )
    assert call(world.http, trial["actions"]["take_back"]).json() == {
        "ok": True,
        "reverted": [change_id],
    }
    assert world.box.registry.detail(change_id)["state"] == "reverted"
    page = world.http.get("/api/self-improvement").json()
    assert change_id not in [c["id"] for c in page["stack"]]

    # A build: the ledger's own undo ran its undoer.
    build = found[f"self_build:{world.build.id}"]
    assert call(world.http, build["actions"]["take_back"]).json()["build"]["state"] == "undone"
    assert world.removed == [world.build.id]

    after = rows(world.http.get("/api/learning-book").json())
    assert after[trial["id"]]["state"] == "taken_back"
    assert after[build["id"]]["state"] == "taken_back"
    assert after[trial["id"]]["actions"] == {"take_back": None, "lock": None}
    assert after[build["id"]]["actions"]["take_back"] is None
    # Taking back never moves a row in time: it stays where the page showed it.
    assert after[trial["id"]]["at_ms"] == trial["at_ms"]
    assert after[build["id"]]["at_ms"] == build["at_ms"]


def test_take_back_is_offered_on_an_archived_build_that_made_something(world) -> None:
    """The Undo "Built for you" offers there, and its route removes what the build made."""
    ledger = world.builds.ledger
    old = ledger.open_case(Kind.SKILL, "unused", "A skill that went unused", case="asked twice")
    ledger.attach_artefact(old.id, {"type": "skill", "id": "unused-skill"}, {})
    ledger.set_state(old.id, State.TRIAL)
    ledger.set_state(old.id, State.ARCHIVED)

    entry = rows(world.http.get("/api/learning-book").json())[f"self_build:{old.id}"]
    assert entry["state"] == "archived"
    assert entry["actions"]["take_back"]["path"] == f"/api/self-build/{old.id}/undo"
    assert call(world.http, entry["actions"]["take_back"]).json()["build"]["state"] == "undone"
    assert world.removed == [old.id]
    after = rows(world.http.get("/api/learning-book").json())[entry["id"]]
    assert (after["state"], after["actions"]["take_back"]) == ("taken_back", None)


def test_the_book_reads_the_notebooks_history_beyond_the_profiles_twelve_lines(
    world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """200 changes of the learning ledger, across its rotation, and all of them reachable."""
    folder = tmp_path / "notebooks"
    folder.mkdir()
    start = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)

    def write(name: str, words: str, first: int, count: int) -> None:
        with (folder / name).open("w", encoding="utf-8") as handle:
            for i in range(count):
                line = {
                    "ts": (start + timedelta(minutes=first + i)).isoformat(),
                    "source": "review: the person said so",
                    "target": "memory",
                    "operation": "add",
                    "before": "",
                    "after": f"{words} {i}",
                    # Long enough that the current file is more than the profile's 64 KB tail.
                    "evidence": "x" * 700,
                }
                handle.write(json.dumps(line) + "\n")
                # A model call between two changes: not a change, never an entry.
                handle.write(json.dumps({"ts": line["ts"], "operation": "review"}) + "\n")

    write(f"{notebook.LEDGER_NAME}.1", "older note", 0, 150)  # the file it rotated into
    write(notebook.LEDGER_NAME, "note", 150, 100)
    assert (folder / notebook.LEDGER_NAME).stat().st_size > 64 * 1024
    monkeypatch.setattr(soul_routes, "_notebook_folder", lambda config: folder)

    head = world.http.get("/api/learning-book", params={"since_ms": 0}).json()
    memory = next(h for h in head["loops"] if h["loop"] == "memory")
    # The newest 200 of the ledger (100 + 100 of the earlier file) and the vault's one memory.
    assert memory["entries"] == 201
    assert head["learned"]["total"] == 203 and head["since"]["learned"] == 203

    words: list[str] = []
    before = None
    while True:
        params: dict[str, Any] = {"track": "learned", "loop": "memory", "limit": 100}
        if before is not None:
            params["before_ms"] = before
        page = world.http.get("/api/learning-book", params=params).json()["learned"]
        words += [row["what"] for row in page["entries"]]
        before = page["next_before_ms"]
        if before is None:
            break
    assert len(words) == len(set(words)) == 201
    assert words[:2] == ["Prefers short answers.", "note 99"]
    assert words[-1] == "older note 50"


def test_the_route_filters_by_loop_and_refuses_one_it_does_not_know(world) -> None:
    body = world.http.get("/api/learning-book", params={"loop": "folio"}).json()
    assert [head["loop"] for head in body["loops"]] == list(LOOPS)
    assert {row["loop"] for row in rows(body).values()} == {"folio"}
    assert body["changed"] == {"entries": [], "total": 0, "next_before_ms": None}
    assert world.http.get("/api/learning-book", params={"loop": "goals"}).status_code == 422


def test_lock_and_each_loops_button_are_the_loops_own_routes(world) -> None:
    def book() -> dict[str, Any]:
        return world.http.get("/api/learning-book").json()

    kept = next(
        r for r in rows(book()).values() if r["facts"].get("change", {}).get("target") == SCORE
    )
    assert kept["actions"]["lock"]["locked"] is False
    assert call(world.http, kept["actions"]["lock"]).json()["locked"] is True
    locked = rows(book())[kept["id"]]
    assert locked["state"] == "locked" and locked["actions"]["lock"]["locked"] is True
    assert world.box.registry.locks()[0]["target"] == SCORE
    assert call(world.http, locked["actions"]["lock"]).json()["locked"] is False
    assert rows(book())[kept["id"]]["state"] == "in_effect"

    heads = {head["loop"]: head for head in book()["loops"]}
    for name in ("self_build", "self_improvement", "folio"):
        assert call(world.http, heads[name]["control"]).status_code == 200
    stopped = {head["loop"]: head for head in book()["loops"]}
    assert [stopped[name]["state"] for name in LOOPS] == [
        "running",
        "paused",
        "paused",
        "stopped",
    ]
    assert all(
        stopped[name]["control"]["body"] == {"paused": False}
        for name in ("self_build", "self_improvement", "folio")
    )
