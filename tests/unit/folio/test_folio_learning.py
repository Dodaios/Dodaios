"""Folio as a learning system: declined runs, the record, rests, its own goals, the choice."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.folio import capability, choice, goals, loop, record, scouts
from dodaios.folio import store as store_mod
from dodaios.folio.github import Pull
from dodaios.folio.store import FolioStore, Goal, Proposal, Run
from tests.unit.self_build.code_sandbox import git, sandbox

from .test_folio_runs import build_mul, only_run, ready
from .world import FakeThread, World, make_world

DAY = 86_400_000
#: What a settled run's row and entry of the history read: the past rows of the list
#: (``views/FolioView.tsx``, ``views/folio/Inbox.tsx``) and ``PastDetail`` in
#: ``views/folio/Records.tsx`` with its ``RunWho`` line. Its work (``proposal``: the page
#: finds the title and the kind of work by it), its project, how it ended (``state``) and
#: when (``updated_ms``), the agent that built it (``provider``, ``agent_id``), its pull
#: request or, without one, its ``branch`` (also the title once its work has left the page),
#: its ``thread``, Folio's ``note`` and the ``summary`` of what a merge changed. A settled
#: run comes without its journal and review facts and keeps every other fact besides these.
ENTRY_FACTS = (
    "proposal",
    "project",
    "state",
    "updated_ms",
    "provider",
    "agent_id",
    "branch",
    "pr",
    "thread",
    "note",
    "summary",
)
#: A stub detector: the marker words are its search patterns, not open notes.
DETECTOR = '''"""Finds stubs.

A line that is only `TODO`, `FIXME` or `XXX` is a stub. Comment forms such as
`# TODO: foo` are not flagged: they are often legitimate. Left alone as well:

    # TODO: rename
    # FIXME: slow
    # XXX: check
"""

import re

# A stub is a bare marker on a line of its own, not `x = 1  # TODO: rename`.
_STUB_LINE_RE = re.compile(r"^\\s*(TODO|FIXME|XXX|pass)\\s*$", re.MULTILINE)
_MARKERS = ("TODO", "FIXME", "XXX", "HACK")
_HINT = "write # FIXME in front of what is broken"


def stubs(text):
    return [m.group(1) for m in _STUB_LINE_RE.finditer(text) if m.group(1) in _MARKERS]
'''


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def say(key: str, **fields: Any) -> str:
    return f"{key} {sorted(fields.items())}"


def proposal(
    ident: str,
    *,
    source: str = "scout",
    kind: str = "fix",
    level: int = 1,
    state: str = "proposed",
    at: int = 0,
    run: str = "",
) -> Proposal:
    return Proposal(
        id=ident,
        project="k",
        source=source,
        kind=kind,
        title=f"Work {ident}",
        prompt="Do it.",
        level=level,
        state=state,
        run=run,
        created_ms=at,
        updated_ms=at,
    )


def ended(
    ident: str, of: str, state: str, at: int, *, corrected: bool = False, nudges: int = 0
) -> Run:
    """A settled run of proposal ``of`` that ended at ``at``."""
    data = {"corrected": corrected, "nudges": nudges}
    return Run(id=ident, proposal=of, project="k", state=state, data=data, updated_ms=at)


def history(of: str, states: str, *, start: int = 1) -> list[Run]:
    """Runs of proposal ``of``, the oldest first: ``c`` clean, ``x`` corrected, ``f`` failed,
    ``r`` closed, ``d`` declined."""
    kinds = {"c": "merged", "x": "merged", "f": "failed", "r": "closed", "d": "declined"}
    return [
        ended(f"{of}-{start + n}", of, kinds[mark], start + n, corrected=mark == "x")
        for n, mark in enumerate(states)
    ]


# ------------------------------------------------------------------ open notes are comments


def test_marker_words_in_strings_and_patterns_are_not_open_notes(tmp_path: Path) -> None:
    work = sandbox(tmp_path)
    (work / "detector.py").write_text(DETECTOR, encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-m", "add the stub detector")
    assert scouts.todos(work, project="k", say=say) == [], "patterns are not notes"
    by_line = [line for line in DETECTOR.splitlines() if scouts.is_note(line)]
    assert len(by_line) == 3, "read line by line, the examples in the docstring look like notes"
    assert scouts.most_notes(work) == ("", 0), "counted exactly, they are text in a string"

    notes = "x = 1  # TODO: rename\n// FIXME: slow on big input\n/* HACK until v2 */\n"
    (work / "worker.ts").write_text(notes + 'const hint = "# TODO in a string";\n', "utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-m", "add real notes")
    found = scouts.todos(work, project="k", say=say)
    assert [p.dedupe for p in found] == ["todo:worker.ts"]
    assert "holds 3 open" in found[0].prompt, "the string on the fourth line is not counted"


def test_a_note_needs_a_comment_leader_before_the_marker() -> None:
    for line in (
        "x = 1  # TODO: rename",
        "// FIXME later",
        "/* XXX */",
        " * HACK: see above",
        "SELECT 1 -- TODO: index",
        "<!-- TODO: alt text -->",
        's = "it\'s"  # HACK',
    ):
        assert scouts.is_note(line), line
    for line in (
        'pattern = r"^\\s*(TODO|FIXME)\\s*$"',
        'hint = "# TODO"',
        "TODO = 3",
        "total = a*TODO",
        "# such as `# TODO: rename` in a comment",
        "    `# TODO: foo` are not flagged",
    ):
        assert not scouts.is_note(line), line


# ------------------------------------------------------------------ declined


async def test_a_run_the_agent_declines_is_a_result_of_its_own(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=2)
    why = "The file holds these words as search patterns of a stub detector, not as open notes."

    def declines(thread: FakeThread, sid: str, turn: str) -> None:
        thread.say(sid, turn, f"{why} Nothing was changed.")

    world.thread.script = [declines]
    await world.folio.tick()
    await world.finish_runs()

    run = only_run(world)
    assert run.state == "declined" and run.note.startswith(why)
    shown = world.store.proposals()[0]
    assert shown.state == "declined" and shown.note.startswith(why)
    lessons = world.store.lessons(key)
    assert "changed nothing and said why" in lessons[0]["text"] and why[:40] in lessons[0]["text"]
    lines = world.store.journal(run.id)
    assert lines[-1]["text"].startswith("The agent changed nothing and said why:")
    work = Path(run.data["folder"])
    assert git(work, "branch", "--list", "dodaios/*") == "", "a declined run leaves no branch"
    assert run.data["worktree"] not in git(work, "worktree", "list"), "and no worktree"
    assert world.host.pulls == {}

    page = await world.folio.overview()
    project = next(p for p in page["projects"] if p["key"] == key)
    assert project["level"] == {"now": 1, "settled": 0, "merged": 0, "clean": 0}
    assert project["counts"]["failed"] == 0
    known = next(r for r in page["record"] if r["project"] == key)
    assert known["sources"] == [
        {
            "source": "scout",
            "proposed": 1,
            "started": 1,
            "declined": 1,
            "discarded": 0,
            "merged": 0,
            "at_ms": shown.updated_ms,
            "rest": None,
        }
    ]
    cell = known["cells"][0]
    assert (cell["kind"], cell["settled"], cell["declined"], cell["failed"]) == ("feature", 1, 1, 0)
    assert next(r for r in page["runs"] if r["id"] == run.id)["state"] == "declined"


def test_a_declined_run_does_not_count_for_the_level() -> None:
    proposals = {"p": proposal("p")}
    clean = history("p", "ccc")
    declined = history("p", "ddddd", start=10)
    assert capability.level(clean, proposals)["now"] == 2
    assert capability.level(clean + declined, proposals) == capability.level(clean, proposals)
    nothing = {"now": 1, "settled": 0, "merged": 0, "clean": 0}
    assert capability.level(declined, proposals) == nothing


def test_a_run_once_recorded_as_failed_for_changing_nothing_is_read_as_declined(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    old_note = "the coding agent changed nothing: The words are search patterns, not notes."
    for ident, note in (("wrong", old_note), ("stuck", "no progress after 2 follow-up orders")):
        added = store.add_proposal(proposal(ident))
        assert added is not None
        run = store.open_run(added, 2)
        store.save_run(run, state="failed", stage="done", note=note)
        store.update_proposal(ident, state="failed", note=note, run=run.id)
    store.close()

    again = FolioStore(tmp_path / "f.db")
    states = {p.id: (p.state, p.note) for p in again.proposals()}
    assert states["wrong"] == ("declined", "The words are search patterns, not notes.")
    assert states["stuck"] == ("failed", "no progress after 2 follow-up orders")
    runs = {r.proposal: (r.state, r.note) for r in again.runs()}
    assert runs == states
    by_id = {p.id: p for p in again.proposals()}
    assert capability.level(again.runs(), by_id)["settled"] == 1, "only the real failure counts"


def test_a_run_once_failed_because_its_coding_cli_kept_failing_is_offered_again(
    tmp_path: Path,
) -> None:
    store = FolioStore(tmp_path / "f.db")
    crash = (
        "no progress after 2 follow-up orders: the turn ended with an error:"
        " Codex stopped with an error. Try again."
    )
    for ident, note in (("crash", crash), ("stuck", "no progress after 2 follow-up orders")):
        added = store.add_proposal(proposal(ident))
        assert added is not None
        run = store.open_run(added, 2)
        store.save_run(run, state="failed", stage="done", note=note)
        store.update_proposal(ident, state="failed", note=note, run=run.id)
        store.add_lesson(added.project, f"{ident}: {note}", run=run.id)
    store.close()

    again = FolioStore(tmp_path / "f.db")
    states = {p.id: p.state for p in again.proposals()}
    assert states == {"crash": "proposed", "stuck": "failed"}
    runs = {r.proposal: r.state for r in again.runs()}
    assert runs == {"crash": "stopped", "stuck": "failed"}
    assert [lesson["text"][:6] for lesson in again.lessons()] == ["stuck:"]
    assert again.recall(proposal("x").project, "Codex stopped with an error") == []


# ------------------------------------------------------------------ the record


def test_the_record_counts_how_the_runs_of_each_kind_of_work_ended() -> None:
    proposals = [
        proposal("fix", kind="fix", state="merged", run="fix-1"),
        proposal(
            "idea", source="idea", kind="feature", level=2, state="declined", run="idea-1", at=9
        ),
        proposal("dropped", source="idea", kind="feature", level=2, state="discarded", at=5),
    ]
    runs = history("fix", "cxrfd") + [
        ended("idea-1", "idea", "declined", 20, nudges=4),
        ended("idea-2", "idea", "merged", 21, nudges=1),
        ended("held", "idea", "stopped", 22, nudges=9),
        ended("gone", "nobody", "merged", 23),
    ]
    runs[0].data["nudges"], runs[1].data["nudges"], runs[2].data["nudges"] = 3, 1, 2
    known = record.to_json(runs, proposals, {})
    fix, idea = known["cells"]
    assert (fix["source"], fix["kind"], fix["level"]) == ("scout", "fix", 1)
    assert {name: fix[name] for name in record.OUTCOMES} == {
        "clean": 1,
        "corrected": 1,
        "closed": 1,
        "failed": 1,
        "declined": 1,
    }
    assert fix["settled"] == 5 and fix["nudges"] == 1.0, "the median of 3, 1, 2, 0, 0"
    assert (idea["level"], idea["settled"], idea["clean"], idea["declined"]) == (2, 2, 1, 1)
    assert idea["nudges"] == 2.5, "a stopped run is no end and is not counted"
    by_source = {s["source"]: s for s in known["sources"]}
    assert by_source["idea"] == {
        "source": "idea",
        "proposed": 2,
        "started": 1,
        "declined": 1,
        "discarded": 1,
        "merged": 0,
        "at_ms": 9,
        "rest": None,
    }, "a source's time is when one of its proposals last changed, the newest of them"
    assert by_source["scout"]["merged"] == 1 and by_source["scout"]["started"] == 1


def test_learning_progress_needs_eight_runs_and_speaks_in_counts() -> None:
    proposals = {"p": proposal("p")}

    def progress(states: str) -> dict[str, Any]:
        return record.cells(history("p", states), proposals)[("scout", "fix", 1)].progress()

    assert progress("ccfcc") == {"verdict": "too_few", "settled": 5, "needed": 8}
    better = progress("fcffcccx")  # oldest first: 1 of 4 clean, then 3 of 4
    assert better == {
        "verdict": "better",
        "settled": 8,
        "needed": 8,
        "recent": {"clean": 3, "of": 4},
        "before": {"clean": 1, "of": 4},
    }
    assert progress("ccccffcf")["verdict"] == "worse"
    assert progress("cfcfcfcf")["verdict"] == "same"
    older = progress("cccc" + "ffff" + "cccc")
    assert older["recent"] == {"clean": 4, "of": 4} and older["before"] == {"clean": 0, "of": 4}
    assert not any("%" in str(value) for value in better.values())


def test_a_kind_of_work_is_mastered_after_four_clean_runs_of_the_last_five() -> None:
    proposals = {"p": proposal("p")}

    def cell(states: str) -> record.Cell:
        return record.cells(history("p", states), proposals)[("scout", "fix", 1)]

    assert cell("cccc").mastered is False, "four runs are too few"
    assert cell("fcccc").mastered is True
    assert cell("ccccff").mastered is False, "the last five decide"
    assert cell("cc").uncertainty == 0.5 and cell("cf").uncertainty == 0.0


def test_a_cell_names_its_last_five_settled_runs_the_newest_first() -> None:
    proposals = [proposal("p")]

    def last(states: str) -> list[dict[str, object]]:
        (cell,) = record.to_json(history("p", states), proposals, {})["cells"]
        return cell["last"]

    # Oldest first: clean, corrected, failed, closed, declined, clean, clean.
    assert last("cxfrdcc") == [
        {"id": "p-7", "outcome": "clean", "at_ms": 7},
        {"id": "p-6", "outcome": "clean", "at_ms": 6},
        {"id": "p-5", "outcome": "declined", "at_ms": 5},
        {"id": "p-4", "outcome": "closed", "at_ms": 4},
        {"id": "p-3", "outcome": "failed", "at_ms": 3},
    ], "five at most, each with its id, one of the record's outcomes and when it ended"
    assert last("xc") == [
        {"id": "p-2", "outcome": "clean", "at_ms": 2},
        {"id": "p-1", "outcome": "corrected", "at_ms": 1},
    ]
    assert len(last("c" * 9)) == record.LAST_RUNS == 5
    held = [*history("p", "c"), ended("held", "p", "stopped", 9)]
    (cell,) = record.to_json(held, proposals, {})["cells"]
    assert cell["last"] == [{"id": "p-1", "outcome": "clean", "at_ms": 1}], (
        "a stopped run is no end"
    )


async def test_the_page_holds_every_run_a_kind_of_work_names_however_old(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cell's last runs open on the page, each named by its work, even when newer runs and
    proposals of other work have filled the page's window. They come apart from the window
    (``named_runs``), so the history stays a whole slice of the newest runs. That holds in
    every project that is switched on, not only the first: two projects here, each with its
    own old work that the window has lost. A project switched off has old work too; neither
    its record nor its runs come."""
    key = await ready(world, tmp_path, mode=1)
    other = world.add(sandbox(tmp_path / "other", name="other"), threads=3)
    off = world.add(sandbox(tmp_path / "off", name="off"), threads=3)
    await world.folio.sync()
    await world.folio.set_project(other, choice="on", mode=1)
    await world.folio.set_project(off, choice="on", mode=1)
    store = world.store
    for scouted in (other, off):
        store.set_project(scouted, scouted_ms=10**15)  # the scouts stay out of it
    ticks = iter(range(store_mod.now_ms() + 1, store_mod.now_ms() + 10_000))
    monkeypatch.setattr(store_mod, "now_ms", lambda: next(ticks))
    monkeypatch.setattr(loop, "PAGE_RUNS", 6)
    monkeypatch.setattr(loop, "PAGE_PROPOSALS", 3)

    def work(
        title: str, kind: str, ends: str, runs: int, *, project: str = key
    ) -> tuple[Proposal, list[Run]]:
        added = store.add_proposal(
            Proposal(id="", project=project, source="scout", kind=kind, title=title, prompt="p")
        )
        assert added is not None
        return added, [store.save_run(store.open_run(added, 1), state=ends) for _ in range(runs)]

    # The oldest work: done in a project the person has since switched off.
    _, off_runs = work("Drop the old cache", "fix", "merged", 5, project=off)
    await world.folio.set_project(off, choice="off")
    assert {p.key for p in store.projects() if p.enabled} == {key, other}
    old, old_runs = work("Sort by the day written", "fix", "merged", 5)
    theirs, their_runs = work("Name the export", "docs", "merged", 5, project=other)
    work("Tidy the imports", "chore", "failed", loop.PAGE_RUNS)
    for n in range(loop.PAGE_PROPOSALS):
        work(f"Later idea {n}", "test", "failed", 0)

    page = await world.folio.overview()

    def cell(project: str, kind: str) -> dict[str, Any]:
        (found,) = [
            cell
            for known in page["record"]
            if known["project"] == project
            for cell in known["cells"]
            if cell["kind"] == kind
        ]
        return found

    fix, docs = cell(key, "fix"), cell(other, "docs")
    assert [entry["id"] for entry in fix["last"]] == [run.id for run in reversed(old_runs)]
    assert [entry["id"] for entry in docs["last"]] == [run.id for run in reversed(their_runs)]
    shown = [run["id"] for run in page["runs"]]
    newest = {run.id: run.proposal for run in store.runs(limit=loop.PAGE_RUNS)}
    assert len(shown) == loop.PAGE_RUNS and set(shown) == set(newest), (
        "the history: the newest, whole"
    )
    assert {run["id"]: run["proposal"] for run in page["runs"]} == newest, (
        "each run of the window names its work"
    )
    assert {known["project"] for known in page["record"]} == {key, other}, (
        "a project switched off has no record on the page"
    )
    assert not {run.id for run in off_runs} & set(shown), "its old work has left the window"
    named = {run["id"]: run for run in page["named_runs"]}
    assert len(page["named_runs"]) == len(named), "each named run comes once, in every project"
    cells = sum(len(known["cells"]) for known in page["record"])
    assert len(page["named_runs"]) <= record.LAST_RUNS * cells, "the named runs are bounded"
    assert set(named) == {run.id for run in [*old_runs, *their_runs]}, (
        "every run a cell names can be opened, in each project that is switched on"
    )
    assert not {run.id for run in off_runs} & set(named), "none of a switched-off project"
    for known in page["record"]:
        held = {entry["id"] for cell in known["cells"] for entry in cell["last"]}
        assert held <= set(shown) | set(named), f"{known['project']}: a cell names a lost run"
    assert not set(named) & set(shown), "a run is on the page once"
    # The page finds a run's title and kind of work by its proposal: the named run's title
    # is filed under it, and every row and entry looks it up there.
    assert {
        run["id"]: (run["project"], run["proposal"], run["title"]) for run in named.values()
    } == {
        **{run.id: (key, old.id, "Sort by the day written") for run in old_runs},
        **{run.id: (other, theirs.id, "Name the export") for run in their_runs},
    }, "and named by its own work, in its own project"
    titles = {p["id"]: p["title"] for p in page["proposals"]}
    assert len(titles) == loop.PAGE_PROPOSALS and not {old.id, theirs.id} & set(titles), (
        "the proposals' window holds as well"
    )


async def test_a_settled_run_comes_as_its_history_entry_and_the_page_stays_bounded(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page carries the window of the newest runs and, apart from it, at most the last
    runs of each kind of work. A settled run, in either, is an entry of the history: it comes
    without its journal and review facts, and its journal is not even read. It keeps every
    other fact, and its row and entry still say what the run was (:data:`ENTRY_FACTS`): its
    work, how and when it ended, the agent that built it, its pull request or branch, its
    thread, Folio's note (why it failed, was declined or closed) and the summary of what a
    merge changed. Work in hand and in review keeps the journal and review facts: its detail
    shows them."""
    key = await ready(world, tmp_path, mode=1)
    store = world.store
    ticks = iter(range(store_mod.now_ms() + 1, store_mod.now_ms() + 10_000))
    monkeypatch.setattr(store_mod, "now_ms", lambda: next(ticks))
    monkeypatch.setattr(loop, "PAGE_RUNS", 4)
    #: Per run, what its entry of the history must say, as the page reads it.
    told: dict[str, dict[str, Any]] = {}

    def work(title: str, kind: str, ends: str, runs: int) -> list[Run]:
        added = store.add_proposal(
            Proposal(id="", project=key, source="scout", kind=kind, title=title, prompt="p")
        )
        assert added is not None
        made = []
        for _ in range(runs):
            run = store.open_run(added, 1)
            number = len(told) + 1
            url = f"https://github.com/me/proj/pull/{number}"
            pull = Pull(id=f"PR_{number}", number=number, url=url, state="OPEN").to_json()
            told[run.id] = {
                "proposal": added.id,
                "project": key,
                "state": ends,
                "provider": f"Agent {number}",
                "agent_id": f"cli-{number}",
                "branch": f"folio/run-{number}",
                # Every other run stayed on its local branch: its entry shows the branch.
                "pr": pull if number % 2 else None,
                "thread": f"thread-{number}",
                "note": f"{title}: why run {number} ended",
                "summary": f"{title}: what run {number} changed",
            }
            facts = told[run.id]
            made.append(
                store.save_run(
                    run,
                    state=ends,
                    note=facts["note"],
                    summary=facts["summary"],
                    pr=facts["pr"],
                    session_id=facts["thread"],
                    branch=facts["branch"],
                    agent=facts["provider"],
                    provider=facts["agent_id"],
                )
            )
        for run in made:
            store.write(run.id, "stage", f"{title}: a line of its journal")
            store.write(run.id, "note", f"{title}: why it ended")
        return made

    fixes = work("Sort by the day written", "fix", "merged", 5)
    docs = work("Say how to back up", "docs", "failed", 7)
    (building,) = work("Add a mul function", "feature", "building", 1)
    (review,) = work("Name the export", "chore", "review", 1)
    read: list[str] = []
    journal = store.journal

    def reading(run_id: str, limit: int = 80) -> list[dict[str, Any]]:
        read.append(run_id)
        return journal(run_id, limit)

    monkeypatch.setattr(store, "journal", reading)
    page = await world.folio.overview()

    shown = {run["id"]: run for run in page["runs"]}
    assert set(shown) == {review.id, building.id, docs[-1].id, docs[-2].id}, "the window, whole"
    named = {run["id"]: run for run in page["named_runs"]}
    assert len(page["named_runs"]) == len(named), "each named run comes once"
    last_docs = [run.id for run in reversed(docs)][: record.LAST_RUNS]
    assert set(named) == {run.id for run in fixes} | set(last_docs[2:]), (
        "the runs a kind of work names that the window lacks, and no other"
    )
    (known,) = [known for known in page["record"] if known["project"] == key]
    cells = known["cells"]
    assert {entry["id"] for cell in cells for entry in cell["last"]} <= set(shown) | set(named)
    assert len(page["named_runs"]) <= record.LAST_RUNS * len(cells)

    every = [*shown.values(), *named.values()]
    entries = [run for run in every if run["state"] in store_mod.RUN_SETTLED]
    assert {run["id"] for run in entries} & set(shown), "settled runs in the window"
    assert {run["id"] for run in entries} >= set(named), "and every named run is settled"
    live = set(shown[review.id])
    for run in entries:
        assert not set(loop.REVIEW_FACTS) & set(run), f"{run['id']} is a history entry"
        assert set(run) - {"title"} == live - set(loop.REVIEW_FACTS), (
            f"{run['id']}: a history entry keeps every fact but the journal and review facts"
        )
        stored = store.run(run["id"])
        assert stored is not None and stored.updated_ms > stored.started_ms
        assert {fact: run.get(fact) for fact in ENTRY_FACTS} == {
            **told[run["id"]],
            "updated_ms": stored.updated_ms,
        }, f"{run['id']}: its entry names its work, who built it, how and when it ended"
    for run in (shown[building.id], shown[review.id]):
        assert set(loop.REVIEW_FACTS) <= set(run), "work in hand and in review keep their facts"
        assert [line["kind"] for line in run["journal"]] == ["stage", "note"]
    assert sorted(read) == sorted([building.id, review.id]), "a settled run's journal is not read"
    assert {named[run.id]["title"] for run in fixes} == {"Sort by the day written"}
    assert named[fixes[0].id]["state"] == "merged" and named[fixes[0].id]["updated_ms"] > 0


#: Folio's note on a run whose follow-up found its work gone (``builder.execute``).
GONE = "its proposal or project is gone"


@pytest.mark.parametrize("ends", ["closed", "rejected", "failed", "merged"])
async def test_after_a_refused_merge_the_entry_says_why_the_run_ended(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    """A rule refused the merge, and the pull request waited: meanwhile the run says that
    refusal. What came next is what the run's entry of the history says. Closed on GitHub,
    the run ended for that reason, and Folio wrote no other note: the entry says the
    refusal. Rejected by the person, or failed because the follow-up the person asked for
    found its work gone, Folio's own note says why, never the old refusal. Merged after all,
    the refusal is over: the entry says what the merge changed. The refusal stays on the run
    in every case."""
    await ready(world, tmp_path, mode=3)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    world.host.set(1, checks="passing")
    world.host.refuse_merge = "At least 1 approving review is required"
    await world.folio.tick()
    waiting = world.store.run(run.id)
    assert waiting is not None and waiting.state == "review"
    refusal = str(waiting.data["merge_refused"])
    assert "approving review" in refusal
    page = await world.folio.overview()
    (shown,) = [shown for shown in page["runs"] if shown["id"] == run.id]
    assert shown["note"] == refusal, "while it waits, the run says why its merge was refused"

    if ends == "closed":
        world.host.set(1, state="CLOSED")  # closed on GitHub
        await world.folio.tick()
    elif ends == "rejected":
        await world.folio.reject(run.id)
    elif ends == "failed":
        with monkeypatch.context() as gone:
            gone.setattr(world.store, "proposal", lambda _id: None)  # its work left the store
            await world.folio.changes(run.id, "Also add sub(a, b).")
            await world.finish_runs()
    else:
        world.host.refuse_merge = ""  # the review the rule asked for was given
        await world.folio.tick()
    state, note, says = {
        "closed": ("closed", "", refusal),
        "rejected": ("closed", "rejected", "rejected"),
        "failed": ("failed", GONE, GONE),
        "merged": ("merged", "", ""),
    }[ends]
    settled = world.store.run(run.id)
    assert settled is not None and (settled.state, settled.note) == (state, note)
    assert settled.data["merge_refused"] == refusal
    summary = str(settled.data["summary"])
    assert summary

    page = await world.folio.overview()
    (entry,) = [shown for shown in page["runs"] if shown["id"] == run.id]
    assert "journal" not in entry, "an entry of the history"
    assert entry["summary"] == summary
    assert entry["note"] == says, "why it ended, as Folio knows it; a merge ends a refusal"


# ------------------------------------------------------------------ a source rests


def _three_unwanted(source: str = "scout") -> list[Proposal]:
    return [
        proposal("a", source=source, state="declined", at=100, run="ra"),
        proposal("b", source=source, state="discarded", at=200),
        proposal("c", source=source, state="declined", at=300, run="rc"),
    ]


def test_a_source_rests_after_three_unwanted_proposals_in_a_row(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    two = _three_unwanted()[:2]
    assert record.sync_rests(store, "k", two, 250) is False
    assert record.resting(store, "k", 250) == {}

    proposals = _three_unwanted()
    assert record.sync_rests(store, "k", proposals, 400) is True
    rest = record.resting(store, "k", 400)["scout"]
    assert (rest.since_ms, rest.until_ms) == (300, 300 + 14 * DAY)
    assert (rest.declined, rest.discarded) == (2, 1)
    shown = record.to_json([], proposals, record.resting(store, "k", 400))["sources"][0]
    assert shown["rest"] == {
        "since_ms": 300,
        "until_ms": 300 + 14 * DAY,
        "declined": 2,
        "discarded": 1,
    }
    assert record.sync_rests(store, "k", proposals, 500) is False, "the same three count once"

    # A failed run in between breaks the row: three in a row are needed.
    other = FolioStore(tmp_path / "g.db")
    broken = [*_three_unwanted()[:2], proposal("f", state="failed", at=250), _three_unwanted()[2]]
    assert record.sync_rests(other, "k", broken, 400) is False

    # The person's own ideas are never rested.
    assert record.sync_rests(other, "k", _three_unwanted("person"), 400) is False


def test_a_rest_ends_with_a_merge_or_after_fourteen_days(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    proposals = _three_unwanted()
    record.sync_rests(store, "k", proposals, 400)

    late = 300 + 14 * DAY + 1
    assert record.resting(store, "k", late - 2) != {}
    assert record.resting(store, "k", late) == {}, "fourteen days are over"
    assert record.sync_rests(store, "k", proposals, late) is False, "and no second rest begins"
    assert record.resting(store, "k", late) == {}

    merged = [*proposals, proposal("d", state="merged", at=500, run="rd")]
    assert record.sync_rests(store, "k", merged, 600) is True
    assert record.resting(store, "k", 600) == {} and store.rests("k") == []

    # Three more unwanted ones after the merge begin a new rest.
    again = [*merged, *(proposal(f"n{n}", state="discarded", at=700 + n) for n in range(3))]
    assert record.sync_rests(store, "k", again, 800) is True
    assert record.resting(store, "k", 800)["scout"].discarded == 3


def _add(world: World, key: str, title: str, *, source: str = "scout", kind: str = "chore") -> Any:
    """A proposal of ``source`` in the project, stored as the scouts store one."""
    added = world.store.add_proposal(
        Proposal(id="", project=key, source=source, kind=kind, title=title, prompt="p")
    )
    assert added is not None
    return added


async def _discard_three(world: World, key: str) -> None:
    """The person discards three proposals of the scouts in a row."""
    for title in ("first", "second", "third"):
        await world.folio.discard(_add(world, key, title).id)


async def test_folio_starts_nothing_from_a_rested_source(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = await ready(world, tmp_path, mode=2)
    await _discard_three(world, key)
    assert set(record.resting(world.store, key, loop.now_ms())) == {"scout"}
    assert world.folio._next() is None, "the one free proposal comes from the rested source"

    page = await world.folio.overview()
    waiting = next(p for p in page["proposals"] if p["title"] == "Add a mul function")
    assert waiting["rested"] is True and waiting["needs_seal"] is True, "the person can seal it"
    rest = next(r for r in page["record"] if r["project"] == key)["sources"][0]["rest"]
    assert (rest["declined"], rest["discarded"]) == (0, 3)

    idea = world.store.add_proposal(
        Proposal(id="", project=key, source="idea", kind="fix", title="An idea", prompt="p")
    )
    assert idea is not None
    chosen = world.folio._next()
    assert chosen is not None and chosen.proposal.id == idea.id

    # Sealed by the person, the rested proposal still starts, and first.
    await world.folio.seal(waiting["id"])
    sealed = world.folio._next()
    assert sealed is not None and sealed.proposal.id == waiting["id"] and sealed.reason == "sealed"
    world.store.update_proposal(waiting["id"], state="proposed", sealed=False)

    # Fourteen days later Folio starts from the source again, in the old order.
    later = loop.now_ms() + 14 * DAY + 1000
    monkeypatch.setattr(loop, "now_ms", lambda: later)
    back = world.folio._next()
    assert back is not None and back.proposal.id == waiting["id"]


async def test_a_merge_brings_a_rested_source_back(world: World, tmp_path: Path) -> None:
    key = await ready(world, tmp_path, mode=2)
    await _discard_three(world, key)
    waiting = world.store.proposals(project=key, states=("proposed",))[0]
    more = _add(world, key, "More of the same")
    assert world.folio._next() is None

    # The person sealed the waiting one and it was merged: written here as review.settle
    # writes it, without the build.
    await asyncio.sleep(0.01)
    world.store.update_proposal(waiting.id, state="merged")
    assert world.folio._next() is None, "the pass has not counted the merge yet"
    assert world.folio.learn() is True
    assert record.resting(world.store, key, loop.now_ms()) == {}, "a merge ends the rest"
    chosen = world.folio._next()
    assert chosen is not None and chosen.proposal.id == more.id


# ------------------------------------------------------------------ goals


def _open(store: FolioStore, kind: str = "") -> list[Goal]:
    found = store.goals("k", states=("open",))
    return [g for g in found if not kind or g.kind == kind]


def _numbers(goal: Goal) -> dict[str, Any]:
    """What a goal's metric ended at, without the readings of its guardrails."""
    return {"counted": goal.result["counted"], "value": goal.result["value"]}


def test_the_level_rule_is_a_goal_and_is_met_with_its_numbers(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    proposals = [proposal("p"), proposal("big", level=2)]
    assert goals.review(store, "k", [], proposals, 1_000) is True
    (goal,) = _open(store)
    assert (goal.kind, goal.subject, goal.metric) == ("level", "1", "clean_runs")
    assert (goal.target, goal.span, goal.unit) == (3, 5, "runs")
    assert goal.baseline == {"counted": 0, "value": 0}
    assert goals.review(store, "k", [], proposals, 1_001) is False, "one such goal at a time"

    # Runs at another level, declined runs and runs from before the goal do not count.
    early = history("p", "cc", start=10)
    noise = [*history("big", "cc", start=2_000), ended("d", "p", "declined", 2_050)]
    four = history("p", "cxfc", start=3_000)
    assert goals.review(store, "k", early + noise + four, proposals, 4_000) is False
    (shown,) = goals.page(store, "k", early + noise + four, proposals)
    assert shown["state"] == "open" and shown["progress"] == {"counted": 4, "value": 2}

    five = [*four, *history("p", "c", start=3_100)]
    assert goals.review(store, "k", early + noise + five, proposals, 5_000) is True
    settled = store.goals("k", states=("met",))
    assert [(_numbers(g), g.target, g.settled_ms) for g in settled] == [
        ({"counted": 5, "value": 3}, 3, 5_000)
    ]
    assert store.lessons("k") == [], "a goal that is met teaches no lesson"
    # The project is at level 2 now: the next goal counts level-2 runs.
    (following,) = _open(store, "level")
    assert following.subject == "2" and following.after_ms >= 5_000
    assert following.baseline == {"counted": 2, "value": 2}


def test_a_missed_level_goal_stays_in_the_history_and_leaves_a_lesson(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    proposals = [proposal("p")]
    goals.review(store, "k", [], proposals, 1_000)
    runs = history("p", "cfxrc", start=2_000)
    assert goals.review(store, "k", runs, proposals, 3_000) is True
    (missed,) = store.goals("k", states=("missed",))
    assert _numbers(missed) == {"counted": 5, "value": 2} and missed.target == 3
    lesson = store.lessons("k")[0]["text"]
    assert "2 of 5 level-1 runs merged unchanged, the goal was 3" in lesson
    (again,) = _open(store, "level")
    assert again.subject == "1" and again.baseline == {"counted": 5, "value": 2}
    shown = goals.page(store, "k", runs, proposals)
    assert [g["state"] for g in shown] == ["open", "missed"], "the open goal first"
    assert shown[1]["progress"] == {"counted": 5, "value": 2}


def _unwanted_twice() -> list[Proposal]:
    return [
        proposal("m", state="merged", at=10, run="rm"),
        proposal("a", state="declined", at=20, run="ra"),
        proposal("b", state="discarded", at=30),
    ]


@pytest.mark.parametrize(
    ("ends", "state", "value"),
    [
        (("merged", "declined", "merged", "failed"), "met", 1),
        (("declined", "merged", "discarded", "merged"), "missed", 2),
    ],
)
def test_a_source_is_asked_to_propose_better_work(
    tmp_path: Path, ends: tuple[str, ...], state: str, value: int
) -> None:
    store = FolioStore(tmp_path / "f.db")
    proposals = _unwanted_twice()
    goals.review(store, "k", [], proposals[:2], 100)
    assert _open(store, "source") == [], "one unwanted proposal is not enough"
    goals.review(store, "k", [], proposals, 200)
    (goal,) = _open(store, "source")
    assert (goal.subject, goal.metric, goal.unit) == ("scout", "bad_proposals", "proposals")
    assert (goal.target, goal.span) == (1, 4)
    assert goal.baseline == {"counted": 3, "value": 2}

    later = [proposal(f"n{n}", state=end, at=300 + n) for n, end in enumerate(ends)]
    other = [proposal("i", source="idea", state="declined", at=250)]
    goals.review(store, "k", [], proposals + other + later[:3], 400)
    assert _open(store, "source") != [], "three of four: the window is not full yet"
    goals.review(store, "k", [], proposals + other + later, 500)
    (done,) = store.goals("k", states=(state,))
    assert done.kind == "source" and _numbers(done) == {"counted": 4, "value": value}
    lessons = [row["text"] for row in store.lessons("k")]
    if state == "missed":
        assert "2 of 4 proposals from the source 'scout' were declined or discarded" in lessons[0]
        assert _open(store, "source") != [], "two of its last four: the goal is set again"
    else:
        assert lessons == [] and _open(store, "source") == []


@pytest.mark.parametrize(
    ("after", "state", "value"), [((0, 1, 1, 2, 0), "met", 1.0), ((2, 2, 3, 0, 0), "missed", 2.0)]
)
def test_many_follow_up_orders_become_a_goal(
    tmp_path: Path, after: tuple[int, ...], state: str, value: float
) -> None:
    store = FolioStore(tmp_path / "f.db")
    proposals = [proposal("p")]
    calm = [ended(f"c{n}", "p", "merged", 10 + n, nudges=2) for n in range(5)]
    goals.review(store, "k", calm, proposals, 100)
    assert _open(store, "nudges") == [], "a median of 2 is not above 2"

    pushed = [ended(f"h{n}", "p", "merged", 200 + n, nudges=n) for n in (3, 4, 3, 0, 5)]
    goals.review(store, "k", calm + pushed, proposals, 300)
    (goal,) = _open(store, "nudges")
    assert (goal.metric, goal.target, goal.span, goal.unit) == ("median_nudges", 1, 5, "runs")
    assert goal.baseline == {"counted": 5, "value": 3.0}

    next_runs = [ended(f"n{n}", "p", "merged", 400 + n, nudges=x) for n, x in enumerate(after)]
    goals.review(store, "k", calm + pushed + next_runs, proposals, 500)
    done = [g for g in store.goals("k", states=(state,)) if g.kind == "nudges"]
    assert [_numbers(g) for g in done] == [{"counted": 5, "value": value}]
    told = [row["text"] for row in store.lessons("k") if "follow-up orders" in row["text"]]
    assert bool(told) is (state == "missed")
    if told:
        assert "the median over 5 runs was 2, the goal was at most 1" in told[0]


def test_never_more_than_two_goals_are_open(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    proposals = [
        proposal("p", state="merged", at=1),
        *_unwanted_twice()[1:],
        proposal("i1", source="idea", state="discarded", at=40),
        proposal("i2", source="idea", state="declined", at=50),
    ]
    pushed = [ended(f"h{n}", "p", "failed", 60 + n, nudges=5) for n in range(5)]
    assert len(goals._wanted("k", pushed, proposals)) == 4
    goals.review(store, "k", pushed, proposals, 100)
    goals.review(store, "k", pushed, proposals, 200)
    opened = sorted((g.kind, g.subject) for g in _open(store))
    assert opened == [("level", "1"), ("source", "scout")]


def test_a_goal_keeps_what_it_asked_for(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    goals.review(store, "k", [], [proposal("p")], 1_000)
    (goal,) = _open(store)
    store.settle_goal(goal, "missed", {"counted": 5, "value": 0}, 2_000)
    (kept,) = store.goals("k", states=("missed",))
    assert (kept.metric, kept.target, kept.span, kept.baseline) == (
        "clean_runs",
        3,
        5,
        {"counted": 0, "value": 0},
    )
    writers = [name for name in dir(store) if "goal" in name and not name.startswith("_")]
    assert sorted(writers) == ["goals", "open_goal", "settle_goal"], "no way to edit a target"


async def test_goals_are_set_by_the_pass_and_shown_on_the_page(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=1)
    await world.folio.tick()
    page = await world.folio.overview()
    (goal,) = [g for g in page["goals"] if g["project"] == key]
    assert (goal["kind"], goal["subject"], goal["target"], goal["span"]) == ("level", "1", 3, 5)
    assert goal["state"] == "open" and goal["progress"] == {"counted": 0, "value": 0}
    assert goal["baseline"] == {"counted": 0, "value": 0}
    assert {r["project"] for r in page["record"]} == {key}


# ------------------------------------------------------------------ the choice


def _candidate(ident: str, states: str | None, *, source: str = "scout", at: int = 0) -> Any:
    """A proposal Folio may start; ``states`` is how the runs of its kind of work ended."""
    offered = proposal(ident, source=source, kind=ident, at=at)
    done = proposal(f"{ident}-done", source=source, kind=ident)
    cells = record.cells(history(done.id, states or ""), {done.id: done})
    project = SimpleNamespace(key="k")
    return choice.Candidate(offered, project, cells.get(record.cell_of(offered)))


def test_the_kind_of_work_folio_knows_least_about_comes_first() -> None:
    known, thin, fresh = _candidate("a", "ccf"), _candidate("b", "c"), _candidate("c", None)
    picked = choice.choose([known, thin, fresh])
    assert picked is not None and picked.proposal.id == "c" and picked.reason == "new"
    picked = choice.choose([known, thin])
    assert picked is not None and picked.proposal.id == "b"
    assert (picked.reason, picked.fields) == ("fewest", {"n": 1})
    alone = choice.choose([known])
    assert alone is not None and alone.reason == "only"
    assert choice.choose([]) is None


def test_among_equally_known_kinds_the_least_certain_outcome_comes_first() -> None:
    sure, unsure = _candidate("a", "cccc"), _candidate("b", "cfcf", source="idea", at=9)
    picked = choice.choose([sure, unsure])
    assert picked is not None and picked.proposal.id == "b"
    assert (picked.reason, picked.fields) == ("uncertain", {"clean": 2, "n": 4})

    # Nothing to tell them apart: the old order decides (the source, then the oldest).
    older = _candidate("c", "cf", source="idea", at=1)
    newer = _candidate("d", "fc", source="idea", at=2)
    issue = _candidate("e", "cf", source="issue", at=3)
    picked = choice.choose([newer, older])
    assert picked is not None and picked.proposal.id == "c" and picked.reason == "order"
    picked = choice.choose([newer, older, issue])
    assert picked is not None and picked.proposal.id == "e"


def test_a_mastered_kind_is_skipped_while_another_choice_exists() -> None:
    mastered = _candidate("a", "ccccc")
    busy = _candidate("b", "cfcfcfc")
    picked = choice.choose([mastered, busy])
    assert picked is not None and picked.proposal.id == "b", "although it has more runs"
    assert (picked.reason, picked.fields) == ("unmastered", {"n": 7})
    # Nothing but mastered kinds: one of them starts, the less certain one first.
    both = choice.choose([mastered, _candidate("c", "fcccc", at=5)])
    assert both is not None and both.proposal.id == "c"
    assert (both.reason, both.fields) == ("mastered", {"clean": 4, "n": 5})


async def test_folio_starts_the_least_known_kind_and_says_why(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = await ready(world, tmp_path, mode=2)
    monkeypatch.setattr(loop, "MAX_AUTO_RUNS_PER_DAY", 99)
    first = world.store.proposals(project=key)[0]  # scout, feature, level 1: the old first choice
    done = _add(world, key, "Done", kind="feature")
    for _ in range(2):
        run = world.store.open_run(done, 2)
        world.store.save_run(run, state="merged", stage="done")
    world.store.update_proposal(done.id, state="merged")
    idea = _add(world, key, "A test", source="idea", kind="test")

    chosen = world.folio._next()
    assert chosen is not None and chosen.proposal.id == idea.id, "no run of that kind yet"
    assert chosen.reason == "new"

    def declines(thread: FakeThread, sid: str, turn: str) -> None:
        thread.say(sid, turn, "The project does this already. Nothing was changed.")

    world.thread.script = [declines]
    await world.folio.tick()
    await world.finish_runs()
    started = world.store.proposal(idea.id)
    assert started is not None and started.run and started.state == "declined"
    lines = world.store.journal(started.run)
    assert lines[0]["kind"] == "choice"
    assert lines[0]["text"] == "Chosen because no run of this kind of work has finished here yet."

    # What the person sealed still comes first, although another kind is less known.
    other = _add(world, key, "Another idea", source="idea", kind="chore")
    free = world.folio._next()
    assert free is not None and free.proposal.id == other.id
    await world.folio.seal(first.id)
    world.thread.script = [declines]
    await world.folio.tick()
    await world.finish_runs()
    sealed = world.store.proposal(first.id)
    assert sealed is not None and sealed.run
    line = world.store.journal(sealed.run)[0]
    assert (line["kind"], line["text"]) == ("choice", "Started because you approved it.")
    assert world.store.proposal(other.id).state == "proposed", "the free one waits its turn"
