"""``GET /api/learning-book`` over the loops' real stores, and "Take back" from the book.

The four loops are small real ones in a temp folder: a memory vault, a
self-build ledger, the self-improvement sandbox two rounds in, and a
``folio.db``. Nothing asks a model and nothing reaches the network.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import dodaios.folio as folio_package
import dodaios.self_build as self_build_package
from dodaios.core import swr_cache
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
    running = object()  # the learning loop runs: one loop, as in the app
    monkeypatch.setattr(notebook, "active", lambda: running)
    # The route's cache lives as long as the process: no answer of another test's world.
    learning_book_routes._BOOK_SWR.invalidate()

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
    for _ in range(10):  # a cursor that never moves on fails, never hangs
        params: dict[str, Any] = {"track": "learned", "loop": "memory", "limit": 100}
        if before is not None:
            params["before_ms"] = before
        page = world.http.get("/api/learning-book", params=params).json()["learned"]
        words += [row["what"] for row in page["entries"]]
        before = page["next_before_ms"]
        if before is None:
            break
    else:
        pytest.fail("paging never ended")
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


def _counted_reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """One item per time the route read the loops rather than answer from its cache."""
    reads: list[int] = []
    read = learning_book_routes.readers

    def counted(request: Any) -> Any:
        reads.append(1)
        return read(request)

    monkeypatch.setattr(learning_book_routes, "readers", counted)
    return reads


def test_the_same_question_again_is_answered_from_the_cache_at_the_time_it_is_asked(
    world, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing changed: the loops are read once (ADR-0049), and the answer's clock is now."""
    reads = _counted_reads(monkeypatch)
    first = book(world.http, since_ms=0)
    later = first["now_ms"] + 10 * 60_000
    monkeypatch.setattr(learning_book_routes, "time", SimpleNamespace(time=lambda: later / 1000))
    again = book(world.http, since_ms=0)
    assert len(reads) == 1
    assert again["now_ms"] == later  # its rows read "x minutes ago" against this request
    assert {**again, "now_ms": 0} == {**first, "now_ms": 0}
    book(world.http, since_ms=0, track="learned")  # another question is read anew
    assert len(reads) == 2


#: Long after anything the world wrote.
_LATER_MS = int(datetime(2100, 1, 1, tzinfo=UTC).timestamp() * 1000)

#: Each parameter of ``GET /api/learning-book``: a value, another one, and whether an
#: answer is the one to that other value. A parameter the route gains needs its line here.
_ANOTHER_VALUE: dict[str, tuple[Any, Any, Callable[[dict[str, Any]], bool]]] = {
    "since_ms": (
        0,
        _LATER_MS,
        lambda body: body["since"] == {"since_ms": _LATER_MS, "learned": 0, "changed": 0},
    ),
    "before_ms": (
        None,
        1,
        lambda body: body["learned"]["entries"] == body["changed"]["entries"] == [],
    ),
    "track": (None, "learned", lambda body: body["changed"] is None),
    "loop": (None, "memory", lambda body: {r["loop"] for r in rows(body).values()} == {"memory"}),
    "limit": (
        None,
        1,
        lambda body: (
            body["page_size"] == 1 and len(body["changed"]["entries"]) < body["changed"]["total"]
        ),
    ),
}


@pytest.mark.parametrize(
    "name",
    [
        name
        for name in inspect.signature(learning_book_routes.get_book).parameters
        if name != "request"
    ],
)
def test_a_question_that_differs_in_any_one_parameter_is_read_anew_and_then_cached(
    world, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Every parameter the route takes is part of its cache key: another value is
    another question, read anew and answered for that value, and each question
    asked again is answered from the cache."""
    assert name in _ANOTHER_VALUE, f"the route takes {name!r}: say how another value shows"
    first, other, answers_other = _ANOTHER_VALUE[name]
    reads = _counted_reads(monkeypatch)

    def ask(value: Any) -> dict[str, Any]:
        return {**book(world.http, **({} if value is None else {name: value})), "now_ms": 0}

    one = ask(first)
    assert ask(first) == one and len(reads) == 1
    two = ask(other)
    assert len(reads) == 2
    assert answers_other(two) and not answers_other(one)
    assert ask(other) == two and ask(first) == one and len(reads) == 2


async def _refreshed() -> None:
    """The cache's read in the background, if one began, has ended (run on the app's loop)."""
    await asyncio.gather(*learning_book_routes._BOOK_SWR._bg_tasks)


@pytest.mark.parametrize(
    ("age_s", "states", "read"),
    [
        (19.999, ["in_effect", "in_effect"], 1),  # young: served, nothing read
        (20.0, ["in_effect", "archived"], 2),  # served once more while it is read again
        (599.999, ["in_effect", "archived"], 2),
        (600.0, ["archived", "archived"], 2),  # too old to serve: read first
    ],
)
def test_what_changes_with_the_clock_alone_is_read_once_the_answer_is_20_seconds_old(
    world,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    age_s: float,
    states: list[str],
    read: int,
) -> None:
    """docs/learning-book.md: a memory whose end date passes changes no store, so it
    waits for the cache. An answer 20 seconds old is served once more while the book
    is read again; one ten minutes old is not served at all."""
    now = ["2026-03-01T08:00:00+00:00"]
    vault = MemoryVault(tmp_path / "clocked.db", clock=lambda: now[0])
    monkeypatch.setattr(vault_runtime, "active", lambda: vault)
    vault.remember(
        "Is in a meeting until nine.",
        "profile",
        origin="inferred",
        valid_to="2026-03-01T09:00:00+00:00",
    )
    clock = [1000.0]  # the cache's own clock
    monkeypatch.setattr(swr_cache, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    reads = _counted_reads(monkeypatch)

    with world.http as http:

        def state() -> str:
            (row,) = book(http, loop="memory", track="learned")["learned"]["entries"]
            assert row["what"] == "Is in a meeting until nine."
            http.portal.call(_refreshed)
            return str(row["state"])

        assert state() == "in_effect" and len(reads) == 1
        now[0] = "2026-03-01T10:00:00+00:00"  # its end passed; nothing was written
        clock[0] += age_s
        assert [state(), state()] == states
    assert len(reads) == read
    vault.close()


def _learned(body: dict[str, Any]) -> set[str]:
    return {row["what"] for row in body["learned"]["entries"]}


def _ledger_add(folder: Path, words: str, evidence: str = "") -> None:
    """The learning ledger's line for a review that added ``words`` to MEMORY.md."""
    line = {"ts": "2026-03-01T08:00:00+00:00", "target": "memory", "operation": "add"}
    with (folder / notebook.LEDGER_NAME).open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps({**line, "before": "", "after": words, "evidence": evidence}) + "\n"
        )


#: Whether an answer of the book shows the change just made.
Seen = Callable[[dict[str, Any]], bool]


def _a_memory(at: SimpleNamespace) -> Seen:
    at.world.vault.remember("Drinks tea.", "preference", origin="inferred")
    return lambda body: "Drinks tea." in _learned(body)


def _a_notebook_line(at: SimpleNamespace) -> Seen:
    _ledger_add(at.folder, "Uses a standing desk.")
    return lambda body: "Uses a standing desk." in _learned(body)


def _learning_off(at: SimpleNamespace) -> Seen:
    at.monkeypatch.setattr(notebook, "active", lambda: None)  # switched off in the settings
    return lambda body: body["loops"][LOOPS.index("memory")]["state"] == "stopped"


def _a_build(at: SimpleNamespace) -> Seen:
    ledger = at.world.builds.ledger
    build = ledger.open_case(Kind.SKILL, "daily", "A daily digest", case="asked 3 times")
    ledger.attach_artefact(build.id, {"type": "skill", "id": "daily-digest"}, {})
    ledger.set_state(build.id, State.TRIAL)
    return lambda body: f"self_build:{build.id}" in rows(body)


def _a_change_taken_back(at: SimpleNamespace) -> Seen:
    from dodaios.rsi.gate.evidence import Effect, Evidence, Verdict

    changes = at.before["changed"]["entries"]
    trial = next(r for r in changes if r["facts"].get("change", {}).get("target") == LIMIT)
    at.world.box.registry.settle(  # the gate's second measurement did not hold
        trial["source"]["ref"],
        Evidence(
            Verdict.REJECT,
            target=Effect("recall", -0.08, -0.12, -0.03, 140),
            split="guard",
            reason="did not hold on new tasks",
        ),
    )
    return lambda body: rows(body)[trial["id"]]["state"] == "taken_back"


def _a_folio_lesson(at: SimpleNamespace) -> Seen:
    at.world.store.add_lesson("p1", "Write the rollback before the migration.")
    return lambda body: "Write the rollback before the migration." in _learned(body)


@pytest.mark.parametrize(
    "change",
    [_a_memory, _a_notebook_line, _learning_off, _a_build, _a_change_taken_back, _a_folio_lesson],
    ids=lambda change: change.__name__.strip("_"),
)
def test_a_change_in_any_store_the_book_reads_is_seen_on_the_next_read(
    world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: Callable[..., Seen]
) -> None:
    """The cache answers while nothing changed, and never past a change of one store
    alone, made where its loop makes it rather than through the book."""
    folder = tmp_path / "notebooks"
    folder.mkdir()
    _ledger_add(folder, "Prefers mornings.")
    monkeypatch.setattr(soul_routes, "_notebook_folder", lambda config: folder)
    reads = _counted_reads(monkeypatch)
    before = book(world.http)
    assert {**book(world.http), "now_ms": 0} == {**before, "now_ms": 0} and len(reads) == 1
    seen = change(
        SimpleNamespace(world=world, before=before, folder=folder, monkeypatch=monkeypatch)
    )
    assert not seen(before)
    assert seen(book(world.http)) and len(reads) == 2


@pytest.mark.parametrize("name", LOOPS)
def test_each_loops_button_alone_is_seen_on_the_next_read(
    world, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """A loop keeps its stop in its own store (Self-improvement in ``bench.db``, not in
    the registry); the book's next answer says so."""
    reads = _counted_reads(monkeypatch)

    def head() -> dict[str, Any]:
        return next(h for h in book(world.http)["loops"] if h["loop"] == name)

    running = head()
    assert running["state"] == "running" and head() == running and len(reads) == 1
    assert call(world.http, running["control"]).status_code == 200
    assert head()["state"] == ("stopped" if name == "self_improvement" else "paused")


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


def test_a_memory_learned_with_an_end_already_past_reads_at_when_it_was_learned(
    world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The learner keeps the end a conversation gives a fact (``memory.vault.reconcile``):
    learned today, true until 2020. The book learned it today: newest first, and
    new since the last look."""
    now = ["2026-03-01T08:00:00+00:00"]
    vault = MemoryVault(tmp_path / "clocked.db", clock=lambda: now[0])
    monkeypatch.setattr(vault_runtime, "active", lambda: vault)
    vault.remember("Lives in Hamburg.", "profile", origin="inferred")
    now[0] = "2026-03-05T08:00:00+00:00"
    vault.remember(
        "Worked at Acme.", "profile", origin="inferred", valid_to="2020-01-01T00:00:00+00:00"
    )
    look = int(datetime(2026, 3, 3, tzinfo=UTC).timestamp() * 1000)
    body = book(world.http, loop="memory", since_ms=look)
    learned = body["learned"]["entries"]
    assert [r["what"] for r in learned] == ["Worked at Acme.", "Lives in Hamburg."]
    assert learned[0]["state"] == "archived"
    assert learned[0]["ended_ms"] == int(datetime(2020, 1, 1, tzinfo=UTC).timestamp() * 1000)
    assert body["since"]["learned"] == 1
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


HOW_TO = "The calendar tool needs the date as 2026-03-14, not as 14 March."


def _how_to(vault: MemoryVault, registry: Any, words: str = HOW_TO) -> Any:
    """A how-to the assistant wrote for itself, adopted by the registry's nightly sync."""
    from dodaios.rsi import adopt
    from dodaios.self_change.wiring import _revert_lesson

    registry.register_reverter(adopt.PREFIX, _revert_lesson)
    note = vault.remember(
        words,
        "procedural",
        origin="inferred",
        source={"note": "how_to", "trigger": "a tool failed"},
    ).memory
    assert adopt.how_tos(registry, vault) == {"adopted": 1, "closed": 0}
    return note


def _notes(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        r
        for track in ("learned", "changed")
        for r in body[track]["entries"]
        if r["what"] == HOW_TO or r["kind"] == "note"
    ]


def test_a_how_to_is_listed_once_and_take_back_ends_it_as_self_improvement_does(world) -> None:
    """The note is the memory's, under Learned; the registry's entry for it is not a
    second row, and its Undo is the note's "Take back"."""
    registry = world.box.registry
    note = _how_to(world.vault, registry)
    body = book(world.http, since_ms=0)
    (row,) = _notes(body)
    assert (row["id"], row["track"], row["kind"]) == (f"memory:{note.id}", "learned", "note")
    assert row["state"] == "in_effect"
    change = registry.store.by_ref(f"lesson:{note.id}")
    assert row["actions"]["take_back"]["path"] == f"/api/self-improvement/changes/{change.id}/undo"
    # Counted once since the last look, and not among Self-improvement's entries.
    heads = {h["loop"]: h for h in body["loops"]}
    assert all(r["source"]["ref"] != change.id for r in body["changed"]["entries"])
    learned_before = body["since"]["learned"]

    # The vault records whole seconds: the last look is just before this one began.
    look = int(datetime.now(UTC).timestamp()) * 1000 - 1
    assert call(world.http, row["actions"]["take_back"]).status_code == 200
    # The same effect as Undo on the Self-improvement page: ended in the memory, reverted there.
    assert not world.vault.get(note.id).is_current(world.vault.now())
    assert registry.store.get(change.id).state.value == "reverted"
    after = book(world.http, since_ms=look)
    (taken,) = _notes(after)
    assert (taken["state"], taken["ended_by"]) == ("taken_back", "person")
    assert taken["actions"]["take_back"] is None and taken["ended_ms"] > look
    # Still one row, in the same loop's count; its ending is news since the last look.
    assert {h["loop"]: h["entries"] for h in after["loops"]} == {
        name: heads[name]["entries"] for name in heads
    }
    assert body["learned"]["total"] == after["learned"]["total"]
    assert learned_before >= 1 and after["since"]["learned"] >= 1


@pytest.mark.parametrize("how", ["end", "forget"])
def test_a_how_to_ended_on_the_memory_page_is_never_said_to_be_taken_back_by_the_assistant(
    world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """The registry's sync closes the entry of a note gone from the memory as the
    memory learner, a night later. That is bookkeeping: the book names nobody, and
    dates the end when the memory recorded it."""
    from dodaios.rsi import adopt

    now = ["2026-03-01T08:00:00+00:00"]
    vault = MemoryVault(tmp_path / "clocked.db", clock=lambda: now[0])
    monkeypatch.setattr(vault_runtime, "active", lambda: vault)
    registry = world.box.registry
    note = _how_to(vault, registry)
    now[0] = "2026-03-02T08:00:00+00:00"
    if how == "end":
        response = world.http.post(f"/api/memory/vault/items/{note.id}/end", headers=AT_THE_WINDOW)
    else:
        response = world.http.delete(f"/api/memory/vault/items/{note.id}", headers=AT_THE_WINDOW)
    assert response.status_code == 200
    assert adopt.how_tos(registry, vault) == {"adopted": 0, "closed": 1}  # the next night
    moves = registry.store.history(registry.store.by_ref(f"lesson:{note.id}").id)
    assert moves[-1]["actor"] == adopt.AUTHOR

    notes = _notes(book(world.http))
    if how == "forget":
        assert notes == []  # forgotten: erased from the memory, so from the book too
        vault.close()
        return
    (row,) = notes
    assert (row["state"], row["ended_by"]) == ("archived", "")
    assert row["ended_ms"] == int(datetime(2026, 3, 2, 8, tzinfo=UTC).timestamp() * 1000)
    assert row["actions"]["take_back"] is None
    vault.close()


def test_a_how_to_taken_back_twice_is_named_by_the_last_time(world) -> None:
    """The registry's sync closed the note's entry once and adopted it again; the
    person then took it back from the book."""
    from dodaios.self_change.surfaces import State as ChangeState

    registry = world.box.registry
    note = _how_to(world.vault, registry)
    change = registry.store.by_ref(f"lesson:{note.id}")
    registry.store.move(change.id, ChangeState.REVERTED, actor="memory-learner", note="gone")
    registry.store.move(change.id, ChangeState.LIVE, actor="memory-learner", note="back")
    (row,) = _notes(book(world.http))
    assert row["state"] == "in_effect" and row["actions"]["take_back"] is not None
    assert call(world.http, row["actions"]["take_back"]).status_code == 200
    (taken,) = _notes(book(world.http))
    assert (taken["state"], taken["ended_by"]) == ("taken_back", "person")
    # Dated when the memory ended it, which the registry's Undo did.
    (ended,) = (
        r
        for r in world.vault.audit_log()
        if r["action"] == "invalidate" and r["memory_id"] == note.id
    )
    assert taken["ended_ms"] == int(datetime.fromisoformat(ended["at"]).timestamp() * 1000)


def everything(http: TestClient) -> list[dict[str, Any]]:
    """Every entry of both tracks, paged back in time as "Show earlier entries" does."""
    found: list[dict[str, Any]] = []
    for track in ("learned", "changed"):
        before = None
        for _ in range(10):  # a cursor that never moves on fails, never hangs
            params: dict[str, Any] = {"track": track, "limit": 100}
            if before is not None:
                params["before_ms"] = before
            page = book(http, **params)[track]
            found += page["entries"]
            before = page["next_before_ms"]
            if before is None:
                break
        else:
            pytest.fail("paging never ended")
    return found


def test_a_how_to_older_than_the_vaults_read_window_is_still_the_memorys_note(world) -> None:
    """A how-to stays in effect for months while newer memories, pins and labels fill
    the vault's audit log. What Self-improvement keeps about it is never dropped: the
    memory reads the note by its id, and it is listed once, under Learned, with its
    Take back, and counted with the memory's entries. Taken back, it says by whom."""
    vault, registry = world.vault, world.box.registry
    note = _how_to(vault, registry)
    change = registry.store.by_ref(f"lesson:{note.id}")
    other = vault.remember("Something else.", "profile", origin="inferred").memory

    def push_out_of_the_window() -> None:
        for i in range(learning_book_routes._VAULT_AUDIT_ROWS):
            vault.pin(other.id, pinned=i % 2 == 0)

    push_out_of_the_window()
    for i in range(learning_book_routes._MEMORY_ROWS + 5):
        vault.remember(f"Fact number {i}.", "profile", origin="inferred")
    assert note.id not in {r["id"] for r in learning_book_routes._vault_memories(vault)}

    body = book(world.http)
    listed = everything(world.http)
    (row,) = [r for r in listed if r["what"] == HOW_TO or r["kind"] == "note"]
    assert (row["id"], row["track"], row["state"]) == (f"memory:{note.id}", "learned", "in_effect")
    assert row["actions"]["take_back"]["path"] == f"/api/self-improvement/changes/{change.id}/undo"
    assert all(r["source"]["ref"] != change.id for r in listed)
    memory = next(h for h in body["loops"] if h["loop"] == "memory")
    assert memory["entries"] == learning_book_routes._MEMORY_ROWS + 1
    assert body["unreadable"] == []

    assert call(world.http, row["actions"]["take_back"]).status_code == 200
    push_out_of_the_window()  # the row that ended it falls out of the window as well
    (taken,) = [r for r in everything(world.http) if r["id"] == row["id"]]
    assert (taken["state"], taken["ended_by"]) == ("taken_back", "person")
    (ended,) = (
        r for r in vault.audit_log() if r["action"] == "invalidate" and r["memory_id"] == note.id
    )
    assert taken["ended_ms"] == int(datetime.fromisoformat(ended["at"]).timestamp() * 1000)

    # Forgotten: erased from the memory, so from the book, and not listed from the registry.
    assert vault.forget(note.id) == 1
    assert not [r for r in everything(world.http) if r["what"] == HOW_TO or r["kind"] == "note"]


def test_every_how_to_older_than_the_vaults_read_window_is_listed(world) -> None:
    """The memory reads all the notes the registry keeps by their ids, not only the first."""
    vault, registry = world.vault, world.box.registry
    words = [HOW_TO, "Pass dates as ISO.", "Quote paths that hold a space."]
    notes = {note.id: note for note in (_how_to(vault, registry, said) for said in words)}
    other = vault.remember("Something else.", "profile", origin="inferred").memory
    for i in range(learning_book_routes._VAULT_AUDIT_ROWS):
        vault.pin(other.id, pinned=i % 2 == 0)
    assert not set(notes) & {r["id"] for r in learning_book_routes._vault_memories(vault)}

    listed = {r["source"]["ref"]: r for r in everything(world.http) if r["kind"] == "note"}
    assert sorted(listed) == sorted(notes)
    for memory_id, row in listed.items():
        change = registry.store.by_ref(f"lesson:{memory_id}")
        assert (row["what"], row["state"]) == (notes[memory_id].text, "in_effect")
        assert row["actions"]["take_back"]["path"] == (
            f"/api/self-improvement/changes/{change.id}/undo"
        )
    memory = next(h for h in book(world.http)["loops"] if h["loop"] == "memory")
    assert memory["entries"] == len(notes)


def _out_of_the_window(world, words: list[str]) -> list[str]:
    """How-tos the registry keeps, written before 1,000 newer audit rows: none in the window."""
    vault = world.vault
    ids = [_how_to(vault, world.box.registry, said).id for said in words]
    other = vault.remember("Something else.", "profile", origin="inferred").memory
    for i in range(learning_book_routes._VAULT_AUDIT_ROWS):
        vault.pin(other.id, pinned=i % 2 == 0)
    assert not set(ids) & {r["id"] for r in learning_book_routes._vault_memories(vault)}
    return ids


def _self_improvement(world, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    """Self-improvement readable, switched off, or failing on every read."""
    from dodaios.rsi import overview

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise OSError("database disk image is malformed")

    if how == "switched_off":
        world.app.state.self_improvement = None
    elif how == "unreadable":
        monkeypatch.setattr(overview, "build", broken)
    learning_book_routes._BOOK_SWR.invalidate()  # a broken read changes no store


def _memory_head(body: dict[str, Any]) -> int:
    return next(h["entries"] for h in body["loops"] if h["loop"] == "memory")


@pytest.mark.parametrize("how", ["switched_off", "unreadable"])
def test_a_how_to_older_than_the_window_is_listed_whatever_self_improvements_state(
    world, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """The memory lists every how-to it holds in effect from its own read. With
    Self-improvement switched off or unreadable, one older than the vault's read
    window is still listed, in effect, without the Take back only Self-improvement
    offers, and counted with the memory's entries as before."""
    (note_id,) = _out_of_the_window(world, [HOW_TO])
    note = world.vault.get(note_id)
    before = book(world.http, since_ms=0)

    _self_improvement(world, monkeypatch, how)
    body = book(world.http, since_ms=0)
    assert body["unreadable"] == ["self_improvement"]
    (row,) = [r for r in everything(world.http) if r["kind"] == "note"]
    assert (row["id"], row["what"], row["state"]) == (f"memory:{note_id}", HOW_TO, "in_effect")
    assert row["actions"]["take_back"] is None and row["ended_ms"] is None
    assert row["at_ms"] == int(datetime.fromisoformat(note.recorded_at).timestamp() * 1000)
    # The memory's head, its total and what is new since the last look stay as they were.
    assert _memory_head(body) == _memory_head(before) == 1
    assert body["learned"]["total"] == before["learned"]["total"]
    assert body["since"]["learned"] == before["since"]["learned"]
    assert book(world.http, loop="memory")["learned"]["total"] == 1


@pytest.mark.parametrize("how", ["readable", "switched_off", "unreadable"])
def test_a_how_to_is_listed_once_and_one_taken_back_is_never_in_effect(
    world, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """Notes outside the window and one inside it are each listed exactly once,
    whether the memory's window, its list of notes in effect or Self-improvement's
    record names them. One taken back is never listed as in effect: with
    Self-improvement readable each reads "Taken back", by the person."""
    vault, registry = world.vault, world.box.registry
    words = [HOW_TO, "Pass dates as ISO.", "Quote paths.", "Wait for the sync."]
    kept, taken, also, taken_too = _out_of_the_window(world, words)
    for note_id in (taken, taken_too):
        (row,) = [r for r in everything(world.http) if r["source"]["ref"] == note_id]
        assert call(world.http, row["actions"]["take_back"]).status_code == 200
    other = vault.remember("Something else again.", "profile", origin="inferred").memory
    for i in range(learning_book_routes._VAULT_AUDIT_ROWS):  # its end leaves the window too
        vault.pin(other.id, pinned=i % 2 == 0)
    recent = _how_to(vault, registry, "Retry the upload once.").id  # in the window

    _self_improvement(world, monkeypatch, how)
    listed = [r for r in everything(world.http) if r["loop"] == "memory"]
    ids = [r["source"]["ref"] for r in listed]
    assert len(ids) == len(set(ids))
    found = {r["source"]["ref"]: r for r in listed}
    for note_id in (kept, also, recent):
        change = registry.store.by_ref(f"lesson:{note_id}")
        assert found[note_id]["state"] == "in_effect"
        undo = found[note_id]["actions"]["take_back"]
        path = f"/api/self-improvement/changes/{change.id}/undo"
        assert (undo or {}).get("path") == (path if how == "readable" else None)
    for note_id in (taken, taken_too):
        if how == "readable":
            assert (found[note_id]["state"], found[note_id]["ended_by"]) == ("taken_back", "person")
        else:
            assert note_id not in found  # ended before the window, and nobody's record names it
    body = book(world.http)
    assert _memory_head(body) == len(listed)
    assert book(world.http, loop="memory")["learned"]["total"] == len(listed)


def test_beyond_the_window_the_memory_reads_its_how_tos_and_nothing_else(world) -> None:
    """Every how-to in effect the memory learned, whoever asked for it; not a copy the
    vault imported from another store, and not a lesson, which is past the window
    like any other memory."""
    from dodaios.rsi import adopt

    vault = world.vault
    asked = vault.remember(
        "Open the share with the VPN on.", "procedural", source={"note": "how_to"}
    ).memory
    vault.remember(
        "A how-to from another store.", "procedural", origin="imported", source={"note": "how_to"}
    )
    vault.remember(
        "Send reports as PDF.", "procedural", origin="inferred", source={"note": "lesson"}
    )
    adopt.how_tos(world.box.registry, vault)  # the copy too: the registry keeps all but the asked
    (note_id,) = _out_of_the_window(world, [HOW_TO])

    listed = {r["source"]["ref"]: r for r in everything(world.http) if r["loop"] == "memory"}
    assert sorted(listed) == sorted([note_id, asked.id])
    assert (listed[asked.id]["kind"], listed[asked.id]["state"]) == ("note", "in_effect")
    assert listed[asked.id]["actions"]["take_back"] is None  # the registry keeps none for it


def test_the_memory_says_whether_a_note_is_in_effect_not_the_registry(world) -> None:
    """A note the registry closed while the memory still holds it current rides in
    prompts: in effect, with no Take back and nobody named. One the memory ended
    before the registry's next sync is archived, and its Undo is no longer offered."""
    from dodaios.self_change.registry import OWNER
    from dodaios.self_change.surfaces import State as ChangeState

    registry = world.box.registry
    held, ended = _out_of_the_window(world, [HOW_TO, "Pass dates as ISO."])
    change = registry.store.by_ref(f"lesson:{held}")
    registry.store.move(change.id, ChangeState.REVERTED, actor=OWNER, note="undo failed")
    assert world.vault.invalidate(ended, reason="ended on the Memory page")
    assert registry.store.by_ref(f"lesson:{ended}").state.value == "live"  # no sync yet

    found = {r["source"]["ref"]: r for r in everything(world.http) if r["kind"] == "note"}
    assert (found[held]["state"], found[held]["ended_by"]) == ("in_effect", "")
    assert found[held]["actions"]["take_back"] is None
    assert (found[ended]["state"], found[ended]["ended_by"]) == ("archived", "")
    assert found[ended]["actions"]["take_back"] is None


def test_while_the_vault_is_not_running_no_how_to_is_listed_whatever_self_improvements_state(
    world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the vault the notebooks are the memory, and no how-to rides in a
    prompt, though the registry still keeps one: none is listed, and the memory's
    entries are the same with Self-improvement readable or switched off. Once the
    vault runs again its note is listed, with Self-improvement still off."""
    (note_id,) = _out_of_the_window(world, [HOW_TO])
    folder = tmp_path / "notebooks"
    folder.mkdir()
    _ledger_add(folder, "Works on the Dodaios project.")
    monkeypatch.setattr(soul_routes, "_notebook_folder", lambda config: folder)
    monkeypatch.setattr(vault_runtime, "active", lambda: None)

    def memory_rows() -> list[str]:
        return [r["what"] for r in everything(world.http) if r["loop"] == "memory"]

    assert memory_rows() == ["Works on the Dodaios project."]
    readable = book(world.http)
    world.app.state.self_improvement = None
    assert memory_rows() == ["Works on the Dodaios project."]
    off = book(world.http)
    assert (readable["unreadable"], off["unreadable"]) == ([], ["self_improvement"])
    assert _memory_head(readable) == _memory_head(off) == 1

    monkeypatch.setattr(vault_runtime, "active", lambda: world.vault)
    (row,) = [r for r in everything(world.http) if r["source"]["ref"] == note_id]
    assert (row["what"], row["state"], row["actions"]["take_back"]) == (HOW_TO, "in_effect", None)
    assert _memory_head(book(world.http)) == 2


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


def test_the_same_words_in_two_notebooks_stay_two_entries(
    world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real notebook names the same words alike in USER.md and MEMORY.md; removing
    one leaves the other in effect, and the book says so."""
    from dodaios.memory.learning.notebook import JarvisNotebook

    # The ledger stamps whole seconds: one review writes both adds in the same one.
    stamp = notebook.time.strftime
    monkeypatch.setattr(
        notebook.time,
        "strftime",
        lambda fmt, *at: stamp(fmt, *at) if at else "2026-03-01T08:00:00+0000",
    )
    notes = JarvisNotebook(tmp_path / "society", budgets={"user": 600, "memory": 600})
    words = "Works on the Dodaios project."
    notes.apply(target="memory", operation="add", text=words, evidence="a")
    notes.apply(target="user", operation="add", text=words, evidence="b")
    (user_entry,) = notes.entries()["user"]
    notes.apply(target="user", operation="remove", entry_id=user_entry.id, evidence="c")
    assert [e.text for e in notes.entries()["memory"]] == [words]
    monkeypatch.setattr(soul_routes, "_notebook_folder", lambda config: notes.folder)

    found = {
        r["facts"]["target"]: r
        for r in book(world.http, loop="memory")["learned"]["entries"]
        if r["what"] == words
    }
    assert sorted(found) == ["memory", "user"]
    # Two entries of one time, two ids: the page keeps one row per id.
    assert found["memory"]["id"] != found["user"]["id"]
    assert found["memory"]["state"] == "in_effect" and found["memory"]["ended_ms"] is None
    assert found["user"]["state"] == "archived" and found["user"]["ended_ms"] is not None


def test_a_memory_purged_while_its_replacement_still_names_it_is_skipped(world) -> None:
    """A portable import's tombstone purges one version of a memory; the next
    version's ``supersede`` row still names it. The memory loop stays readable."""
    vault = world.vault
    first = vault.remember("Lives in Hamburg.", "profile", origin="inferred").memory
    second = vault.supersede(first.id, "Lives in Berlin.", origin="inferred").memory
    vault.apply_tombstone(first.id, first.content_hash, vault.now(), "forgotten on another device")
    assert vault.get(first.id) is None

    body = book(world.http, loop="memory")
    assert body["unreadable"] == []
    learned = {r["what"]: r for r in body["learned"]["entries"]}
    assert "Lives in Hamburg." not in learned
    assert learned["Lives in Berlin."]["source"]["ref"] == second.id


def test_the_vault_is_read_200_memories_deep_from_the_newest_1000_audit_rows(world) -> None:
    """docs/learning-book.md, "Limits": the memories the newest 1,000 rows of the
    vault's audit log name, 200 at most, the newest first."""
    vault = world.vault
    assert (
        learning_book_routes._VAULT_AUDIT_ROWS == 1000 and learning_book_routes._MEMORY_ROWS == 200
    )
    old = vault.remember("Learned long ago.", "profile", origin="inferred").memory
    # Pins and unpins share the log: 999 rows after the one that wrote it keep it in the window.
    for i in range(999):
        vault.pin(old.id, pinned=i % 2 == 0)
    shown = [r["what"] for r in book(world.http, loop="memory", limit=100)["learned"]["entries"]]
    assert "Learned long ago." in shown
    vault.pin(old.id, pinned=False)  # one more and its row falls out of the window
    shown = [r["what"] for r in book(world.http, loop="memory", limit=100)["learned"]["entries"]]
    assert "Learned long ago." not in shown

    for i in range(205):
        vault.remember(f"Fact number {i}.", "profile", origin="inferred")
    memory = next(h for h in book(world.http)["loops"] if h["loop"] == "memory")
    assert memory["entries"] == 200
    listed: list[str] = []
    before = None
    for _ in range(10):  # a cursor that never moves on fails, never hangs
        params: dict[str, Any] = {"loop": "memory", "track": "learned", "limit": 100}
        if before is not None:
            params["before_ms"] = before
        page = book(world.http, **params)["learned"]
        listed += [r["source"]["ref"] for r in page["entries"]]
        before = page["next_before_ms"]
        if before is None:
            break
    else:
        pytest.fail("paging never ended")
    newest = [row["memory_id"] for row in vault.audit_log(limit=200)]
    assert len(listed) == 200 and set(listed) == set(newest)


def test_a_long_quote_is_shortened_as_the_profile_shortens_it(
    world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    limit = soul_routes._EVIDENCE_CHARS
    said = "I said " + "very " * 100 + "much."
    world.vault.remember(
        "Talks at length.", "preference", origin="inferred", source={"evidence": said}
    )
    folder = tmp_path / "notebooks"
    folder.mkdir()
    line = {
        "ts": "2026-03-01T08:00:00+00:00",
        "target": "memory",
        "operation": "add",
        "before": "",
        "after": "Writes long messages.",
        "evidence": said,
    }
    (folder / notebook.LEDGER_NAME).write_text(json.dumps(line) + "\n", encoding="utf-8")
    monkeypatch.setattr(soul_routes, "_notebook_folder", lambda config: folder)

    found = {r["what"]: r for r in book(world.http, loop="memory")["learned"]["entries"]}
    shortened = said[: limit - 1].rstrip() + "…"
    assert found["Talks at length."]["source"]["evidence"] == shortened
    assert found["Writes long messages."]["source"]["evidence"] == shortened
    assert len(shortened) <= limit


def test_a_quote_is_shortened_only_past_the_profiles_220_characters(
    world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The profile keeps a quote of 220 characters whole and shortens one of 221."""
    limit = soul_routes._EVIDENCE_CHARS
    assert limit == 220
    whole, over = "w" * limit, "o" * (limit + 1)
    for words, said in (("Quotes in full.", whole), ("Quotes at length.", over)):
        world.vault.remember(words, "preference", origin="inferred", source={"evidence": said})
    folder = tmp_path / "notebooks"
    folder.mkdir()
    for words, said in (("Writes in full.", whole), ("Writes at length.", over)):
        _ledger_add(folder, words, said)
    monkeypatch.setattr(soul_routes, "_notebook_folder", lambda config: folder)

    found = {
        r["what"]: r["source"]["evidence"]
        for r in book(world.http, loop="memory")["learned"]["entries"]
    }
    shortened = "o" * (limit - 1) + "…"
    assert found["Quotes in full."] == found["Writes in full."] == whole
    assert found["Quotes at length."] == found["Writes at length."] == shortened
    # The very lines the profile shows, shortened by the profile itself.
    profile = {
        r["text"]: r["evidence"] for r in soul_routes._activity(soul_routes._ledger_lines(folder))
    }
    assert profile == {"Writes in full.": whole, "Writes at length.": shortened}
