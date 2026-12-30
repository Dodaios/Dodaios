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
from dodaios.society.notebook import identity as notebook_identity
from dodaios.ui.web import folio_routes, learning_book_routes, self_build_routes, soul_routes
from dodaios.ui.web.folio_routes import router as folio_router
from dodaios.ui.web.personal_memory_routes import router as memory_router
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
        memory_router,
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
    store.keep_merged("run", "c1", project="p1", commands=["pytest tests/db"], trigger="db/")
    # Passed by a change that was never merged: it judges nothing, so the book leaves it out.
    store.note_check("p1", "pytest tests/extra", trigger="extra/", origin="closed-run")
    app.state.folio = FakeFolio(store)

    yield SimpleNamespace(
        http=TestClient(app),
        app=app,
        builds=builds,
        build=build,
        removed=removed,
        box=box,
        store=store,
        vault=vault,
    )
    builds.ledger.close()
    box.close()


def rows(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["id"]: r for track in ("learned", "changed") for r in body[track]["entries"]}


#: What the person's window sends with a request (``control_auth.person_at_window``).
AT_THE_WINDOW = {"Sec-Fetch-Site": "same-origin"}


def call(http: TestClient, action: dict[str, Any]) -> Any:
    """Do what the page does with an entry's action: call the loop's own route."""
    assert action["method"] in ("POST", "PUT")
    return http.request(
        action["method"], action["path"], json=action["body"] or {}, headers=AT_THE_WINDOW
    )


def book(http: TestClient, **params: Any) -> dict[str, Any]:
    return http.get("/api/learning-book", params=params).json()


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
    (check,) = [r for r in found.values() if r["kind"] == "check"]
    assert check["what"] == "pytest tests/db" and check["at_ms"] > 0
    assert check["state"] == "in_effect" and check["expected"]["trigger"] == "db/"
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


def test_a_check_kept_without_the_date_of_its_merge_is_dated_when_it_was_noted(
    world, tmp_path: Path
) -> None:
    """An older version keeps a check while this one has ``folio.db`` open: its row carries
    no date of the merge (``kept_ms`` 0) until the next open dates it. The book dates it
    when it was noted meanwhile, not at 0."""
    import sqlite3

    older = sqlite3.connect(tmp_path / "folio.db")
    older.execute(
        "INSERT INTO checks (id, project, command, state, created_ms) VALUES"
        " ('old', 'p1', 'pytest tests/old', 'active', 1234567)"
    )
    older.commit()
    older.close()
    found = rows(world.http.get("/api/learning-book").json())
    assert found["folio:check:old"]["at_ms"] == 1234567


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
    for name in LOOPS:
        assert call(world.http, heads[name]["control"]).status_code == 200
    stopped = {head["loop"]: head for head in book()["loops"]}
    assert [stopped[name]["state"] for name in LOOPS] == [
        "paused",
        "paused",
        "paused",
        "stopped",
    ]
    assert all(
        stopped[name]["control"]["body"] == {"paused": False}
        for name in ("self_build", "self_improvement", "folio")
    )
    assert stopped["memory"]["control"]["body"] == {}


def test_the_memorys_button_is_the_memory_pages_pause_and_the_book_follows_it(world) -> None:
    """Paused on the Memory page, the book says so; its one button resumes it there."""

    def memory_head() -> dict[str, Any]:
        return next(h for h in book(world.http)["loops"] if h["loop"] == "memory")

    assert memory_head()["state"] == "running"
    assert world.http.put("/api/memory/vault/pause", json={"minutes": 60}).status_code == 200
    paused = memory_head()
    assert (paused["state"], paused["control"]) == (
        "paused",
        {"method": "PUT", "path": "/api/memory/vault/pause", "body": {}},
    )
    assert book(world.http)["loops"][0]["state"] == "paused"
    assert call(world.http, paused["control"]).json() == {"paused": False, "until": None}
    assert memory_head()["state"] == "running" and world.vault.learning_paused_until() is None
    # Pause from the book pauses until the person resumes, as Pause does for the other loops.
    call(world.http, memory_head()["control"])
    assert world.vault.learning_paused_until() == "forever"


def test_a_memory_the_vault_ended_or_replaced_is_listed_once_and_archived(world) -> None:
    vault = world.vault
    hamburg = vault.remember(
        "Lives in Hamburg.", "profile", origin="inferred", source={"evidence": "I live in Hamburg"}
    ).memory
    coffee = vault.remember(
        "Drinks coffee black.", "preference", origin="inferred", source={"evidence": "black"}
    ).memory
    assert vault.invalidate(coffee.id, reason="quit coffee")
    berlin = vault.supersede(hamburg.id, "Lives in Berlin.", origin="inferred").memory
    learned = book(world.http, loop="memory", track="learned")["learned"]["entries"]
    found = {row["what"]: row for row in learned}

    assert sorted(row["what"] for row in learned) == sorted(
        ["Prefers short answers.", "Lives in Hamburg.", "Drinks coffee black.", "Lives in Berlin."]
    )
    assert found["Lives in Berlin."]["state"] == "in_effect"
    assert found["Lives in Berlin."]["source"]["ref"] == berlin.id
    for ended in ("Lives in Hamburg.", "Drinks coffee black."):
        assert found[ended]["state"] == "archived" and found[ended]["ended_ms"] > 0
        assert found[ended]["ended_ms"] >= found[ended]["at_ms"]
    # Why it was written stays with it.
    assert found["Lives in Hamburg."]["source"]["evidence"] == "I live in Hamburg"


@pytest.mark.parametrize("ending", ["invalidate", "supersede"])
def test_a_memory_learned_long_ago_and_ended_now_is_listed_and_counted_as_new(
    world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    now = ["2026-02-01T08:00:00+00:00"]
    vault = MemoryVault(tmp_path / "clocked.db", clock=lambda: now[0])
    monkeypatch.setattr(vault_runtime, "active", lambda: vault)
    old = vault.remember("Works from Lisbon.", "profile", origin="inferred").memory
    # Later rows of the audit log push the memory's own add out of what the book reads.
    monkeypatch.setattr(learning_book_routes, "_VAULT_AUDIT_ROWS", 3)
    for pinned in (True, False, True):
        vault.pin(old.id, pinned=pinned)
    look = int(datetime(2026, 3, 1, tzinfo=UTC).timestamp() * 1000)
    now[0] = "2026-03-02T08:00:00+00:00"
    if ending == "invalidate":
        # "I left Lisbon in mid-February": true until then, recorded today.
        assert vault.invalidate(old.id, reason="moved", when="2026-02-15T00:00:00+00:00")
    else:
        vault.supersede(old.id, "Works from Porto.", origin="inferred")

    found = book(world.http, since_ms=look, loop="memory")
    entries = {row["what"]: row for row in found["learned"]["entries"]}
    ended = entries.pop("Works from Lisbon.")
    assert ended["state"] == "archived"
    assert ended["at_ms"] == int(datetime(2026, 2, 1, 8, tzinfo=UTC).timestamp() * 1000)
    # Dated when the vault recorded the end, not when the fact stopped being true:
    # that is when the book changed, so that is what is new since the last look.
    assert ended["ended_ms"] == int(datetime(2026, 3, 2, 8, tzinfo=UTC).timestamp() * 1000)
    replaced = {"invalidate": [], "supersede": ["Works from Porto."]}[ending]
    assert sorted(entries) == replaced
    # Learned before the last look, ended after it: news; and so is its replacement.
    assert found["since"]["learned"] == 1 + len(replaced)
    vault.close()


def test_a_memory_copied_in_from_another_store_is_not_listed(world) -> None:
    """The calendar's and an import's copies were not learned (as on the profile)."""
    vault = world.vault
    dentist = vault.remember(
        "Dentist on Friday at 10.",
        "ephemeral",
        origin="imported",
        source={"via": "calendar"},
        valid_to=(datetime.now(UTC) + timedelta(days=3)).isoformat(),
    ).memory
    assert vault.invalidate(dentist.id, reason="the event was cancelled")
    learned = book(world.http, loop="memory")["learned"]["entries"]
    assert [row["what"] for row in learned] == ["Prefers short answers."]


def test_the_notebooks_entry_added_then_removed_is_one_archived_row(
    world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "notebooks"
    folder.mkdir()
    words = "The staging server is called orion."
    lines = [
        {
            "ts": "2026-03-01T08:00:00+00:00",
            "target": "memory",
            "operation": "add",
            "entry_id": "",
            "before": "",
            "after": words,
            "evidence": "orion is staging",
        },
        {"ts": "2026-03-01T09:00:00+00:00", "operation": "review", "outcome": "answered"},
        {
            "ts": "2026-03-02T08:00:00+00:00",
            "target": "memory",
            "operation": "remove",
            "entry_id": notebook_identity(words),
            "before": words,
            "after": "",
            "evidence": "",
        },
    ]
    (folder / notebook.LEDGER_NAME).write_text(
        "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8"
    )
    monkeypatch.setattr(soul_routes, "_notebook_folder", lambda config: folder)
    learned = book(world.http, loop="memory")["learned"]["entries"]
    orion = [row for row in learned if row["what"] == words]
    assert len(orion) == 1
    assert orion[0]["state"] == "archived"
    assert orion[0]["source"]["evidence"] == "orion is staging"
    assert orion[0]["ended_ms"] == int(datetime(2026, 3, 2, 8, tzinfo=UTC).timestamp() * 1000)


def test_a_change_taken_back_keeps_its_evidence_and_says_who_took_it_back(world) -> None:
    from dodaios.rsi.gate.evidence import Effect, Evidence, Verdict

    before = {
        r["facts"]["change"]["target"]: r
        for r in book(world.http)["changed"]["entries"]
        if r["loop"] == "self_improvement"
    }
    kept, trial = before[SCORE], before[LIMIT]
    look = int(datetime.now(UTC).timestamp() * 1000) - 1

    # The person takes the kept one back from the book; the gate takes the one on trial
    # back by itself when its second measurement, on other tasks, does not hold.
    assert call(world.http, kept["actions"]["take_back"]).status_code == 200
    world.box.registry.settle(
        trial["source"]["ref"],
        Evidence(
            Verdict.REJECT,
            target=Effect("recall", -0.08, -0.12, -0.03, 140),
            split="guard",
            reason="did not hold on new tasks",
        ),
    )
    after = book(world.http, since_ms=look)
    found = {r["id"]: r for r in after["changed"]["entries"]}
    by_person, by_itself = found[kept["id"]], found[trial["id"]]

    for was, now in ((kept, by_person), (trial, by_itself)):
        assert now["state"] == "taken_back"
        assert now["at_ms"] == was["at_ms"]  # it stays where it went into effect
        assert now["expected"] == was["expected"] and now["expected"]["n"] > 0
        assert now["source"]["count"] == was["source"]["count"]
        assert now["facts"]["change"]["after"] == was["facts"]["change"]["after"]
        assert now["ended_ms"] > look
    assert by_person["observed"] == kept["observed"]  # what it did before it was taken back
    assert by_itself["observed"]["verdict"] == "reject" and by_itself["observed"]["n"] == 140
    assert (by_person["ended_by"], by_itself["ended_by"]) == ("person", "assistant")
    # Both endings are news since the last look, though neither row moved in time.
    assert after["since"]["changed"] == 2


def test_a_change_taken_back_stays_listed_however_many_rows_came_after_it(
    world, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Taken-back changes are read by their state, the latest taken back first."""
    entries = {
        r["facts"]["change"]["target"]: r
        for r in book(world.http)["changed"]["entries"]
        if r["loop"] == "self_improvement"
    }
    older, newer = entries[SCORE], entries[LIMIT]  # made in that order
    assert call(world.http, newer["actions"]["take_back"]).status_code == 200
    # The book reads one taken-back change: the newer one was made later, the older one
    # was taken back later. It must be the one just taken back.
    monkeypatch.setattr(learning_book_routes, "_CHANGE_ROWS", 1)
    assert call(world.http, older["actions"]["take_back"]).status_code == 200
    found = {r["id"]: r for r in book(world.http)["changed"]["entries"]}
    assert found[older["id"]]["state"] == "taken_back"


def test_a_change_taken_back_twice_is_dated_and_named_by_the_last_time(world) -> None:
    """A how-to note the memory ended came back there; the person then took it back."""
    from dodaios.rsi import adopt
    from dodaios.self_change.surfaces import State as ChangeState
    from dodaios.self_change.surfaces import Surface

    registry = world.box.registry
    ended_in_memory: list[str] = []
    registry.register_reverter(adopt.PREFIX, lambda change: ended_in_memory.append(change.ref))
    ref = f"{adopt.PREFIX}m-howto"

    def note(state: ChangeState) -> Any:
        return registry.note_external(
            surface=Surface.LESSON, ref=ref, title="a how-to note", state=state, author=adopt.AUTHOR
        )

    change = note(ChangeState.LIVE)
    note(ChangeState.REVERTED)  # the note ended in the memory: closed by the assistant
    note(ChangeState.LIVE)  # and came back there
    row = next(r for r in book(world.http)["changed"]["entries"] if r["source"]["ref"] == change.id)
    assert row["state"] == "in_effect"
    assert call(world.http, row["actions"]["take_back"]).status_code == 200
    assert ended_in_memory == [ref]

    last = [m for m in registry.store.history(change.id) if m["dst"] == "reverted"][-1]
    (taken,) = (
        r for r in book(world.http)["changed"]["entries"] if r["source"]["ref"] == change.id
    )
    assert (taken["state"], taken["ended_by"]) == ("taken_back", "person")
    assert taken["ended_ms"] == last["ts_ms"]


def test_a_build_that_never_went_live_is_not_listed(world) -> None:
    ledger = world.builds.ledger
    old = ledger.open_case(Kind.SKILL, "old", "Old proposal an earlier version left", case="x")
    # An older version's ledger held proposals; the app archives them when it starts.
    with ledger._lock:
        ledger._conn.execute("UPDATE builds SET state='proposed' WHERE id=?", (old.id,))
        ledger._conn.commit()
    assert [r.id for r in world.builds.retire_proposals()] == [old.id]
    dropped = ledger.open_case(Kind.SKILL, "dropped", "Undone while it was being built", case="y")
    ledger.set_state(dropped.id, State.UNDONE)

    changed = {r["id"] for r in book(world.http)["changed"]["entries"]}
    assert f"self_build:{old.id}" not in changed
    assert f"self_build:{dropped.id}" not in changed
    assert f"self_build:{world.build.id}" in changed
