"""Folio as a learning system: declined runs, the record, rests, its own goals, the choice."""

from __future__ import annotations

import asyncio
import json
import math
import random
import sqlite3
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.folio import capability, choice, goals, loop, policy, record, scouts
from dodaios.folio import store as store_mod
from dodaios.folio.github import Pull
from dodaios.folio.store import FolioStore, Goal, Proposal, Run
from dodaios.i18n import t
from dodaios.i18n.locales import SUPPORTED_LOCALES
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
    project: str = "k",
) -> Proposal:
    return Proposal(
        id=ident,
        project=project,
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
    ident: str,
    of: str,
    state: str,
    at: int,
    *,
    corrected: bool = False,
    nudges: int = 0,
    level: int = 1,
) -> Run:
    """A settled run of proposal ``of`` that ended at ``at``, opened at ``level``."""
    data = {"corrected": corrected, "nudges": nudges}
    return Run(
        id=ident, proposal=of, project="k", state=state, data=data, updated_ms=at, level=level
    )


def history(of: str, states: str, *, start: int = 1) -> list[Run]:
    """Runs of proposal ``of``, the oldest first: ``c`` clean, ``x`` corrected, ``f`` failed,
    ``r`` closed, ``d`` declined."""
    kinds = {"c": "merged", "x": "merged", "f": "failed", "r": "closed", "d": "declined"}
    return [
        ended(f"{of}-{start + n}", of, kinds[mark], start + n, corrected=mark == "x")
        for n, mark in enumerate(states)
    ]


def keep(store: FolioStore, runs: Sequence[Run] = (), proposals: Sequence[Proposal] = ()) -> None:
    """Write ``runs`` and ``proposals`` into ``folio.db`` as they are: the table then holds the
    page of the record a test passes, as it does in Folio. A run of one of ``proposals`` is
    in that proposal's cell and at its level, as ``FolioStore.open_run`` records it."""
    for rows in (runs, proposals):
        assert len({row.id for row in rows}) == len(rows), "a page holds each row once"
    levels = {p.id: p.level for p in proposals}
    cells = {p.id: store_mod.scope(p.source, p.kind, p.level) for p in proposals}
    conn, lock = store.database()
    with lock, conn:
        for p in proposals:
            conn.execute(
                f"INSERT OR REPLACE INTO proposals ({store_mod._PROPOSAL_COLS})"  # noqa: S608 - fixed columns
                f" VALUES ({', '.join('?' * 20)})",
                (
                    *(p.id, p.project, p.source, p.kind, p.title, p.why, p.prompt),
                    *(p.hypothesis, p.measure, p.objection, p.size, p.level),
                    *(json.dumps(p.evidence), p.state, int(p.sealed), p.note, p.run),
                    *(p.dedupe or p.id, p.created_ms, p.updated_ms),
                ),
            )
        for run in runs:
            run.level = levels.get(run.proposal, run.level)
            run.cell = cells.get(run.proposal, run.cell)
            conn.execute(
                f"INSERT OR REPLACE INTO runs ({store_mod._RUN_COLS}, corrected, nudges)"  # noqa: S608 - fixed columns
                f" VALUES ({', '.join('?' * 15)})",
                (
                    *(run.id, run.proposal, run.project, run.mode, run.state, run.stage),
                    *(json.dumps(run.data), run.note, run.started_ms, run.updated_ms),
                    *(run.cell, run.level, int(run.keeps_record)),
                    *(int(store_mod.corrected(run.data)), store_mod.nudges(run.data)),
                ),
            )


def kept(runs: Sequence[Run] = (), proposals: Sequence[Proposal] = ()) -> FolioStore:
    """A ``folio.db`` in memory that holds ``runs`` and ``proposals`` (:func:`keep`)."""
    store = FolioStore(Path(":memory:"))
    keep(store, runs, proposals)
    return store


def cells_of(runs: Sequence[Run], proposals: Sequence[Proposal]) -> dict[Any, record.Cell]:
    """The kinds of work of project ``k`` as ``record.cells`` reads them from ``folio.db``
    once it holds ``runs`` and ``proposals``."""
    return record.cells(kept(runs, proposals), "k")


def shown_of(runs: Sequence[Run], proposals: Sequence[Proposal], now: int) -> dict[str, Any]:
    """Project ``k``'s record as the page draws it once ``folio.db`` holds ``runs`` and
    ``proposals``."""
    return record.to_json(cells_of(runs, proposals), list(proposals), {}, now)


def reviewed(
    store: FolioStore, runs: list[Run], proposals: list[Proposal], now: int, **kwargs: Any
) -> bool:
    """``goals.review`` once ``folio.db`` holds ``runs`` and ``proposals`` (:func:`keep`)."""
    keep(store, runs, proposals)
    return goals.review(store, "k", now, **kwargs)


#: Goal values a learned policy might hold: a source goal asking for none of 6 next
#: proposals, from 6 before it, and a follow-up goal over 7 runs from 7.
_GOAL_VALUES: dict[str, int] = {
    "goal.source_target": 0,
    "goal.source_span": 6,
    "goal.source_look": 6,
    "goal.nudges_span": 7,
    "goal.nudges_look": 7,
}


def _source_goal_record() -> list[Proposal]:
    """Six decided proposals of the issues, the newest 2 declined: the shipped rule asks for
    a source goal on the last 4."""
    older = [proposal(f"m{n}", source="issue", state="merged", at=10 + n) for n in range(4)]
    newer = [proposal(f"d{n}", source="issue", state="declined", at=20 + n) for n in range(2)]
    for one in [*older, *newer]:
        one.updated_ms = one.created_ms
    return [*older, *newer]


@pytest.mark.parametrize("held", ["in-the-store", "in-effect"])
def test_a_goal_is_opened_and_measured_with_the_values_folio_ships_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: str
) -> None:
    """A goal's target, window and baseline are its yardstick: never the policy's, whatever
    its store holds. Goal values written into the learned values' file have no effect, and
    neither do they when a policy in effect holds them: the source goal opens with the
    shipped target, span and look (docs/folio.md, "Goals Folio sets itself")."""
    if held == "in-the-store":
        path = tmp_path / policy.FILE_NAME
        path.write_text(
            json.dumps({name: policy.text_for(name, v) for name, v in _GOAL_VALUES.items()}),
            encoding="utf-8",
        )
        monkeypatch.setattr(policy, "current", policy.PolicyStore(path).policy)
    else:
        learned = policy.Policy.of(_GOAL_VALUES)
        monkeypatch.setattr(policy, "current", lambda: learned)
    store = FolioStore(tmp_path / "f.db")
    reviewed(store, [], _source_goal_record(), 100)
    (goal,) = [g for g in store.goals("k", states=("open",)) if g.kind == "source"]
    assert (goal.target, goal.span) == (goals.SOURCE_TARGET, goals.SOURCE_SPAN) == (1, 4)
    assert goal.baseline["counted"] == goals.SOURCE_LOOK == 4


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
    clean = history("p", "ccc")
    declined = history("p", "ddddd", start=10)
    assert capability.level(clean)["now"] == 2
    assert capability.level(clean + declined) == capability.level(clean)
    nothing = {"now": 1, "settled": 0, "merged": 0, "clean": 0}
    assert capability.level(declined) == nothing


def _written_by_an_earlier_version(path: Path) -> None:
    """Make ``path`` a file whose runs an earlier version wrote: one from before runs kept
    ``keeps_record``. Only such runs are read anew when the file opens (``store.py``)."""
    db = sqlite3.connect(path)
    db.execute("ALTER TABLE runs DROP COLUMN keeps_record")
    db.commit()
    db.close()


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
    _written_by_an_earlier_version(tmp_path / "f.db")

    again = FolioStore(tmp_path / "f.db")
    states = {p.id: (p.state, p.note) for p in again.proposals()}
    assert states["wrong"] == ("declined", "The words are search patterns, not notes.")
    assert states["stuck"] == ("failed", "no progress after 2 follow-up orders")
    runs = {r.proposal: (r.state, r.note) for r in again.runs()}
    assert runs == states
    assert capability.level(again.runs())["settled"] == 1, "only the real failure counts"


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
    _written_by_an_earlier_version(tmp_path / "f.db")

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
        ended("idea-1", "idea", "declined", 20, nudges=4, level=2),
        ended("idea-2", "idea", "merged", 21, nudges=1, level=2),
        ended("held", "idea", "stopped", 22, nudges=9, level=2),
        ended("gone", "nobody", "merged", 23),
    ]
    runs[0].data["nudges"], runs[1].data["nudges"], runs[2].data["nudges"] = 3, 1, 2
    known = shown_of(runs, proposals, 30)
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
    proposals = [proposal("p")]

    def progress(states: str) -> dict[str, Any]:
        return cells_of(history("p", states), proposals)[("scout", "fix", 1)].progress()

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
    proposals = [proposal("p")]

    def cell(states: str) -> record.Cell:
        return cells_of(history("p", states), proposals)[("scout", "fix", 1)]

    assert cell("cccc").mastered is False, "four runs are too few"
    assert cell("fcccc").mastered is True
    assert cell("ccccff").mastered is False, "the last five decide"
    assert cell("cccfc").mastered is True
    assert cell("fccccf").mastered is False, "four of five, but not the newest"


def test_mastered_work_that_slips_loses_ground_and_work_that_never_merges_rests() -> None:
    proposals = [proposal("p")]

    def shown(states: str, now: int = 100) -> dict[str, Any]:
        (cell,) = shown_of(history("p", states), proposals, now)["cells"]
        return cell

    # Oldest first. Mastered after five clean runs; one failed run since, then two more.
    assert (shown("ccccc")["mastered"], shown("ccccc")["standing"]) == (True, "")
    assert (shown("cccccf")["mastered"], shown("cccccf")["standing"]) == (False, "losing")
    assert shown("cccccfff")["standing"] == "losing"
    assert shown("cccccfffff")["standing"] == "losing", "mastered just before the fifth since"
    assert shown("ccccf")["standing"] == "", "four clean runs were never mastered"
    assert shown("cccccfffff" + "c")["standing"] == "", "six runs since it was mastered"
    assert shown("cfcfcfcf")["standing"] == ""

    # Six settled runs in a row without a clean merge: the kind of work rests, fourteen days
    # from the newest of them, and a clean merge ends the rest.
    assert shown("xfffr")["standing"] == "", "five are not enough"
    assert shown("xfffrd")["standing"] == "resting", "corrected, failed, closed, declined"
    assert shown("xfffrd", 6 + record.REST_MS)["standing"] == "", "fourteen days later"
    assert shown("xfffrdc")["standing"] == ""
    assert shown("cccccffffff")["standing"] == "resting", "a rest goes before losing ground"
    found = cells_of(history("p", "ffffff"), proposals)
    assert record.resting_cells(found, 100) == {("scout", "fix", 1)}
    assert record.resting_cells(found, 6 + record.REST_MS) == frozenset()


def test_declined_runs_count_in_neither_direction_of_the_level(tmp_path: Path) -> None:
    """Level-1 runs, the oldest first: 4 clean, 1 failed, then 2 the coding agent declined
    and 1 that was stopped. The level is read from the last 5 counted runs of the level in
    folio.db, and a declined or stopped run is not one: 4 clean and 1 failed, so the project
    is at level 2."""
    store = FolioStore(tmp_path / "f.db")
    keep(store, [*history("p", "ccccfdd"), ended("p-held", "p", "stopped", 8)], [proposal("p")])
    looked = capability.last_runs(store, "k")
    assert [run.state for run in looked] == ["failed", *["merged"] * 4]
    assert capability.level(looked)["now"] == 2


def test_a_kind_of_work_counts_every_run_and_reads_its_newest_ten() -> None:
    """Fifteen old runs that failed after 3 follow-up orders each, then ten clean runs without
    one: folio.db gives the kind of work its newest 10 one by one, and counts all 25, the
    median of their follow-up orders too (3, as 15 of 25 needed 3)."""
    runs = [ended(f"o{n:02d}", "p", "failed", 1 + n, nudges=3) for n in range(15)]
    runs += [ended(f"n{n:02d}", "p", "merged", 100 + n) for n in range(10)]
    ((key, cell),) = cells_of(runs, [proposal("p")]).items()
    assert key == ("scout", "fix", 1) and record.NEWEST == 10
    assert cell.outcomes == ("clean",) * 10 and cell.runs[0] == "n09"
    assert (cell.settled, cell.clean, cell.count("failed"), cell.nudges) == (25, 10, 15, 3.0)
    assert cell.older == (0, 0, 0, 15, 0)


def test_how_a_run_ended_is_counted_as_it_was_saved(tmp_path: Path) -> None:
    """``save_run`` keeps whether the person changed a merge and how many follow-up orders
    the run needed where a kind of work's runs are counted, so its counts say what its runs
    say."""
    store = FolioStore(tmp_path / "f.db")
    work = store.add_proposal(replace(proposal("p"), dedupe="p"))
    assert work is not None
    for corrected, nudges in ((True, 2), (False, 4), (False, 0)):
        store.save_run(store.open_run(work, 1), state="merged", corrected=corrected, nudges=nudges)
    (cell,) = record.cells(store, "k").values()
    assert (cell.count("clean"), cell.count("corrected"), cell.nudges) == (2, 1, 2.0)
    assert cell.outcomes.count("corrected") == 1


def test_a_cell_is_read_from_folio_db_as_the_choice_tests_build_it() -> None:
    """The choice's tests build each kind of work without a file (:func:`_cell`); folio.db
    gives the same for the same runs, also past the newest it reads one by one."""
    for states in ("", "c", "cfx", "ccccfcccc", "fdrxc" * 4):
        runs = history("p", states)
        built = _cell(runs, proposal("p"))
        read = cells_of(runs, [proposal("p")]).get(("scout", "fix", 1))
        assert (built is None) == (read is None), states
        if built is not None and read is not None:
            assert (built.outcomes, built.runs, built.ended_ms) == (
                read.outcomes,
                read.runs,
                read.ended_ms,
            )
            assert [built.count(n) for n in record.OUTCOMES] == [
                read.count(n) for n in record.OUTCOMES
            ]


async def test_what_the_person_sealed_starts_oldest_first_and_by_id_in_one_millisecond(
    world: World, tmp_path: Path
) -> None:
    """Two proposals sealed in the same millisecond: the one whose id comes first starts
    first, the order every read of the store gives (``store.end_key``)."""
    key = await ready(world, tmp_path, mode=1)
    store = world.store
    (work,) = store.proposals(project=key)
    for ident in ("b-sealed", "a-sealed"):
        store.add_proposal(replace(work, id=ident, dedupe=ident, title=ident))
    conn, lock = store.database()
    with lock, conn:
        conn.execute(
            "UPDATE proposals SET state = 'queued', updated_ms = 5 WHERE id LIKE '%-sealed'"
        )
    chosen = world.folio._next()
    assert chosen is not None and (chosen.proposal.id, chosen.reason) == ("a-sealed", "sealed")


def test_a_cell_names_its_last_five_settled_runs_the_newest_first() -> None:
    proposals = [proposal("p")]

    def last(states: str) -> list[dict[str, object]]:
        (cell,) = shown_of(history("p", states), proposals, 10)["cells"]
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
    (cell,) = shown_of(held, proposals, 10)["cells"]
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
    building = store.save_run(building, nudges=2)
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
    assert [shown[building.id]["nudges"], shown[review.id]["nudges"]] == [2, 0], (
        "work in hand says how often the agent was nudged"
    )
    assert sorted(read) == sorted([building.id, review.id]), "a settled run's journal is not read"
    assert {named[run.id]["title"] for run in fixes} == {"Sort by the day written"}
    assert named[fixes[0].id]["state"] == "merged" and named[fixes[0].id]["updated_ms"] > 0


async def test_every_way_a_run_settles_makes_it_an_entry_of_the_history(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """However a run settled (``RUN_SETTLED``: merged, closed, failed, declined or stopped),
    the page carries it as its entry of the history: without its journal and review facts,
    and its journal is not read. A run that never left this computer says so (``host``)."""
    key = await ready(world, tmp_path, mode=1)
    store = world.store
    added = store.add_proposal(
        Proposal(id="", project=key, source="scout", kind="fix", title="Sort", prompt="p")
    )
    assert added is not None
    ended: dict[str, str] = {}
    for state in store_mod.RUN_SETTLED:
        run = store.save_run(store.open_run(added, 1), state=state)
        store.write(run.id, "stage", f"a line of the journal of a {state} run")
        ended[run.id] = state
    read: list[str] = []
    journal = store.journal

    def reading(run_id: str, limit: int = 80) -> list[dict[str, Any]]:
        read.append(run_id)
        return journal(run_id, limit)

    monkeypatch.setattr(store, "journal", reading)
    page = await world.folio.overview()
    shown = {run["id"]: run for run in page["runs"] if run["id"] in ended}
    assert {run_id: run["state"] for run_id, run in shown.items()} == ended
    for run in shown.values():
        assert not set(loop.REVIEW_FACTS) & set(run), f"a {run['state']} run is a history entry"
        assert run["host"] == "local", f"a {run['state']} run stayed on this computer"
    assert not set(read) & set(ended), "a settled run's journal is not read"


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
    assert shown["host"] == "github", "its pull request is on GitHub"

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


async def test_the_page_says_a_refusal_only_for_a_run_that_has_not_merged_without_a_note(
    world: World, tmp_path: Path
) -> None:
    """What :func:`test_after_a_refused_merge_the_entry_says_why_the_run_ended` drives through
    a coding run and the fake GitHub, read straight from the store: no coding agent, so the
    folio-mutants gate judges by it in its light environment, where the coding threads'
    store (aiosqlite) is not installed. Every run here had its merge refused
    (``merge_refused``, as ``review`` writes it). Waiting, or closed without a note of
    Folio's, it says the refusal; rejected or failed, Folio's own note; merged, nothing:
    its entry says what the merge changed."""
    key = await ready(world, tmp_path, mode=3)
    store = world.store
    work = store.add_proposal(
        Proposal(id="", project=key, source="scout", kind="fix", title="Add mul", prompt="p")
    )
    assert work is not None
    refusal = "At least 1 approving review is required"
    says: dict[str, str] = {}
    for state, note, said in [
        ("review", "", refusal),
        ("closed", "", refusal),
        ("closed", "rejected", "rejected"),
        ("failed", GONE, GONE),
        ("merged", "", ""),
    ]:
        run = store.save_run(
            store.open_run(work, 3),
            state=state,
            note=note,
            merge_refused=refusal,
            summary="Adds mul with a test.",
        )
        says[run.id] = said
    page = await world.folio.overview()
    assert {run["id"]: run["note"] for run in page["runs"] if run["id"] in says} == says


# ------------------------------------------------------------------ a source rests


def _three_unwanted(source: str = "scout") -> list[Proposal]:
    return [
        proposal("a", source=source, state="declined", at=100, run="ra"),
        proposal("b", source=source, state="discarded", at=200),
        proposal("c", source=source, state="declined", at=300, run="rc"),
    ]


def test_a_source_rests_after_three_unwanted_proposals_in_a_row(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    keep(store, proposals=_three_unwanted()[:2])
    assert record.sync_rests(store, "k", 250) is False
    assert record.resting(store, "k", 250) == {}

    proposals = _three_unwanted()
    keep(store, proposals=proposals)
    assert record.sync_rests(store, "k", 400) is True
    rest = record.resting(store, "k", 400)["scout"]
    assert (rest.since_ms, rest.until_ms) == (300, 300 + 14 * DAY)
    assert (rest.declined, rest.discarded) == (2, 1)
    shown = record.to_json({}, proposals, record.resting(store, "k", 400), 400)["sources"][0]
    assert shown["rest"] == {
        "since_ms": 300,
        "until_ms": 300 + 14 * DAY,
        "declined": 2,
        "discarded": 1,
    }
    assert record.sync_rests(store, "k", 500) is False, "the same three count once"

    # A failed run in between breaks the row: three in a row are needed.
    other = FolioStore(tmp_path / "g.db")
    broken = [*_three_unwanted()[:2], proposal("f", state="failed", at=250), _three_unwanted()[2]]
    keep(other, proposals=broken)
    assert record.sync_rests(other, "k", 400) is False

    # The person's own ideas are never rested.
    mine = FolioStore(tmp_path / "h.db")
    keep(mine, proposals=_three_unwanted("person"))
    assert record.sync_rests(mine, "k", 400) is False


def test_a_rest_ends_with_a_merge_or_after_fourteen_days(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    keep(store, proposals=_three_unwanted())
    record.sync_rests(store, "k", 400)

    late = 300 + 14 * DAY + 1
    assert record.resting(store, "k", late - 2) != {}
    assert record.resting(store, "k", late) == {}, "fourteen days are over"
    assert record.sync_rests(store, "k", late) is False, "and no second rest begins"
    assert record.resting(store, "k", late) == {}

    keep(store, proposals=[proposal("d", state="merged", at=500, run="rd")])
    assert record.sync_rests(store, "k", 600) is True
    assert record.resting(store, "k", 600) == {} and store.rests("k") == []

    # Three more unwanted ones after the merge begin a new rest.
    keep(store, proposals=[proposal(f"n{n}", state="discarded", at=700 + n) for n in range(3)])
    assert record.sync_rests(store, "k", 800) is True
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

    # Fourteen days later Folio starts from the source again, in the old order (the lot,
    # which would draw this start, is left out: the order is what is looked at here).
    later = loop.now_ms() + 14 * DAY + 1000
    monkeypatch.setattr(loop, "now_ms", lambda: later)
    monkeypatch.setattr(choice, "LOT_ONE_IN", 10**9)
    back = world.folio._next()
    assert back is not None and back.proposal.id == waiting["id"] and not back.explored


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
    assert reviewed(store, [], proposals, 1_000) is True
    (goal,) = _open(store)
    assert (goal.kind, goal.subject, goal.metric) == ("level", "1", "clean_runs")
    assert (goal.target, goal.span, goal.unit) == (3, 5, "runs")
    assert goal.baseline == {"counted": 0, "value": 0}
    assert reviewed(store, [], proposals, 1_001) is False, "one such goal at a time"

    # Runs at another level, declined runs and runs from before the goal do not count.
    early = history("p", "cc", start=10)
    noise = [*history("big", "cc", start=2_000), ended("d", "p", "declined", 2_050)]
    four = history("p", "cxfc", start=3_000)
    assert reviewed(store, early + noise + four, proposals, 4_000) is False
    (shown,) = goals.page(store, "k")
    assert shown["state"] == "open" and shown["progress"] == {"counted": 4, "value": 2}

    five = [*four, *history("p", "c", start=3_100)]
    assert reviewed(store, early + noise + five, proposals, 5_000) is True
    settled = store.goals("k", states=("met",))
    assert [(_numbers(g), g.target, g.settled_ms) for g in settled] == [
        ({"counted": 5, "value": 3}, 3, 5_000)
    ]
    assert store.lessons("k") == [], "a goal that is met teaches no lesson"
    # The project is at level 2 now: the next goal counts level-2 runs.
    (following,) = _open(store, "level")
    assert following.subject == "2" and following.after_ms >= 5_000
    assert following.baseline == {"counted": 2, "value": 2}


def test_a_missed_level_goal_stays_in_the_history_with_its_cause(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    proposals = [proposal("p")]
    reviewed(store, [], proposals, 1_000)
    runs = history("p", "cfxrc", start=2_000)
    assert reviewed(store, runs, proposals, 3_000) is True
    (missed,) = store.goals("k", states=("missed",))
    assert _numbers(missed) == {"counted": 5, "value": 2} and missed.target == 3
    # Nothing ran before the goal: too few runs to tell, so chance, and chance teaches nothing.
    assert (missed.reason["cause"], missed.reason["counts"]["too_few"]) == ("chance", True)
    assert store.lessons("k") == []
    lesson = goals.lesson(missed, missed.result)
    assert "2 of 5 level-1 runs merged unchanged, the goal was 3" in lesson
    (again,) = _open(store, "level")
    assert again.subject == "1" and again.baseline == {"counted": 5, "value": 2}
    shown = goals.page(store, "k")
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
    reviewed(store, [], proposals[:2], 100)
    assert _open(store, "source") == [], "one unwanted proposal is not enough"
    reviewed(store, [], proposals, 200)
    (goal,) = _open(store, "source")
    assert (goal.subject, goal.metric, goal.unit) == ("scout", "bad_proposals", "proposals")
    assert (goal.target, goal.span) == (1, 4)
    assert goal.baseline == {"counted": 3, "value": 2}

    later = [proposal(f"n{n}", state=end, at=300 + n) for n, end in enumerate(ends)]
    other = [proposal("i", source="idea", state="declined", at=250)]
    reviewed(store, [], proposals + other + later[:3], 400)
    assert _open(store, "source") != [], "three of four: the window is not full yet"
    reviewed(store, [], proposals + other + later, 500)
    (done,) = store.goals("k", states=(state,))
    assert done.kind == "source" and _numbers(done) == {"counted": 4, "value": value}
    lessons = [row["text"] for row in store.lessons("k")]
    assert lessons == [], "a met goal teaches nothing, and neither does a miss by chance"
    if state == "missed":
        # 2 of 4 went well against 1 of 3 before: within what the baseline explains.
        assert done.reason["cause"] == "chance"
        said = goals.lesson(done, done.result)
        assert "2 of 4 proposals from the source 'scout' were declined or discarded" in said
        assert _open(store, "source") != [], "two of its last four: the goal is set again"
    else:
        assert _open(store, "source") == []


@pytest.mark.parametrize(
    ("after", "state", "value"), [((0, 1, 1, 2, 0), "met", 1.0), ((2, 2, 3, 0, 0), "missed", 2.0)]
)
def test_many_follow_up_orders_become_a_goal(
    tmp_path: Path, after: tuple[int, ...], state: str, value: float
) -> None:
    store = FolioStore(tmp_path / "f.db")
    proposals = [proposal("p")]
    calm = [ended(f"c{n}", "p", "merged", 10 + n, nudges=2) for n in range(5)]
    reviewed(store, calm, proposals, 100)
    assert _open(store, "nudges") == [], "a median of 2 is not above 2"

    pushed = [
        ended(f"h{i}", "p", "merged", 200 + i, nudges=n) for i, n in enumerate((3, 4, 3, 0, 5))
    ]
    reviewed(store, calm + pushed, proposals, 300)
    (goal,) = _open(store, "nudges")
    assert (goal.metric, goal.target, goal.span, goal.unit) == ("median_nudges", 1, 5, "runs")
    assert goal.baseline == {"counted": 5, "value": 3.0}

    next_runs = [ended(f"n{n}", "p", "merged", 400 + n, nudges=x) for n, x in enumerate(after)]
    reviewed(store, calm + pushed + next_runs, proposals, 500)
    done = [g for g in store.goals("k", states=(state,)) if g.kind == "nudges"]
    assert [_numbers(g) for g in done] == [{"counted": 5, "value": value}]
    assert store.lessons("k") == [], "a met goal teaches nothing, and neither does chance"
    if state == "missed":
        (missed,) = done
        assert missed.reason["cause"] == "chance"
        said = goals.lesson(missed, missed.result)
        assert "the median over 5 runs was 2, the goal was at most 1" in said


def test_never_more_than_two_goals_are_open(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    proposals = [
        proposal("p", state="merged", at=1),
        *_unwanted_twice()[1:],
        proposal("i1", source="idea", state="discarded", at=40),
        proposal("i2", source="idea", state="declined", at=50),
    ]
    pushed = [ended(f"h{n}", "p", "failed", 60 + n, nudges=5) for n in range(5)]
    keep(store, pushed, proposals)
    levels = capability.last_runs(store, "k")
    assert len(goals._wanted(store, "k", levels, 100)) == 4
    reviewed(store, pushed, proposals, 100)
    reviewed(store, pushed, proposals, 200)
    opened = sorted((g.kind, g.subject) for g in _open(store))
    assert opened == [("level", "1"), ("source", "scout")]


def test_a_goal_keeps_what_it_asked_for(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "f.db")
    reviewed(store, [], [proposal("p")], 1_000)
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


def _candidate(
    ident: str,
    states: str | None,
    *,
    source: str = "scout",
    at: int = 0,
    since: int = 1,
    level: int = 1,
    project: str = "k",
    place: int = 0,
    kind: str = "",
) -> Any:
    """A proposal Folio may start; ``states`` is how the runs of its kind of work ended, the
    oldest first, the first of them at ``since``. ``place``: its project's in the old order;
    ``kind``: its kind of work, else ``ident``."""
    kind = kind or ident
    offered = proposal(ident, source=source, kind=kind, at=at, level=level, project=project)
    done = proposal(f"{ident}-done", source=source, kind=kind, level=level, project=project)
    runs = history(done.id, states or "", start=since)
    return choice.Candidate(offered, SimpleNamespace(key=project), _cell(runs, done), place)


def _cell(runs: list[Run], done: Proposal) -> record.Cell | None:
    """The kind of work of ``done`` as ``record.cells`` reads it from ``folio.db`` once it holds
    ``runs`` (its newest ``record.NEWEST`` settled runs one by one, the rest counted), built
    without a file: the choice's tests draw thousands of them
    (:func:`test_a_cell_is_read_from_folio_db_as_the_choice_tests_build_it`)."""
    ended = sorted(
        (r for r in runs if r.state in record.SETTLED), key=store_mod.end_key, reverse=True
    )
    if not ended:
        return None
    newest, every = ended[: record.NEWEST], [record.outcome(run) for run in ended]
    shown = tuple(record.outcome(run) for run in newest)
    return record.Cell(
        *record.cell_of(done),
        outcomes=shown,
        runs=tuple(run.id for run in newest),
        ended_ms=tuple(run.updated_ms for run in newest),
        older=tuple(every.count(name) - shown.count(name) for name in record.OUTCOMES),
    )


def _pick(candidates: list[Any], **how: Any) -> choice.Choice:
    picked = choice.choose(candidates, **{"now": 10, **how})
    assert picked is not None
    return picked


def test_every_kind_of_work_is_tried_twice_before_any_is_preferred() -> None:
    known, thin, fresh = _candidate("a", "ccf"), _candidate("b", "c"), _candidate("c", None)
    picked = _pick([known, thin, fresh])
    assert picked.proposal.id == "c" and picked.reason == "new"
    picked = _pick([known, thin])
    assert picked.proposal.id == "b"
    assert (picked.reason, picked.fields) == ("fewest", {"n": 1})
    assert _pick([known]).reason == "only"
    assert choice.choose([]) is None


def test_the_kind_of_work_whose_record_moves_the_most_comes_first() -> None:
    # Oldest first: the newest two merged as built, none of the two before.
    rising, still = _candidate("a", "ffcc"), _candidate("b", "cfcf", at=-1)
    picked = _pick([still, rising])
    assert picked.proposal.id == "a", "although the other is older"
    assert (picked.reason, picked.fields) == ("learning", {"recent": 2, "before": 0, "n": 2})
    # A fall counts like a rise: a skill being lost is progress to learn from too.
    picked = _pick([still, _candidate("c", "ccff")])
    assert picked.proposal.id == "c"
    assert (picked.reason, picked.fields) == ("learning", {"recent": 0, "before": 2, "n": 2})
    # The same progress, ended at the same time: the kind with fewer runs is less certain,
    # and the journal says so instead of naming a progress it does not have (#2346).
    fewer, more = _candidate("d", "fcfc", since=5), _candidate("e", "fcfcfcfc", at=-1)
    picked = _pick([more, fewer])
    assert picked.proposal.id == "d"
    assert (picked.reason, picked.fields) == (
        "learning_fewest",
        {"recent": 1, "before": 1, "n": 2, "runs": 4},
    )


def test_work_still_being_learned_gains_weight_while_it_waits() -> None:
    again = choice.LOOK_AGAIN_MS
    lately = _candidate("a", "cfcf", since=again)
    long_ago = _candidate("b", "cfcf", at=5)
    picked = _pick([lately, long_ago], now=2 * again)
    assert picked.proposal.id == "b" and picked.reason == "learning_waited"


def test_mastered_work_that_slips_comes_before_work_still_being_learned() -> None:
    slipping, rising = _candidate("a", "cccccff", at=5), _candidate("b", "ffcc")
    picked = _pick([rising, slipping])
    assert picked.proposal.id == "a"
    assert (picked.reason, picked.fields) == ("losing", {"clean": 3, "n": 5})
    assert _pick([slipping, _candidate("c", "c", at=9)]).proposal.id == "c", (
        "only a kind of work tried less than twice goes before it"
    )
    # However long its record: one failed run after nine clean ones is losing ground, also
    # where its newest runs against the ones before would read flat (3 of 4 against 4).
    long = _candidate("d", "cccccccccf", at=5)
    assert (long.cell.settled, long.cell.change()) == (10, (-1, 4))
    picked = _pick([rising, long])
    assert (picked.proposal.id, picked.reason) == ("d", "losing")


def test_mastered_work_is_looked_at_again_after_twelve_days() -> None:
    mastered, learning = _candidate("a", "fcccc"), _candidate("b", "cfcf")
    soon = _pick([learning, mastered])
    assert soon.proposal.id == "b", "a mastered kind waits while another is being learned"
    later = _pick([learning, mastered], now=choice.LOOK_AGAIN_MS + 5)
    assert later.proposal.id == "a"
    assert (later.reason, later.fields) == ("due", {"clean": 4, "n": 5, "days": 12})
    # Two that are due: the one left alone the longest, although the other is older.
    sooner = _candidate("d", "fcccc", at=-1, since=3 * DAY)
    picked = _pick([sooner, mastered], now=choice.LOOK_AGAIN_MS + 5 * DAY)
    assert picked.proposal.id == "a"
    assert (picked.reason, picked.fields["days"]) == ("due", 16)
    # Nothing but mastered kinds: the one left alone the longest.
    both = _pick([_candidate("c", "ccccc", since=100), mastered], now=1_000)
    assert both.proposal.id == "a"
    assert (both.reason, both.fields) == ("mastered", {"clean": 4, "n": 5, "days": 0})


def test_work_that_shows_no_learning_progress_comes_last() -> None:
    noise = _candidate("a", "cfcfcfcfcf")  # ten runs, two of the newest four, two before
    declined = _candidate("b", "dd")  # the coding agent declined every one
    mastered = _candidate("c", "fcccc", at=5)
    assert _pick([noise, declined, mastered]).proposal.id == "c"
    picked = _pick([declined, noise])
    assert picked.proposal.id == "a"
    assert (picked.reason, picked.fields) == ("flat", {"clean": 5, "n": 10})
    gaining = _candidate("d", "fcfcffcccf", at=5)  # three of the newest four, one before
    picked = _pick([noise, gaining])
    assert picked.proposal.id == "d"
    assert (picked.reason, picked.fields) == ("learning_only", {"recent": 3, "before": 1, "n": 4})


def test_from_ten_runs_a_change_of_two_clean_merges_either_way_keeps_work_learning() -> None:
    """#2346: learning progress counts in either direction, so a kind of work whose clean
    merges fell is preferred again; ten runs on, a change of one either way is flat."""
    # Oldest first; the clean merges among the newest 4 runs minus those among the 4 before.
    changes = {
        "fcfcffcccf": (2, "learning"),
        "fcfcfffccf": (1, "flat"),  # one more: what a coin flip shows a third of the time
        "cfcfcfcfcf": (0, "flat"),
        "fcffccffcf": (-1, "flat"),
        "cfccfcffcf": (-2, "learning"),  # a fall counts like a rise
        "ffccfcffff": (-3, "learning"),
    }
    for states, (gained, kind) in changes.items():
        cell = _candidate("a", states)
        assert cell.cell.settled == choice.FLAT_AFTER and not cell.mastered
        assert (cell.cell.change()[0], choice.standing(cell, 10)) == (gained, kind), states

    # The one that fell comes before mastered work and before work with fewer runs that
    # shows no change, and the journal says how it fell.
    falling = _candidate("b", "ffccfcffff")
    mastered = _candidate("c", "fcccc", at=-1)
    slow = _candidate("d", "cff", at=-2)
    picked = _pick([mastered, slow, falling])
    assert picked.proposal.id == "b"
    assert (picked.reason, picked.fields) == ("learning", {"recent": 0, "before": 3, "n": 4})


def test_when_nothing_tells_them_apart_the_old_order_decides() -> None:
    """docs/folio.md, step 4: the project, the source, the oldest first."""
    older = _candidate("c", "cf", source="idea", at=1)
    newer = _candidate("d", "fc", source="idea", at=2)
    issue = _candidate("e", "cf", source="issue", at=3)
    picked = _pick([newer, older])
    assert picked.proposal.id == "c" and (picked.reason, picked.fields) == ("order", {"n": 2})
    assert _pick([newer, older, issue]).proposal.id == "e", "an issue before an idea"
    # The project before the source: an idea of the first project goes before an issue of
    # the second, although the issue is older.
    first = _candidate("f", "cf", source="idea", at=5, project="a", place=0)
    second = _candidate("g", "cf", source="issue", at=1, project="b", place=1)
    picked = _pick([second, first])
    assert (picked.proposal.id, picked.reason) == ("f", "order")
    assert _pick([second, first, issue]).proposal.id == "e", "at the same place, the source"


def _ended(ident: str, states: str, *, now: int, ago: int = 0, **how: Any) -> Any:
    """A candidate whose newest run ended ``ago`` before ``now``."""
    return _candidate(ident, states, since=now - ago - len(states) + 1, **how)


def test_the_journal_names_the_old_order_only_when_a_rival_stands_as_high() -> None:
    """#2346: when the record puts another kind of work as high as the winner, the old order
    decided, and the journal says so with the winner's own runs, not a number both share."""
    now = 30 * DAY
    # Both declined every time (flat, no clean merge), with 2 and 3 runs; both mastered and
    # left alone as long, with 5 and 9 runs; both flat at a half, with 10 and 12 runs.
    pairs = (
        (_ended("a", "dd", now=now, at=1), _ended("b", "ddd", now=now, at=2)),
        (_ended("c", "fcccc", now=now, at=1), _ended("d", "ccccfcccc", now=now, at=2)),
        (_ended("e", "cfcfcfcfcf", now=now, at=1), _ended("f", "cfcfcfcfcfcf", now=now, at=2)),
    )
    for older, newer in pairs:
        assert older.settled != newer.settled
        picked = _pick([newer, older], now=now)
        assert picked.proposal is older.proposal, "the old order: the oldest first"
        assert (picked.reason, picked.fields) == ("order", {"n": older.settled})
        said = t("folio.choice.order", "en", **picked.fields)
        assert "another proposal that may start by itself right now stands as high" in said
        assert f"Runs of this kind finished so far: {older.settled}." in said

    # An exact tie of two kinds still being learned: 1 + 0.5 + 0 against 0 + 0.5 + 1. The
    # old order decided, also with a third kind lower than both; no part of the score did.
    rising = _ended("g", "ffcc", now=now, at=2)
    waited = _ended("h", "cfcf", now=now, ago=24 * DAY, at=1)
    calm = _ended("i", "cfcf", now=now, at=0)
    assert sum(choice.terms(rising.cell, now)) == sum(choice.terms(waited.cell, now)) == 1.5
    picked = _pick([calm, rising, waited], now=now)
    assert (picked.proposal.id, picked.reason, picked.fields) == ("h", "order", {"n": 4})
    # One wait of a millisecond more ends the tie: then the wait made the difference.
    longer = _ended("j", "cfcf", now=now, ago=24 * DAY + 1, at=1)
    picked = _pick([calm, rising, longer], now=now)
    assert (picked.proposal.id, picked.reason) == ("j", "learning_waited")

    # Two kinds tried once each, and one tried more: the old order, not "fewer runs".
    once, also_once = _ended("k", "c", now=now, at=1), _ended("l", "f", now=now, at=2)
    picked = _pick([also_once, once, _ended("m", "cfcf", now=now)], now=now)
    assert (picked.proposal.id, picked.reason, picked.fields) == ("k", "order", {"n": 1})


def test_learning_progress_is_the_change_divided_by_the_runs_compared() -> None:
    """docs/folio.md, "Which run starts next": the progress of a kind of work still being
    learned is its change in clean merges divided by the runs compared (4, or half its
    runs), so a change of 2 among 4 runs is 0.5 and the same change among 2 runs is 1."""
    now = 30 * DAY
    # Oldest first. a: ten runs, 3 of the newest 4 merged unchanged against 1 of the 4
    # before, ended just now; b: 4 runs and no change, ended 24 days ago.
    a = _ended("a", "fcfcffcccf", now=now)
    b = _ended("b", "cfcf", now=now, ago=24 * DAY)
    assert choice.terms(a.cell, now) == pytest.approx((2 / 4, 1 / math.sqrt(10), 0.0))
    assert choice.terms(b.cell, now) == pytest.approx((0.0, 1 / math.sqrt(4), 0.5 * 2))
    picked = _pick([a, b], now=now)
    assert picked.proposal.id == "b", "0.82 against 1.5: a change of 2 among 4 runs is 0.5, not 2"
    assert picked.reason == "learning_waited"

    # The same change of 2 among 2 runs is a progress of 1: it beats a change of 3 among 4
    # (0.75), which a change not divided, or divided by 4 every time, would put first.
    two = _ended("c", "ffcc", now=now)
    three = _ended("d", "fffffccc", now=now)
    assert [choice.standing(c, now) for c in (two, three)] == ["learning", "learning"]
    picked = _pick([three, two], now=now)
    assert picked.proposal.id == "c"
    assert (picked.reason, picked.fields) == ("learning", {"recent": 2, "before": 0, "n": 2})


def test_the_doubt_is_one_over_the_square_root_of_the_runs() -> None:
    """A doubt of 1 (``DOUBT``): after 2 runs 0.71, after 8 runs 0.35. It outweighs a
    change of 1 among 4 runs (0.25) but not one of 2 (0.5)."""
    now = 10 * DAY
    few = _ended("a", "cc", now=now)  # no change, 2 runs: 0.71
    plus_two = _ended("b", "cfffcfcc", now=now)  # +2 among 4, 8 runs: 0.5 + 0.35
    plus_one = _ended("c", "cffffcfc", now=now)  # +1 among 4, 8 runs: 0.25 + 0.35
    assert choice.terms(few.cell, now)[1] == pytest.approx(1 / math.sqrt(2))
    assert {choice.standing(c, now) for c in (few, plus_two, plus_one)} == {"learning"}
    picked = _pick([few, plus_two], now=now)
    assert picked.proposal.id == "b", "a doubt of 2 would put the two runs first"
    assert picked.reason == "learning"
    picked = _pick([plus_one, few], now=now)
    assert picked.proposal.id == "a", "a doubt of a half would put the change of 1 first"
    assert (picked.reason, picked.fields["runs"]) == ("learning_fewest", 2)


def test_a_wait_weighs_a_half_for_every_twelve_days() -> None:
    """``WAIT_WEIGHT``: 0.5 for every 12 days since its newest run ended. A change of 1
    among 2 runs (0.5) beats a wait of 6 days (0.25) and loses to one of 18 days (0.75)."""
    now = 40 * DAY
    rising = _ended("a", "fffc", now=now)  # +1 among 2, ended just now
    six = _ended("b", "cfcf", now=now, ago=6 * DAY)  # the same runs, no change
    eighteen = _ended("c", "cfcf", now=now, ago=18 * DAY)
    assert choice.terms(six.cell, now)[2] == pytest.approx(0.25)
    picked = _pick([six, rising], now=now)
    assert picked.proposal.id == "a", "a weight above 1 for 12 days would put the wait first"
    assert picked.reason == "learning"
    picked = _pick([rising, eighteen], now=now)
    assert picked.proposal.id == "c", "a weight below a third would leave it waiting"
    assert (picked.reason, picked.fields) == ("learning_waited", {"recent": 1, "before": 1, "n": 2})


def test_the_journal_names_the_part_of_the_score_that_chose() -> None:
    """#2346: the first journal line says why the run was chosen, so a kind of work still
    being learned names what made the difference, and only what is true of every rival."""
    now = 30 * DAY
    rising = _ended("a", "fffc", now=now)  # +1 among 2, 4 runs, ended just now: 1.0
    waited = _ended("b", "cfcf", now=now, ago=18 * DAY)  # 0.5 + 0.75 = 1.25
    # Waited longer than b, but with 8 runs its doubt is smaller: 0.35 + 0.85 = 1.2.
    longer = _ended("c", "cfcfcfcf", now=now, ago=int(20.4 * DAY))
    picked = _pick([rising, waited], now=now)
    assert (picked.proposal.id, picked.reason) == ("b", "learning_waited")
    # Against c, b wins by its doubt, but it has no fewer runs than a; and c waited longer.
    picked = _pick([rising, waited, longer], now=now)
    assert (picked.proposal.id, picked.reason) == ("b", "learning_weighed")
    assert picked.fields == {"recent": 1, "before": 1, "n": 2}

    # The part named is the one that made the difference against the runner-up, not
    # against the weakest rival. j has both the most progress (1) and the fewest runs (2):
    # against k (+3 among 4, 8 runs: 0.75 + 0.35) its doubt leads more, against l (no
    # change, 3 runs: 0 + 0.58) its progress does. k comes second.
    best = _ended("j", "fc", now=now)
    runner_up, weakest = _ended("k", "fffffccc", now=now), _ended("l", "ccc", now=now)
    for order in ([runner_up, weakest, best], [weakest, best, runner_up]):
        picked = _pick(order, now=now)
        assert picked.proposal.id == "j"
        assert (picked.reason, picked.fields["runs"]) == ("learning_fewest", 2), order

    # Another proposal of the same kind of work is no rival: b is still the only kind
    # being learned when the rest are mastered or flat.
    twin = choice.Candidate(proposal("b2", kind="b", at=1), waited.project, waited.cell)
    mastered = _ended("d", "fcccc", now=now)
    flat = _ended("e", "cfcfcfcfcf", now=now)
    picked = _pick([mastered, twin, flat, waited], now=now)
    assert picked.proposal.id == "b" and picked.reason == "learning_only"
    # The same kind of work in another project is a kind of its own there, and a rival.
    elsewhere = _ended("b3", "fffc", now=now, kind="b", project="o", place=1)
    assert record.cell_of(elsewhere.proposal) == record.cell_of(waited.proposal)
    rival = _pick([mastered, elsewhere, twin, flat, waited], now=now)
    assert (rival.proposal.id, rival.reason) == ("b", "learning_waited")
    # So is the same kind at another level, or from another source, in the same project: a
    # kind of work is the source, the kind and the level of a proposal (docs/folio.md).
    for other in (
        _ended("b4", "fffc", now=now, kind="b", level=2),
        _ended("b5", "fffc", now=now, kind="b", source="idea"),
    ):
        assert other.proposal.kind == waited.proposal.kind
        rival = _pick([mastered, other, twin, flat, waited], now=now)
        assert (rival.proposal.id, rival.reason) == ("b", "learning_waited"), other.proposal

    # Every sentence is true of the choice it names, in every catalog, all fields filled
    # (tests/unit/i18n checks that every catalog has the keys and placeholders of English).
    seen = {
        "learning_waited": _pick([rising, waited], now=now),
        "learning_weighed": _pick([rising, waited, longer], now=now),
        "learning_only": picked,
        "learning_fewest": _pick(
            [_ended("f", "cfcfcfcf", now=now), _ended("g", "cfcf", now=now)], now=now
        ),
        "learning": _pick([_ended("h", "ffcc", now=now), _ended("i", "cfcf", now=now)], now=now),
    }
    assert set(seen) == set(choice.LEARNING_REASONS)
    english = {reason: t(f"folio.choice.{reason}", "en", **c.fields) for reason, c in seen.items()}
    for reason, chosen in seen.items():
        assert chosen.reason == reason
        for lang in SUPPORTED_LOCALES:
            text = t(f"folio.choice.{reason}", lang, **chosen.fields)
            assert "{" not in text and str(chosen.fields["recent"]) in text, (lang, reason)
            assert lang == "en" or text != english[reason], f"{lang} reads English: {reason}"
    assert "waited the longest" in english["learning_waited"]
    assert "the fewest finished runs (4)" in english["learning_fewest"]
    assert "the only kind of work still being learned" in english["learning_only"]
    assert "moves the most" in english["learning"]
    assert not any("moves the most" in english[r] for r in seen if r != "learning")


def _stands(candidate: Any, now: int) -> tuple[str, float]:
    """Where a kind of work stands and what it is worth there, as docs/folio.md says: the
    fewest runs first, the one left alone the longest, the highest score, the largest share
    of clean merges. Losing ground has no order of its own."""
    kind, cell = choice.standing(candidate, now), candidate.cell
    if cell is None or kind == "losing":
        return kind, 0.0
    if kind == "new":
        return kind, -float(cell.settled)
    if kind == "learning":
        return kind, sum(choice.terms(cell, now))
    if kind == "flat":
        return kind, cell.clean / cell.settled
    return kind, float(now - cell.ended_ms[0])  # due or mastered


def _is_true(picked: choice.Choice, pool: list[Any], now: int) -> bool:
    """Is what the journal says of ``picked`` true of the proposals that may start, ``pool``?
    Each claim of the sentence of ``folio.choice.<reason>`` in the English catalog."""
    best = next(c for c in pool if c.proposal is picked.proposal)
    others = [c for c in pool if c is not best]

    def kind_of(c: Any) -> tuple[str, str, str, int]:  # in its project
        return c.project.key, c.proposal.source, c.proposal.kind, c.proposal.level

    rivals = [c for c in others if kind_of(c) != kind_of(best)]
    where = {id(c): choice.standing(c, now) for c in pool}
    mine, cell, fields = where[id(best)], best.cell, picked.fields
    reason = picked.reason
    if reason == "only":
        return not others
    if reason == "new":
        return cell is None
    if reason == "order":  # another proposal stands as high: the old order decided
        return fields == {"n": best.settled} and any(
            _stands(c, now) == _stands(best, now) for c in others
        )
    above = {"new": (), "losing": ("new",), "due": ("new", "losing")}
    above.update(learning=("new", "losing", "due"), mastered=above["due"] + ("learning",))
    if reason == "fewest":  # fewer runs than of any other kind that may start
        return (
            mine == "new"
            and fields == {"n": best.settled}
            and bool(rivals)
            and all(c.settled > best.settled for c in rivals)
        )
    newest = cell.outcomes[:5].count("clean")
    if reason == "losing":
        return (
            mine == "losing"
            and fields == {"clean": newest, "n": 5}
            and not any(where[id(c)] in ("new", "losing") for c in rivals)
        )
    if reason in ("due", "mastered"):  # due: none has finished for {days} days
        days = (now - cell.ended_ms[0]) // DAY
        if mine != reason or fields != {"clean": newest, "n": 5, "days": days}:
            return False
        if reason == "due":
            return days >= 12 and not any(where[id(c)] in above["due"] for c in rivals)
        # every other kind that may start is mastered too, or moves too little
        return bool(rivals) and all(where[id(c)] in ("mastered", "flat") for c in rivals)
    if reason == "flat":  # so does the record of every other kind that may start
        return (
            mine == "flat"
            and fields == {"clean": cell.clean, "n": cell.settled}
            and bool(rivals)
            and all(where[id(c)] == "flat" for c in rivals)
        )
    # Still being learned: among its newest runs, {recent} of {n}, against {before} of {n}.
    span = min(4, cell.settled // 2)
    recent, before = (
        cell.outcomes[:span].count("clean"),
        cell.outcomes[span : 2 * span].count("clean"),
    )
    said = {"recent": recent, "before": before, "n": span}
    if mine != "learning" or any(where[id(c)] in above["learning"] for c in rivals):
        return False
    learning = [c for c in rivals if where[id(c)] == "learning"]
    if reason == "learning_only":  # every other kind that may is mastered, or moves too little
        return fields == said and not learning
    if not learning:
        return False
    ours, theirs = choice.terms(cell, now), [choice.terms(c.cell, now) for c in learning]
    if reason == "learning":  # the record of this one moves the most
        return fields == said and all(ours[0] > other[0] for other in theirs)
    if reason == "learning_fewest":  # the fewest finished runs ({runs})
        return fields == {**said, "runs": cell.settled} and all(
            cell.settled < c.settled for c in learning
        )
    if reason == "learning_waited":  # waited the longest since a run of it finished
        return fields == said and all(ours[2] > other[2] for other in theirs)
    # learning_weighed: comes first once the parts are weighed together
    return fields == said and all(sum(ours) > sum(other) for other in theirs)


def _random_pool(luck: random.Random, now: int) -> list[Any]:
    """One to five proposals that may start, of kinds with any record, in two projects:
    sometimes another proposal of a kind already in the pool (the same record), sometimes
    the same kind of work in the other project, or the same kind name in the same project
    at another level or from another source (each a kind of its own, with its own record)."""
    pool: list[Any] = []
    for n in range(luck.randint(1, 5)):
        if pool and luck.random() < 0.15:
            twin = luck.choice(pool)
            offered = proposal(
                f"t{n}",
                kind=twin.proposal.kind,
                source=twin.proposal.source,
                level=twin.proposal.level,
                at=luck.randint(0, 9),
                project=twin.proposal.project,
            )
            pool.append(choice.Candidate(offered, twin.project, twin.cell, twin.place))
            continue
        project, source, kind, level = (
            luck.choice(["k", "k", "k", "o"]),
            luck.choice(["scout", "idea"]),
            "",
            luck.choice([1, 1, 2]),
        )
        if pool and luck.random() < 0.3:
            near = luck.choice(pool).proposal
            project, source, kind, level = near.project, near.source, near.kind, near.level
            parts = (luck.random() < 0.5, luck.random() < 0.5, luck.random() < 0.5)
            if not any(parts):  # always a kind of its own: change one part at least
                parts = (True, False, False)
            if parts[0]:
                project = "o" if project == "k" else "k"
            if parts[1]:
                source = "idea" if source == "scout" else "scout"
            if parts[2]:
                level = 3 - level
            taken = {
                (c.proposal.project, c.proposal.source, c.proposal.kind, c.proposal.level)
                for c in pool
            }
            if (project, source, kind, level) in taken:  # a kind in the pool has one record
                project, source, kind, level = near.project, near.source, "", near.level
        runs = luck.choice([0, 1, 1, 2, 3, 4, 5, 6, 8, 9, 10, 12])
        marks = luck.choice(["cf", "ccccf", "ccccccf", "d", "cd", "cfxd", "ff"])
        states = "".join(luck.choice(marks) for _ in range(runs))
        ago = luck.choice([0, 0, 13 * DAY, 24 * DAY, luck.randint(0, 40 * DAY)])
        how = {"at": luck.randint(0, 9), "source": source, "project": project, "kind": kind}
        how.update(level=level, place=0 if project == "k" else 1)
        pool.append(
            _ended(f"c{n}", states, now=now, ago=ago, **how)
            if states
            else _candidate(f"c{n}", None, **how)
        )
    return pool


#: The plural a count of one would get in the learning lines' old wording, per locale ("its
#: last 1 runs"): the lines name the runs first and give the count as "x of n".
_ONE_RUNS = {
    "en": " 1 runs",
    "de": " 1 Läufe",  # i18n-allow: the German catalog's old wording under test
    "es": " 1 ejecuciones",
    "pt": " 1 execuções",
}


def test_every_reason_the_journal_gives_is_true_of_the_proposals_that_may_start() -> None:
    """#2346: "the first journal line of a run still says why it was chosen", and every
    sentence must be true of the proposals it compares with, whatever the record holds:
    thousands of seeded pools (:func:`_random_pool`)."""
    luck = random.Random(2346)  # noqa: S311 - seeded pools for a test, not a secret
    now = 60 * DAY
    seen: Counter[str] = Counter()
    for trial in range(4_000):
        pool = _random_pool(luck, now)
        picked = _pick(pool, now=now)
        seen[picked.reason] += 1
        assert _is_true(picked, pool, now), (
            trial,
            picked.reason,
            picked.fields,
            [
                (
                    c.proposal.id,
                    c.project.key,
                    "".join(o[0] for o in c.cell.outcomes) if c.cell else None,
                    choice.standing(c, now),
                )
                for c in pool
            ],
        )
    standings = {r for r in choice.STANDINGS if r != "learning"} - {"new"}
    assert set(seen) >= {"only", "new", "fewest", "order", *standings, *choice.LEARNING_REASONS}
    # Each sentence, in every catalog, with all its fields filled; the ones that compare say
    # with what: what may start by itself right now.
    for reason in seen:
        english = t(
            f"folio.choice.{reason}", "en", n=1, clean=1, days=12, recent=1, before=0, runs=2
        )
        if reason not in ("only", "new", "losing", "due"):
            assert "right now" in english, reason
        for lang in SUPPORTED_LOCALES:
            text = t(
                f"folio.choice.{reason}", lang, n=1, clean=1, days=12, recent=1, before=0, runs=2
            )
            assert "{" not in text and (lang == "en" or text != english), (lang, reason)
            if reason in choice.LEARNING_REASONS:  # 2 or 3 runs compare 1 run with 1
                assert _ONE_RUNS[lang] not in text, (lang, reason)
        if reason == "due":  # none finished for 12 days, not 12 days ago
            assert "terminou há" not in t("folio.choice.due", "pt", n=5, clean=4, days=12)


def test_one_declined_run_among_merges_leaves_a_kind_of_work_learning() -> None:
    """Only a kind of work the coding agent declined every time is flat for that reason."""
    now = 10 * DAY
    for states in ("cdcf", "dcfc", "fcfcffcccd"):
        candidate = _ended("a", states, now=now)
        assert choice.standing(candidate, now) == "learning", states
    picked = _pick([_ended("b", "cfcfcfcfcf", now=now), _ended("c", "cdcf", now=now)], now=now)
    assert picked.proposal.id == "c" and picked.reason == "learning_only"
    assert choice.standing(_ended("d", "ddd", now=now), now) == "flat"


def test_the_standings_go_in_the_order_the_doc_gives() -> None:
    """docs/folio.md: new, losing ground, due, learning, mastered, flat; losing ground
    before due."""
    now = choice.LOOK_AGAIN_MS + 100
    pool = {
        "new": _ended("a", "c", now=now),
        "losing": _ended("b", "cccccff", now=now),
        "due": _candidate("c", "fcccc"),  # ended at 5: more than twelve days ago
        "learning": _ended("d", "cfcf", now=now),
        "mastered": _ended("e", "fcccc", now=now),
        "flat": _ended("f", "cfcfcfcfcf", now=now),
    }
    assert {kind: choice.standing(c, now) for kind, c in pool.items()} == {k: k for k in pool}
    left, order = list(pool.items()), []
    while left:
        picked = _pick([c for _kind, c in reversed(left)], now=now)
        order.append(next(kind for kind, c in left if c.proposal is picked.proposal))
        left = [(kind, c) for kind, c in left if c.proposal is not picked.proposal]
    assert order == ["new", "losing", "due", "learning", "mastered", "flat"]
    assert _pick([pool["due"], pool["losing"]], now=now).reason == "losing"


def _goal(kind: str, subject: str, *, project: str = "k", state: str = "open") -> Goal:
    return Goal(
        id=f"g-{kind}",
        project=project,
        kind=kind,
        subject=subject,
        metric="clean_runs",
        target=3,
        span=5,
        unit="runs",
        state=state,
    )


def test_a_proposal_that_counts_toward_an_open_goal_goes_first() -> None:
    fresh = _candidate("a", None)  # never tried: it would come first
    idea = _candidate("b", "cfcfcfcfcf", source="idea")  # flat: it would come last
    picked = _pick([fresh, idea], goals=[_goal("source", "idea")])
    assert picked.proposal.id == "b"
    assert (picked.reason, picked.fields) == ("goal_source", {"source": "idea"})

    big = _candidate("c", "cfcfcfcfcf", level=2)
    picked = _pick([fresh, big], goals=[_goal("level", "2")])
    assert picked.proposal.id == "c"
    assert (picked.reason, picked.fields) == ("goal_level", {"level": 3})

    rising = _candidate("d", "ffcc", source="idea", at=5)
    picked = _pick([fresh, idea, rising], goals=[_goal("source", "idea")])
    assert picked.proposal.id == "d", "among those that count, where Folio learns the most"
    # Flat work that counts toward an open goal goes first too, while new work and work
    # still being learned may start: the lot is not the only way to it (docs/folio.md).
    falling = _candidate("g", "ccff", source="issue")
    assert [choice.standing(c, 10) for c in (idea, falling, fresh)] == ["flat", "learning", "new"]
    picked = _pick([fresh, falling, idea], goals=[_goal("source", "idea")])
    assert (picked.proposal.id, picked.reason) == ("b", "goal_source")
    assert _pick([fresh, falling, idea]).proposal.id == "a"
    # With two open goals, counting toward one of them is enough.
    picked = _pick([fresh, idea], goals=[_goal("level", "2"), _goal("source", "idea")])
    assert (picked.proposal.id, picked.reason) == ("b", "goal_source")

    # A goal every proposal counts toward tells none apart: the standing decides and says so.
    picked = _pick([fresh, idea], goals=[_goal("nudges", "")])
    assert picked.proposal.id == "a" and picked.reason == "new"
    # A goal for fewer follow-up orders counts every run of its own project, and only those:
    # the flat work of the second project goes before the new work of the first.
    here = _candidate("e", None, project="a", place=0)
    there = _candidate("f", "cfcfcfcfcf", project="b", place=1)
    picked = _pick([here, there], goals=[_goal("nudges", "", project="b")])
    assert picked.proposal.id == "f"
    assert (picked.reason, picked.fields) == ("goal_nudges", {})
    said = t("folio.choice.goal_nudges", "en")
    assert said == "Chosen because it counts toward the open goal to need fewer follow-up orders."
    assert _pick([here, there], goals=[_goal("nudges", "", project="c")]).proposal.id == "e"
    # Another project's goal and a settled goal count for nothing here.
    for goal in (_goal("source", "idea", project="other"), _goal("source", "idea", state="met")):
        assert _pick([fresh, idea], goals=[goal]).proposal.id == "a"


def test_one_start_in_five_is_drawn_by_lot_among_all_and_marked() -> None:
    pool = [_candidate("a", "ccccc"), _candidate("b", None), _candidate("c", "cfcfcfcfcf")]
    picks = [_pick(pool, seed=seed) for seed in range(5_000)]
    drawn = [picked for picked in picks if picked.explored]
    # One in five, as #2346 says: not one in four (0.25) nor one in six (0.17).
    assert abs(len(drawn) / len(picks) - 1 / 5) < 0.02
    assert all((picked.reason, picked.fields) == ("lot", {"n": 3}) for picked in drawn)
    assert all(picked.reason != "lot" for picked in picks if not picked.explored)
    each = Counter(picked.proposal.id for picked in drawn)
    assert set(each) == {"a", "b", "c"}
    assert min(each.values()) > len(drawn) / 4, "each about a third: the flat one too"
    assert _pick(pool, seed=0) == _pick(pool, seed=0), "the same seed draws the same"
    assert not _pick(pool).explored, "no seed, no lot"
    assert not any(_pick(pool[:1], seed=seed).explored for seed in range(50)), (
        "a single proposal is no lot"
    )

    # An open goal does not narrow the lot: it still draws among all that may start, also
    # those that count toward no goal.
    with_idea = [*pool, _candidate("d", "cf", source="idea")]
    goal = [_goal("source", "idea")]
    picks = [_pick(with_idea, goals=goal, seed=seed) for seed in range(2_000)]
    drawn = [picked for picked in picks if picked.explored]
    assert {picked.proposal.id for picked in drawn} == {"a", "b", "c", "d"}
    assert all(picked.fields == {"n": 4} for picked in drawn)
    assert all(picked.proposal.id == "d" for picked in picks if not picked.explored), (
        "what is not drawn goes to the goal"
    )


def _declines(thread: FakeThread, sid: str, turn: str) -> None:
    thread.say(sid, turn, "The project does this already. Nothing was changed.")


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

    world.thread.script = [_declines]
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
    world.thread.script = [_declines]
    await world.folio.tick()
    await world.finish_runs()
    sealed = world.store.proposal(first.id)
    assert sealed is not None and sealed.run
    line = world.store.journal(sealed.run)[0]
    assert (line["kind"], line["text"]) == ("choice", "Started because you approved it.")
    assert world.store.proposal(other.id).state == "proposed", "the free one waits its turn"


async def test_a_run_drawn_by_lot_is_marked_explored_and_says_so(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = await ready(world, tmp_path, mode=2)
    _add(world, key, "Tidy the imports")
    monkeypatch.setattr(choice, "LOT_ONE_IN", 1)  # every start by lot
    world.thread.script = [_declines]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.data.get("explored") is True, "the run says it was drawn by lot"
    line = world.store.journal(run.id)[0]
    assert line["kind"] == "choice"
    assert line["text"].startswith("Drawn by lot among the 2 proposals that may start")


async def test_a_kind_of_work_that_never_merges_rests_until_the_person_seals_it(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = await ready(world, tmp_path, mode=2)
    monkeypatch.setattr(loop, "MAX_AUTO_RUNS_PER_DAY", 99)
    store = world.store
    tidy = _add(world, key, "Tidy the imports")
    for _ in range(record.CELL_REST_AFTER):
        store.save_run(store.open_run(tidy, 2), state="failed")
    again = _add(world, key, "Tidy the tests")  # the same kind of work: a scout's chore
    mul = next(p for p in store.proposals(project=key) if p.title == "Add a mul function")
    store.update_proposal(mul.id, state="discarded")
    assert world.folio._next() is None, "neither chore starts by itself"

    page = await world.folio.overview()
    waiting = {p["id"]: p["needs_seal"] for p in page["proposals"] if p["state"] == "proposed"}
    assert waiting == {tidy.id: True, again.id: True}, "the person can seal them"
    chore = next(
        cell
        for known in page["record"]
        if known["project"] == key
        for cell in known["cells"]
        if cell["kind"] == "chore"
    )
    assert (chore["failed"], chore["standing"]) == (record.CELL_REST_AFTER, "resting")

    await world.folio.seal(again.id)
    sealed = world.folio._next()
    assert sealed is not None and sealed.proposal.id == again.id and sealed.reason == "sealed"
    store.update_proposal(again.id, state="proposed", sealed=False)

    # Fourteen days after its newest run the kind of work may start by itself again.
    later = loop.now_ms() + record.REST_MS + 1000
    monkeypatch.setattr(loop, "now_ms", lambda: later)
    back = world.folio._next()
    assert back is not None and back.proposal.id in {tidy.id, again.id}
    # And the page, read at that moment, no longer shows it resting.
    page = await world.folio.overview()
    chore = next(
        cell
        for known in page["record"]
        if known["project"] == key
        for cell in known["cells"]
        if cell["kind"] == "chore"
    )
    assert chore["standing"] == "", "the rest is over"


async def test_folio_starts_what_an_open_goal_of_the_project_needs(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The goals the choice reads are the project's open goals in the store."""
    key = await ready(world, tmp_path, mode=2)
    monkeypatch.setattr(choice, "LOT_ONE_IN", 10**9)  # the lot is looked at elsewhere
    idea = _add(world, key, "An idea", source="idea", kind="fix")
    chosen = world.folio._next()
    assert chosen is not None and chosen.proposal.id != idea.id, "a scout's before an idea"

    world.store.open_goal(
        Goal(
            id="",
            project=key,
            kind="source",
            subject="idea",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
        )
    )
    chosen = world.folio._next()
    assert chosen is not None and chosen.proposal.id == idea.id
    assert (chosen.reason, chosen.fields) == ("goal_source", {"source": "idea"})


async def test_folio_reads_the_open_goals_of_every_project_that_may_start(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An open goal of the project that comes second in the old order counts there as one
    of the first does: the choice reads the goals of every project with work that may
    start."""
    key = await ready(world, tmp_path, mode=2)
    monkeypatch.setattr(choice, "LOT_ONE_IN", 10**9)  # the lot is looked at elsewhere
    other = world.add(sandbox(tmp_path, name="other"), threads=3)
    await world.folio.sync()
    await world.folio.set_project(other, mode=2)
    for project in world.store.projects():
        world.store.set_project(project.key, scouted_ms=10**15)
    ideas = {k: _add(world, k, f"An idea in {k}", source="idea", kind="fix") for k in (key, other)}
    chosen = world.folio._next()
    assert chosen is not None
    second = other if chosen.project.key == key else key
    idea = ideas[second]

    world.store.open_goal(
        Goal(
            id="",
            project=second,
            kind="source",
            subject="idea",
            metric="clean_runs",
            target=3,
            span=5,
            unit="runs",
        )
    )
    chosen = world.folio._next()
    assert chosen is not None and chosen.proposal.id == idea.id
    assert (chosen.reason, chosen.fields) == ("goal_source", {"source": "idea"})


async def test_folio_looks_at_mastered_work_again_by_the_clock_of_the_choice(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The choice reads how long each kind of work has waited at the moment it is made."""
    key = await ready(world, tmp_path, mode=2)
    monkeypatch.setattr(loop, "MAX_AUTO_RUNS_PER_DAY", 99)
    monkeypatch.setattr(choice, "LOT_ONE_IN", 10**9)  # the lot is looked at elsewhere
    store = world.store
    mul = next(p for p in store.proposals(project=key) if p.title == "Add a mul function")
    done = _add(world, key, "Done", kind="feature")  # a scout's feature, as mul is
    for _ in range(record.MASTERED_SPAN):
        store.save_run(store.open_run(done, 2), state="merged", stage="done")
    store.update_proposal(done.id, state="merged")
    tried = _add(world, key, "Tried", source="idea", kind="test")
    for _ in range(choice.TRY_FIRST):
        store.save_run(store.open_run(tried, 2), state="failed")
    store.update_proposal(tried.id, state="failed")
    learning = _add(world, key, "Another test", source="idea", kind="test")

    soon = world.folio._next()
    assert soon is not None and soon.proposal.id == learning.id, "mastered work waits"
    assert soon.reason == "learning_only", "the only kind of work still being learned"

    later = loop.now_ms() + choice.LOOK_AGAIN_MS + 1000
    monkeypatch.setattr(loop, "now_ms", lambda: later)
    due = world.folio._next()
    assert due is not None and due.proposal.id == mul.id, "twelve days on it is looked at"
    assert (due.reason, due.fields["days"]) == ("due", 12)
