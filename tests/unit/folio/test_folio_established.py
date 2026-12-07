"""What a run that did not merge still established: written, found, shown apart, not re-proposed."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from dodaios.folio import builder, established
from dodaios.folio.store import (
    FolioStore,
    Investigation,
    Project,
    Proposal,
    Run,
    same_finding,
)

from .test_folio_runs import build_mul, only_run, ready
from .world import FakeThread, World, make_world

WHY = "calc.py already has what src/mul.py would add: add covers it, as tests/test_calc.py shows."


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def declines(thread: FakeThread, sid: str, turn: str) -> None:
    thread.say(sid, turn, f"{WHY} Nothing was changed.")


def idea(key: str, title: str, *, source: str = "idea", dedupe: str = "") -> Proposal:
    return Proposal(
        id="",
        project=key,
        source=source,
        kind="feature",
        title=title,
        prompt="Add mul(a, b) to calc.py.",
        dedupe=dedupe,
    )


def kinds(store: FolioStore, key: str) -> list[str]:
    return [lesson["kind"] for lesson in store.lessons(key)]


# ------------------------------------------------------------------ what a run leaves


async def test_a_declined_run_with_an_explanation_leaves_an_established_entry(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=2)
    world.thread.script = [declines]
    await world.folio.tick()
    await world.finish_runs()

    run = only_run(world)
    assert run.state == "declined"
    assert sorted(kinds(world.store, key)) == ["established", "warning"]
    (entry,) = world.store.lessons(key, kind="established")
    assert entry["text"].startswith(
        "Add a mul function: a run the coding agent declined established: "
    )
    assert WHY[:60] in entry["text"]
    # Only the files that are really there are named: this project has no src/mul.py.
    assert entry["text"].endswith("these files it named exist: calc.py, tests/test_calc.py")
    # The warning stays what it was, beside it.
    (warning,) = world.store.lessons(key, kind="warning")
    assert "changed nothing and said why" in warning["text"]


async def test_a_failed_run_with_nothing_checkable_leaves_no_established_entry(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=2)

    def stall(thread: FakeThread, sid: str, turn: str) -> None:
        thread.say(sid, turn, "Should I go ahead?")

    world.thread.script = [stall] * 6
    await world.folio.tick()
    await world.finish_runs()

    assert only_run(world).state == "failed"
    assert kinds(world.store, key) == ["warning"]


async def test_a_declined_run_without_a_word_leaves_no_established_entry(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=2)
    run = world.store.open_run(world.store.proposals()[0], 2)
    await builder.decline(world.deps, run, world.store.proposals()[0], "")
    assert world.store.run(run.id).state == "declined"
    assert kinds(world.store, key) == ["warning"]
    assert world.store.settled(key, "Add a mul function") == ""


async def test_a_rejected_run_keeps_the_check_that_passed_on_its_change(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    await world.folio.reject(run.id)

    (entry,) = world.store.lessons(key, kind="established")
    assert entry["text"].startswith("Add a mul function: a run the person rejected established: ")
    assert "`python -m pytest -q tests/test_mul.py`" in entry["text"]
    # A check that passed says nothing about whether the idea is settled: it may come again.
    assert world.store.settled(key, "Add a mul function") == ""


async def test_a_closed_run_keeps_the_check_that_passed_on_its_change(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    world.host.set(1, state="CLOSED")
    await world.folio.tick()

    assert only_run(world).state == "closed"
    (entry,) = world.store.lessons(key, kind="established")
    assert "a run closed without a merge established" in entry["text"]
    assert "tests/test_mul.py" in entry["text"]


def test_the_number_folio_counted_before_an_experiment_is_kept(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "folio.db")
    data = {
        "basis": "b",
        "baseline": 7,
        "decision": {"metric": {"path": "calc.py", "literal": "TODO", "direction": "less"}},
    }
    assert store.start_investigation(
        Investigation("inv1", "p", "fewer notes?", "abc", "ready", data)
    )
    proposal = idea("p", "Clear the notes in calc.py", dedupe="investigation:inv1:3")
    run = Run(id="r1", proposal="x", project="p")

    found = established.entry(store, run, proposal, end="failed")
    assert found is not None and found.finding == ""
    assert found.text.endswith('established: 7 lines of calc.py held "TODO" before the run')
    # Without a number of its own, a failed experiment established nothing.
    data["baseline"] = None
    store.advance_investigation(store.investigations("p")[0], "ready")
    other = idea("p", "Clear the notes in calc.py", dedupe="investigation:missing:1")
    assert established.entry(store, run, other, end="failed") is None


def test_named_files_stay_inside_the_project(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("", encoding="utf-8")
    outside = tmp_path.parent / "secret.txt"
    text = f"See pkg/a.py and pkg\\a.py, not pkg/b.py, ../secret.txt or {outside}. Done."
    assert established.named_files(text, tmp_path) == ["pkg/a.py"]
    assert established.named_files(text, tmp_path / "gone") == []
    assert established.named_files(text, "") == []


# ------------------------------------------------------------------ not proposed again


async def test_a_later_proposal_for_the_same_finding_is_not_proposed_again(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=2)
    world.thread.script = [declines]
    await world.folio.tick()
    await world.finish_runs()
    assert world.store.settled(key, "Add a mul function").startswith("Add a mul function: ")

    # The same finding under another key and in slightly other words.
    assert world.store.add_proposal(idea(key, "Add mul function", dedupe="idea:1")) is None
    assert world.store.add_proposal(idea(key, "add a `mul` function.", dedupe="idea:2")) is None
    assert len(world.store.proposals()) == 1
    # Another finding in the same area is proposed as before.
    assert world.store.add_proposal(idea(key, "Add a div function", dedupe="idea:3")) is not None
    # What the person types in is theirs to decide, whatever an agent said before.
    typed = idea(key, "Add a mul function", source="person", dedupe="typed")
    assert world.store.add_proposal(typed) is not None
    # Another project never said so.
    assert world.store.settled("elsewhere", "Add a mul function") == ""


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("Add a mul function", "Add mul function", True),
        ("Add a mul function", "ADD A MUL FUNCTION!", True),
        ("Add a mul function", "Add a div function", False),
        ("Add a mul function", "Add a mul function and a div function to the calculator", False),
        ("Cover dodaios/folio/a.py with tests", "Cover dodaios/folio/b.py with tests", False),
        ("Cover dodaios/folio/a.py with tests", "Cover dodaios/folio/a.py with tests", True),
        ("#12 Crash when the list is empty", "#13 Crash when the list is empty", False),
        ("Fix it", "Fix it", False),  # too few words to say two titles mean the same
    ],
)
def test_two_titles_name_the_same_finding(one: str, other: str, same: bool) -> None:
    assert same_finding(one, other) is same
    assert same_finding(other, one) is same


# ------------------------------------------------------------------ found and shown apart


@pytest.mark.parametrize("fts", [True, False])
def test_both_kinds_are_found_by_the_same_word_search(tmp_path: Path, fts: bool) -> None:
    store = FolioStore(tmp_path / "folio.db")
    if not fts:
        store._fts = False  # a SQLite without FTS5 matches by LIKE
    elif not store._fts:
        pytest.skip("this SQLite has no FTS5")
    store.add_lesson("p", "Parser rewrite: the tests of the tokenizer failed", run="r1")
    store.add_lesson(
        "p",
        "Parser cache: a run the coding agent declined established: the tokenizer caches",
        run="r2",
        kind="established",
        finding="Parser cache",
    )
    store.add_lesson("q", "Tokenizer: another project", kind="established")

    assert store.recall("p", "speed up the tokenizer") == [
        "Parser rewrite: the tests of the tokenizer failed"
    ]
    assert store.recall("p", "speed up the tokenizer", kind="established") == [
        "Parser cache: a run the coding agent declined established: the tokenizer caches"
    ]
    assert [x["kind"] for x in store.lessons("p")] == ["established", "warning"]
    with pytest.raises(ValueError, match="unknown lesson kind"):
        store.add_lesson("p", "text", kind="rumour")


def test_a_file_from_before_the_second_kind_is_read_as_warnings(tmp_path: Path) -> None:
    path = tmp_path / "folio.db"
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE lessons (id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL,"
        " run TEXT NOT NULL DEFAULT '', ts_ms INTEGER NOT NULL, text TEXT NOT NULL)"
    )
    old.execute("INSERT INTO lessons (project, ts_ms, text) VALUES ('p', 1, 'Old: it failed')")
    old.commit()
    old.close()

    store = FolioStore(path)
    assert [(x["text"], x["kind"]) for x in store.lessons("p")] == [("Old: it failed", "warning")]
    store.add_lesson("p", "New: a failed run established: x", kind="established")
    store.close()
    again = FolioStore(path)  # opening twice adds nothing twice
    assert [x["kind"] for x in again.lessons("p")] == ["established", "warning"]


def test_the_prompt_lists_warnings_and_established_facts_under_separate_headings() -> None:
    prompt = builder.compose_prompt(
        proposal=idea("p", "Add a mul function"),
        project=Project(key="p", folder="/work/calc", name="calc"),
        worktree="/work/calc-wt",
        branch="dodaios/mul",
        base="main",
        host="local",
        mode=2,
        brief_text="A calculator.",
        lessons=["Add a div function: the tests failed"],
        facts=["Add a pow function: a run the coding agent declined established: it exists"],
        known_checks=[],
        tests=[],
    )
    warnings = prompt.index("## What earlier runs in this project taught")
    facts = prompt.index("## What earlier runs in this project established")
    assert warnings < prompt.index("- Add a div function: the tests failed") < facts
    assert facts < prompt.index("- Add a pow function: a run the coding agent declined")

    alone = builder.compose_prompt(
        proposal=idea("p", "Add a mul function"),
        project=Project(key="p", folder="/work/calc", name="calc"),
        worktree="/work/calc-wt",
        branch="dodaios/mul",
        base="main",
        host="local",
        mode=2,
        brief_text="A calculator.",
        lessons=[],
        known_checks=[],
        tests=[],
    )
    assert "established" not in alone and "taught" not in alone


async def test_a_later_coding_agent_reads_both_under_their_own_headings(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=2)
    world.thread.script = [declines]
    await world.folio.tick()
    await world.finish_runs()
    world.store.add_proposal(
        Proposal(
            id="",
            project=key,
            source="scout",
            kind="feature",
            title="Document the calc module",
            prompt="Describe add and a possible mul function in calc.py.",
            dedupe="docs",
        )
    )
    await world.folio.tick()
    await world.finish_runs()

    prompt = world.thread.sent[-1]
    assert "## Task: Document the calc module" in prompt
    taught, _, shown = prompt.partition("## What earlier runs in this project established")
    assert "## What earlier runs in this project taught" in taught
    assert "- Add a mul function: the coding agent changed nothing and said why:" in taught
    assert "- Add a mul function: a run the coding agent declined established:" in shown
    assert "declined established" not in taught
