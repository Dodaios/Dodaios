"""The capability map: evidence that must exist, the person's edits, staleness, nearest.

The project is a small Go service on purpose: nothing in the map may need Python.
A scripted answer stands in for the model; no model is asked.
"""

from __future__ import annotations

import json
import math
import re
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from dodaios.core.trigger_context import CapacityDeferred
from dodaios.folio import capabilities, loop, reachable
from dodaios.folio.capabilities import CapabilityMap, Refused
from dodaios.folio.capacity import ForegroundActive
from dodaios.folio.reachable import Tree
from dodaios.folio.store import FolioStore, Project
from dodaios.self_build.code import gitcmd
from tests.unit.self_build.code_sandbox import git

from .test_reachable import commit
from .world import make_world

GO_SERVICE = {
    "README.md": "# Boards\n\n## Share a board\n\n```sh\nboards serve --port 8080\n```\n",
    "cmd/server/main.go": (
        "package main\n\nfunc main() {\n"
        '\tmux.HandleFunc("GET /boards", listBoards)\n'
        '\tmux.HandleFunc("POST /boards/{id}/share", shareBoard)\n'
        "}\n"
    ),
    "cmd/server/export.go": (
        'package main\n\nfunc init() { mux.HandleFunc("GET /export", export) }\n'
    ),
    "config.yaml": "retention_days: 30\n",
}


class Model:
    """Answers a grouping round from a script and remembers what it was shown."""

    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []
        self.script: list[Any] = []

    async def __call__(self, instruction: str, data: Any) -> dict[str, Any]:
        assert instruction == capabilities.GROUP
        self.asked.append(data)
        answer = self.script.pop(0) if self.script else {"jobs": []}
        return answer(data) if callable(answer) else answer


def numbers(data: dict[str, Any], *needles: str) -> list[int]:
    """The numbers of the surfaces whose text or path holds one of ``needles``."""
    return [
        s["n"] for s in data["surfaces"] if any(x in s["text"] or x in s["path"] for x in needles)
    ]


def by_jobs(*jobs: tuple[str, str, tuple[str, ...]]) -> Any:
    def answer(data: dict[str, Any]) -> dict[str, Any]:
        return {
            "jobs": [
                {"job": job, "area": area, "surfaces": numbers(data, *needles)}
                for job, area, needles in jobs
            ]
        }

    return answer


@pytest.fixture
def store(tmp_path: Path) -> Iterator[FolioStore]:
    opened = FolioStore(tmp_path / "data" / "folio.db")
    yield opened
    opened.close()


@pytest.fixture
def project(tmp_path: Path) -> Project:
    commit(tmp_path / "repo", GO_SERVICE)
    return Project(key="boards", folder=str(tmp_path / "repo"), name="boards")


def head(project: Project) -> Tree:
    return Tree(project.folder, git(Path(project.folder), "rev-parse", "HEAD"))


async def build(cmap: CapabilityMap, project: Project, model: Model) -> None:
    """Run passes until the map has nothing left to ask (every other pass is research's)."""
    for _ in range(12):
        await cmap.step(project, model)


async def built(store: FolioStore, project: Project) -> tuple[CapabilityMap, Model]:
    cmap, model = CapabilityMap(store), Model()
    model.script = [
        by_jobs(
            ("see every board of the team", "boards", ("GET /boards",)),
            ("share a board with someone", "sharing", ("share", "Share")),
            ("export all boards to a file", "export", ("/export",)),
            ("choose how long boards are kept", "settings", ("retention_days",)),
        )
    ]
    await build(cmap, project, model)
    return cmap, model


def jobs(cmap: CapabilityMap, *, states: tuple[str, ...] = capabilities.LISTED) -> dict[str, str]:
    return {entry.job: entry.state for entry in cmap.entries("boards", states=states)}


def true_to_the_tree(cmap: CapabilityMap, project: Project) -> None:
    """Every listed entry is current exactly while some of its evidence is there, keeps
    what is gone only within the limit, and what it calls there exists at its revision:
    the file, and what the file declares."""
    for entry in cmap.entries(project.key):
        live = [item for item in entry.evidence if not item.get("gone")]
        assert entry.state == ("current" if live else "stale"), entry
        assert len(live) == len(entry.evidence) or len(entry.evidence) <= (
            capabilities.EVIDENCE_LIMIT
        ), entry
        if entry.state == "stale":
            continue
        tree = Tree(project.folder, entry.revision)
        declared = reachable.declared_in(tree, {item["path"] for item in live})
        for item in live:
            assert tree.has(item["path"]), (entry.job, item)
            if item["kind"] != "file" and item["text"]:
                assert f"{item['kind']}|{item['path']}|{item['text']}" in declared, item


# ------------------------------------------------------------ evidence must exist


def test_an_entry_with_a_missing_evidence_path_is_refused(
    store: FolioStore, project: Project
) -> None:
    cmap, tree = CapabilityMap(store), head(project)
    with pytest.raises(Refused, match="no such file at revision .*: cmd/server/import.go"):
        cmap.add("boards", "import boards from a file", "import", ["cmd/server/import.go"], tree)
    with pytest.raises(Refused, match="no such file"):
        cmap.add("boards", "x", "", ["README.md", "../outside.md"], tree)
    with pytest.raises(Refused, match="needs evidence"):
        cmap.add("boards", "import boards from a file", "import", [], tree)
    with pytest.raises(Refused, match="needs a job"):
        cmap.add("boards", "  ", "import", ["README.md"], tree)
    assert cmap.entries("boards") == []

    kept = cmap.add("boards", "share a board with someone", "sharing", ["README.md"], tree)
    assert kept.revision == tree.rev and kept.edited
    assert kept.to_json()["evidence"] == [
        {"kind": "file", "path": "README.md", "text": "", "gone": False}
    ]


async def test_a_job_the_model_cannot_back_with_a_given_surface_is_not_stored(
    store: FolioStore, project: Project
) -> None:
    cmap, model = CapabilityMap(store), Model()
    model.script = [
        {
            "jobs": [
                {"job": "translate a board", "area": "language", "surfaces": [999, "1", True]},
                {"job": "print a board", "area": "print"},
                {"job": "see every board of the team", "area": "boards", "surfaces": [1, 1]},
                "not a job",
            ]
        }
    ]
    await build(cmap, project, model)
    assert list(jobs(cmap)) == ["see every board of the team"]
    assert len(cmap.entries("boards")[0].evidence) == 1


# ------------------------------------------------------------ building


async def test_a_map_is_built_for_a_repository_that_is_not_python(
    store: FolioStore, project: Project
) -> None:
    cmap, model = await built(store, project)
    assert len(model.asked) == 1  # seven surfaces fit one round; nothing is asked twice
    shown = model.asked[0]
    assert shown["limit"] == capabilities.ROUND_JOBS and shown["known"] == []
    assert {s["kind"] for s in shown["surfaces"]} == {"command", "route", "setting", "doc"}
    assert jobs(cmap) == {
        "see every board of the team": "current",
        "share a board with someone": "current",
        "export all boards to a file": "current",
        "choose how long boards are kept": "current",
    }
    share = next(e for e in cmap.entries("boards") if e.area == "sharing")
    assert {(i["kind"], i["path"], i["text"]) for i in share.evidence} == {
        ("doc", "README.md", "Share a board"),
        ("route", "cmd/server/main.go", "POST /boards/{id}/share"),
    }
    assert share.revision == head(project).rev and not share.edited
    page = cmap.page("boards")
    assert page["complete"] and page["surfaces"] == {"sorted": 7, "of": 7}
    assert page["stale"] == {"count": 0, "of": 4} and len(page["entries"]) == 4


async def test_a_round_is_bounded_and_every_other_pass_is_left_to_research(
    store: FolioStore, tmp_path: Path
) -> None:
    routes = "".join(f'mux.HandleFunc("GET /r{n}", h)\n' for n in range(100))
    commit(tmp_path / "big", {"main.go": routes})
    project = Project(key="big", folder=str(tmp_path / "big"), name="big")
    cmap, model = CapabilityMap(store), Model()
    model.script = [
        lambda data: {
            "jobs": [
                {"job": f"do thing number {n}", "area": "things", "surfaces": [n]}
                for n in range(1, 31)
            ]
        }
    ]
    assert await cmap.step(project, model) is True
    assert len(model.asked[0]["surfaces"]) == capabilities.ROUND_SURFACES
    assert len(cmap.entries("big")) == capabilities.ROUND_JOBS
    page = cmap.page("big")
    assert not page["complete"]
    assert page["surfaces"] == {"sorted": capabilities.ROUND_SURFACES, "of": 100}
    assert await cmap.step(project, model) is False and len(model.asked) == 1
    assert await cmap.step(project, model) is True and len(model.asked) == 2
    assert not {s["text"] for s in model.asked[1]["surfaces"]} & {
        s["text"] for s in model.asked[0]["surfaces"]
    }
    assert len(model.asked[1]["known"]) == capabilities.ROUND_JOBS


async def test_an_unreadable_answer_is_asked_again_and_then_left_out(
    store: FolioStore, project: Project
) -> None:
    cmap, model = CapabilityMap(store), Model()
    model.script = [{}, {"jobs": "none"}, {}]
    await build(cmap, project, model)
    assert len(model.asked) == capabilities.ROUND_TRIES
    assert model.asked[0]["surfaces"] == model.asked[2]["surfaces"]
    assert cmap.entries("boards") == [] and cmap.page("boards")["complete"]


# ------------------------------------------------------------ a new revision


async def test_a_rebuild_keeps_the_persons_edits_and_marks_what_vanished_stale(
    store: FolioStore, project: Project
) -> None:
    cmap, model = await built(store, project)
    entries = {entry.area: entry for entry in cmap.entries("boards")}
    first = head(project).rev
    cmap.correct(entries["boards"].id, job="look through all boards", area="overview")
    cmap.remove(entries["settings"].id)

    folder = Path(project.folder)
    git(folder, "rm", "-q", "cmd/server/export.go")
    commit(
        folder,
        {
            "cmd/server/import.go": (
                "package main\n\nfunc init() {\n"
                '\tmux.HandleFunc("POST /import", importBoards)\n'
                '\tmux.HandleFunc("GET /boards/archive", archived)\n}\n'
            ),
            "config.yaml": "retention_days: 30\nretention_warning: true\n",
        },
    )
    model.script = [
        lambda data: {
            "jobs": [
                # the model words the corrected job its own way again, and brings back
                # the one the person removed: neither may change the map
                {
                    "job": "see every board of the team",
                    "area": "boards",
                    "into": entries["boards"].id,
                    "surfaces": numbers(data, "archive"),
                },
                {
                    "job": "choose how long boards are kept",
                    "area": "settings",
                    "surfaces": numbers(data, "retention_warning"),
                },
                {
                    "job": "import boards from a file",
                    "area": "import",
                    "surfaces": numbers(data, "/import"),
                },
            ]
        }
    ]
    await build(cmap, project, model)

    second = head(project).rev
    assert len(model.asked) == 2
    assert {s["text"] for s in model.asked[1]["surfaces"]} == {
        "POST /import",
        "GET /boards/archive",
        "retention_warning",
    }  # only what is new costs a model call
    assert model.asked[1]["removed"] == ["choose how long boards are kept"]
    assert jobs(cmap) == {
        "look through all boards": "current",
        "share a board with someone": "current",
        "export all boards to a file": "stale",
        "import boards from a file": "current",
    }
    kept = cmap.get(entries["boards"].id)
    assert kept and kept.edited and kept.area == "overview" and kept.revision == second
    assert ("route", "GET /boards/archive") in {(i["kind"], i["text"]) for i in kept.evidence}
    stale = cmap.get(entries["export"].id)
    assert stale and stale.revision == first  # the last revision its evidence was seen at
    assert [item["gone"] for item in stale.to_json()["evidence"]] == [True]
    assert jobs(cmap, states=capabilities.TOMBSTONES) == {
        "choose how long boards are kept": "removed"
    }
    assert cmap.page("boards")["stale"] == {"count": 1, "of": 4}

    # Stale entries are checked again at every later revision: the file is back.
    git(folder, "revert", "--no-edit", "HEAD")
    await build(cmap, project, model)
    assert jobs(cmap)["export all boards to a file"] == "current"
    assert jobs(cmap)["import boards from a file"] == "stale"
    assert len(model.asked) == 2  # nothing new was collected, so no model was asked


async def test_a_route_that_left_its_file_is_gone_although_the_file_stayed(
    store: FolioStore, project: Project
) -> None:
    cmap, model = await built(store, project)
    commit(
        Path(project.folder),
        {"cmd/server/export.go": "package main\n\n// the export moved to the importer\n"},
    )
    await build(cmap, project, model)
    assert jobs(cmap)["export all boards to a file"] == "stale"
    assert jobs(cmap)["share a board with someone"] == "current"


async def test_a_reopened_store_goes_on_where_the_map_stopped(
    tmp_path: Path, project: Project
) -> None:
    first = FolioStore(tmp_path / "data" / "folio.db")
    await built(first, project)
    first.close()
    again = FolioStore(tmp_path / "data" / "folio.db")
    try:
        cmap, model = CapabilityMap(again), Model()
        await build(cmap, project, model)
        assert model.asked == [] and len(cmap.entries("boards")) == 4
    finally:
        again.close()


# ------------------------------------------------------------ the person's edits


async def test_the_person_merges_two_entries_and_the_evidence_is_joined(
    store: FolioStore, project: Project
) -> None:
    cmap, _ = await built(store, project)
    entries = {entry.area: entry for entry in cmap.entries("boards")}
    merged = cmap.merge(entries["boards"].id, [entries["export"].id, entries["boards"].id])
    assert merged.edited and merged.job == "see every board of the team"
    assert {i["text"] for i in merged.evidence} == {"GET /boards", "GET /export"}
    gone = cmap.get(entries["export"].id)
    assert gone and gone.state == "merged" and gone.merged_into == merged.id
    assert "export all boards to a file" not in jobs(cmap)
    assert gone.id not in [n.entry.id for n in cmap.nearest("boards", "export all boards")]
    assert cmap.nearest("boards", "see the boards of my team")[0].entry.id == merged.id
    true_to_the_tree(cmap, project)
    with pytest.raises(Refused, match="no such entry"):
        cmap.correct(gone.id, job="export again")
    with pytest.raises(Refused, match="no such entry"):
        cmap.remove("unknown")

    other = cmap.add("elsewhere", "do something else", "", ["README.md"], head(project))
    with pytest.raises(Refused, match="different projects"):
        cmap.merge(merged.id, [other.id])


async def test_corrected_evidence_is_checked_like_any_other(
    store: FolioStore, project: Project
) -> None:
    cmap, _ = await built(store, project)
    entry = cmap.entries("boards")[0]
    with pytest.raises(Refused, match="no such file"):
        cmap.correct(entry.id, evidence=["docs/missing.md"], tree=head(project))
    with pytest.raises(Refused, match="against a revision"):
        cmap.correct(entry.id, evidence=["README.md"])
    fixed = cmap.correct(entry.id, evidence=["README.md"], tree=head(project))
    assert [i["path"] for i in fixed.evidence] == ["README.md"] and fixed.edited
    # A correction needs a job as an entry does: an empty one is refused, nothing changes.
    for empty in ("", "   "):
        with pytest.raises(Refused, match="needs a job"):
            cmap.correct(entry.id, job=empty, area="elsewhere")
    kept = cmap.get(entry.id)
    assert kept and kept.job == entry.job and kept.area == entry.area and kept.aliases == []


# ------------------------------------------------------------ nearest


async def test_nearest_returns_the_expected_entry(store: FolioStore, project: Project) -> None:
    cmap, _ = await built(store, project)
    found = cmap.nearest("boards", "Let people share one board with a colleague")
    assert found[0].entry.job == "share a board with someone"
    assert [near.score for near in found] == sorted((n.score for n in found), reverse=True)
    assert 0 < found[-1].score <= found[0].score <= 1
    assert cmap.nearest("boards", "export everything", limit=1)[0].entry.area == "export"
    kept = cmap.nearest("boards", "How long is a board kept?")
    assert kept[0].entry.job == "choose how long boards are kept" and kept[0].score > 0.5
    assert cmap.nearest("boards", "play a video") == []
    # Every entry of this map holds "board": a text that shares only that finds nothing.
    assert cmap.nearest("boards", "open a board") == []
    assert cmap.nearest("boards", 'a "?" (') == []
    assert cmap.nearest("another-project", "share a board") == []
    cmap.remove(found[0].entry.id)
    assert "share a board with someone" not in {
        near.entry.job for near in cmap.nearest("boards", "share a board")
    }
    assert capabilities.nearest(store, "boards", "export everything")[0].entry.area == "export"


async def test_nearest_returns_a_stale_entry_and_says_it_is_stale(
    store: FolioStore, project: Project
) -> None:
    """Whether a capability whose evidence vanished still counts is the caller's
    decision: nearest returns it with its state, as it returns a current one."""
    cmap, _ = await built(store, project)
    folder = Path(project.folder)
    git(folder, "rm", "-q", "cmd/server/export.go")
    commit(folder, {})
    assert cmap.recheck("boards", head(project)) == 1
    found = cmap.nearest("boards", "Export every board to a file")
    assert [(near.entry.job, near.entry.state) for near in found][:1] == [
        ("export all boards to a file", "stale")
    ]
    shared = cmap.nearest("boards", "Let people share one board with a colleague")
    assert (shared[0].entry.job, shared[0].entry.state) == ("share a board with someone", "current")


WORDED = [
    ("see every board of the team", "boards"),
    ("share a board with someone", "sharing"),
    ("export all boards to a file", "export"),
    ("choose how long boards are kept", "settings"),
    ("schedule a task to run every morning", "schedule"),
    ("sign in with a password", "account"),
    ("keep a copy of a board for later", "backup"),
]


async def test_nearest_tells_no_match_from_a_match(store: FolioStore, tmp_path: Path) -> None:
    """Function words and words every entry holds say nothing about a job: a text that
    shares only those with the map finds nothing, whatever it is about."""
    cmap = await worded_map(store, tmp_path)
    for unrelated in (
        "play the video",
        "print a receipt for the customer",
        "translate the interface into all languages",
        "ask a question",
        "start a party",
    ):
        assert cmap.nearest("many", unrelated) == [], unrelated
    # "board" is held by four of seven entries: alone it is a faint match at best.
    assert all(near.score < 0.3 for near in cmap.nearest("many", "open a board"))
    assert cmap.nearest("many", "run a scheduled task each morning")[0].entry.area == "schedule"
    assert cmap.nearest("many", "Sign-in with passwords")[0].entry.area == "account"
    assert cmap.nearest("many", "a backup copy")[0].entry.area == "backup"


def test_one_entry_alone_is_weighed_as_one_of_two(store: FolioStore, project: Project) -> None:
    """`N` counts as at least 2: one entry alone holds every word it has, so it cannot
    tell a word that names its job from one every job would have. A restatement of it
    scores as it does beside a second entry that shares none of its words; from two
    entries on, a word weighs by how many of the `N` hold it."""
    cmap, tree = CapabilityMap(store), head(project)
    restated = "export a board as a PDF file"  # export, board and file held; pdf not

    def weighs(held: int, total: int) -> float:
        return math.log(1 + (total - held + 0.5) / (held + 0.5))

    def score(total: int) -> float:
        held, lacking = weighs(1, total), weighs(0, total)
        return round(2 * 3 * held / (3 * held + lacking + 3 * held), 3)

    cmap.add("boards", "export a board to a file", "export", ["README.md"], tree)
    assert [near.score for near in cmap.nearest("boards", restated)] == [score(2)] == [0.699]
    cmap.add("boards", "schedule a reminder for a card", "reminders", ["README.md"], tree)
    assert [near.score for near in cmap.nearest("boards", restated)] == [score(2)]
    cmap.add("boards", "share a column with someone", "sharing", ["README.md"], tree)
    assert [near.score for near in cmap.nearest("boards", restated)] == [score(3)] == [0.739]


async def test_nearest_reads_scripts_without_spaces(store: FolioStore, project: Project) -> None:
    tree = head(project)
    cmap = CapabilityMap(store)
    cmap.add("boards", "每天早上运行任务", "计划", ["README.md"], tree)
    cmap.add("boards", "导出所有看板", "导出", ["README.md"], tree)
    assert [n.entry.job for n in cmap.nearest("boards", "安排任务每天运行")] == ["每天早上运行任务"]


# ------------------------------------------------------------ the loop and the page


async def test_the_page_carries_the_map_of_every_project_that_is_switched_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world(tmp_path, monkeypatch)
    folder = tmp_path / "work" / "boards"
    commit(folder, GO_SERVICE)
    key = world.add(folder, threads=4)
    await world.folio.sync()
    await world.folio.confirm()
    project = world.store.project(key)
    assert project
    page = await world.folio.overview()
    assert page["capabilities"] == [
        {
            "project": key,
            "revision": "",
            "complete": False,
            "surfaces": {"sorted": 0, "of": 0},
            "stale": {"count": 0, "of": 0},
            "entries": [],
        }
    ]

    model = Model()
    model.script = [by_jobs(("share a board with someone", "sharing", ("share", "Share")))]
    monkeypatch.setattr(world.folio._research, "ask", model)
    researched: list[str] = []

    async def research_step(*args: Any, **kwargs: Any) -> None:
        researched.append("step")

    async def charter_step(*args: Any, **kwargs: Any) -> bool:
        researched.append("charter")
        return False

    monkeypatch.setattr(world.folio._research, "step", research_step)
    monkeypatch.setattr(loop.charter, "step", charter_step)
    await world.folio._research_step(project)
    # The map round took this pass's research step; the charter kept its turn after it.
    assert researched == ["charter"] and len(model.asked) == 1
    await world.folio._research_step(project)
    assert researched == ["charter", "step", "charter"] and len(model.asked) == 1
    shown = (await world.folio.overview())["capabilities"][0]
    assert shown["complete"] and shown["surfaces"] == {"sorted": 7, "of": 7}
    assert [entry["job"] for entry in shown["entries"]] == ["share a board with someone"]
    assert shown["entries"][0]["evidence"][0].keys() == {"kind", "path", "text", "gone"}
    await world.folio.close()


def test_the_collected_surfaces_of_the_fixture(project: Project) -> None:
    found = reachable.collect(head(project))
    assert [(s.kind, s.text) for s in found] == [
        ("command", "boards serve --port 8080"),
        ("route", "GET /export"),
        ("route", "GET /boards"),
        ("route", "POST /boards/{id}/share"),
        ("setting", "retention_days"),
        ("doc", "Boards"),
        ("doc", "Share a board"),
    ]


# ------------------------------------------------------------ evidence over time


def answer_into(entry_id: str, *needles: str, job: str = "") -> Any:
    def answer(data: dict[str, Any]) -> dict[str, Any]:
        return {"jobs": [{"job": job, "into": entry_id, "surfaces": numbers(data, *needles)}]}

    return answer


async def test_a_stale_entry_is_current_again_only_with_evidence_that_is_there(
    store: FolioStore, tmp_path: Path
) -> None:
    """An entry whose evidence is gone and full to the limit gets a new route from a
    round: the route is kept, what is gone makes room for it, and the entry is current
    because something of it is there, not because a round touched it."""
    folder = tmp_path / "guide"
    headings = "".join(f"## Heading {n}\n" for n in range(30))
    rev = commit(folder, {"docs/a.md": headings})
    project = Project(key="guide", folder=str(folder), name="guide")
    cmap = CapabilityMap(store)
    full = [
        {"kind": "doc", "path": "docs/a.md", "text": f"Heading {n}"}
        for n in range(capabilities.EVIDENCE_LIMIT + 6)
    ]
    entry = cmap.add("guide", "read the guide", "docs", full, Tree(folder, rev), by_person=False)
    assert len(entry.evidence) == len(full)  # all of it is there: nothing is dropped

    git(folder, "rm", "-q", "docs/a.md")
    commit(folder, {"main.go": 'mux.HandleFunc("GET /guide", g)\n'})
    model = Model()
    model.script = [answer_into(entry.id, "/guide")]
    await cmap.step(project, model)
    assert len(model.asked) == 1  # the survey made the entry stale before the round
    kept = cmap.get(entry.id)
    assert kept and kept.state == "current"
    assert len(kept.evidence) == capabilities.EVIDENCE_LIMIT
    assert kept.evidence[0]["text"] == "GET /guide" and not kept.evidence[0].get("gone")
    assert all(item.get("gone") for item in kept.evidence[1:])
    true_to_the_tree(cmap, project)

    # The person merges in an entry whose evidence is there: it comes before what is gone.
    other = cmap.add("guide", "open the guide", "docs", ["main.go"], head(project))
    merged = cmap.merge(entry.id, [other.id])
    assert [i["path"] for i in merged.evidence[:2]] == ["main.go", "main.go"]
    assert len(merged.evidence) == capabilities.EVIDENCE_LIMIT
    true_to_the_tree(cmap, project)


async def test_a_job_worded_again_joins_its_entry(store: FolioStore, project: Project) -> None:
    """A round that words a job exactly as an entry is worded, without naming it, adds
    evidence to that entry instead of a second one, and a stale entry so joined is
    current again."""
    cmap, model = await built(store, project)
    export = next(e for e in cmap.entries("boards") if e.area == "export")
    folder = Path(project.folder)
    git(folder, "rm", "-q", "cmd/server/export.go")
    commit(
        folder,
        {"cmd/server/zip.go": 'package main\nfunc init() { mux.HandleFunc("GET /zip", z) }\n'},
    )
    model.script = [by_jobs(("Export all boards to a file.", "export", ("/zip",)))]
    await build(cmap, project, model)
    assert len(model.asked) == 2
    assert list(jobs(cmap)).count("export all boards to a file") == 1
    assert len(cmap.entries("boards")) == 4
    joined = cmap.get(export.id)
    assert joined and joined.state == "current"
    assert {(i["text"], bool(i.get("gone"))) for i in joined.evidence} == {
        ("GET /export", True),
        ("GET /zip", False),
    }
    true_to_the_tree(cmap, project)


async def test_a_wording_the_person_replaced_still_means_their_entry(
    store: FolioStore, project: Project
) -> None:
    cmap, model = await built(store, project)
    boards = next(e for e in cmap.entries("boards") if e.area == "boards")
    cmap.correct(boards.id, job="look through all boards")
    archive = 'package main\nfunc init() { mux.HandleFunc("GET /archive", a) }\n'
    commit(Path(project.folder), {"cmd/server/archive.go": archive})
    # The model words the new surface the way it worded the job before the correction.
    model.script = [by_jobs(("see every board of the team", "boards", ("/archive",)))]
    await build(cmap, project, model)
    assert len(model.asked) == 2
    assert "see every board of the team" not in jobs(cmap) and len(jobs(cmap)) == 4
    kept = cmap.get(boards.id)
    assert kept and kept.job == "look through all boards" and kept.edited
    assert "GET /archive" in {item["text"] for item in kept.evidence}
    assert kept.aliases == ["see every board of the team"]
    # Worded back the way it was, the old wording is no longer an earlier one.
    assert cmap.correct(boards.id, job="See every board of the team").aliases == [
        "look through all boards"
    ]


async def test_a_round_brings_nothing_back_through_a_merged_or_removed_entry(
    store: FolioStore, project: Project
) -> None:
    cmap, model = await built(store, project)
    entries = {entry.area: entry for entry in cmap.entries("boards")}
    cmap.merge(entries["boards"].id, [entries["export"].id])
    cmap.remove(entries["settings"].id)
    commit(
        Path(project.folder),
        {
            "cmd/server/more.go": (
                'package main\nfunc init() {\n\tmux.HandleFunc("GET /csv", c)\n'
                '\tmux.HandleFunc("GET /keep", k)\n}\n'
            )
        },
    )
    model.script = [
        lambda data: {
            "jobs": [
                # worded as the merged entry: its evidence goes to the entry it was merged into
                {"job": "export all boards to a file", "surfaces": numbers(data, "/csv")},
                # named by the id of the removed entry: the person took that job back
                {
                    "job": "decide how long a board stays",
                    "into": entries["settings"].id,
                    "surfaces": numbers(data, "/keep"),
                },
            ]
        }
    ]
    await build(cmap, project, model)
    assert len(model.asked) == 2 and len(cmap.entries("boards")) == 2
    kept = cmap.get(entries["boards"].id)
    assert kept and "GET /csv" in {item["text"] for item in kept.evidence}
    assert "GET /keep" not in {i["text"] for e in cmap.entries("boards") for i in e.evidence}
    removed = cmap.get(entries["settings"].id)
    assert removed and removed.state == "removed"


async def test_an_edit_made_while_the_model_thinks_stands(
    store: FolioStore, project: Project
) -> None:
    cmap, model = await built(store, project)
    entries = {entry.area: entry for entry in cmap.entries("boards")}
    commit(
        Path(project.folder),
        {
            "cmd/server/more.go": (
                'package main\nfunc init() {\n\tmux.HandleFunc("GET /boards/archive", a)\n'
                '\tmux.HandleFunc("GET /export/csv", c)\n}\n'
            )
        },
    )

    def meanwhile(data: dict[str, Any]) -> dict[str, Any]:
        # the person edits while the model is thinking
        cmap.remove(entries["export"].id)
        cmap.correct(entries["boards"].id, job="look through all boards", area="overview")
        return {
            "jobs": [
                {"job": "export", "into": entries["export"].id, "surfaces": numbers(data, "csv")},
                {"job": "see", "into": entries["boards"].id, "surfaces": numbers(data, "archive")},
            ]
        }

    model.script = [meanwhile]
    await build(cmap, project, model)
    assert len(model.asked) == 2 and len(cmap.entries("boards")) == 3
    removed = cmap.get(entries["export"].id)
    assert removed and removed.state == "removed" and removed.edited
    corrected = cmap.get(entries["boards"].id)
    assert corrected and corrected.state == "current" and corrected.edited
    assert (corrected.job, corrected.area) == ("look through all boards", "overview")
    assert "GET /boards/archive" in {item["text"] for item in corrected.evidence}
    true_to_the_tree(cmap, project)


async def test_an_edit_made_while_a_revision_is_checked_stands(
    store: FolioStore, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    cmap, model = await built(store, project)
    share = next(e for e in cmap.entries("boards") if e.area == "sharing")
    reading = CapabilityMap._verdicts

    def verdicts(entries: list[Any], tree: Tree) -> dict[str, tuple[bool, str]]:
        found = reading(entries, tree)
        cmap.correct(share.id, job="give a colleague a board", area="people")
        return found

    monkeypatch.setattr(CapabilityMap, "_verdicts", staticmethod(verdicts))
    commit(Path(project.folder), {"NOTES.txt": "unrelated\n"})
    await build(cmap, project, model)
    kept = cmap.get(share.id)
    assert kept and (kept.job, kept.area, kept.edited) == (
        "give a colleague a board",
        "people",
        True,
    )
    assert kept.state == "current" and kept.revision == head(project).rev


async def test_an_unchanged_file_past_what_a_collector_reads_stays_current(
    store: FolioStore, tmp_path: Path
) -> None:
    """A monorepo has more manifests than a collector reads; a new one pushes an old one
    past the cap. That file did not change, so its entry is still current; a change to
    it is read on its own, and only what it no longer declares is gone."""
    folder = tmp_path / "mono"
    count = reachable.FILES_READ
    commit(
        folder,
        {
            f"packages/p{n:02d}/package.json": json.dumps({"scripts": {f"build-p{n:02d}": "x"}})
            for n in range(count)
        },
    )
    project = Project(key="mono", folder=str(folder), name="mono")
    last = f"packages/p{count - 1:02d}/package.json"
    script = f"npm run build-p{count - 1:02d}"
    cmap = CapabilityMap(store)
    model = Model()
    model.script = [by_jobs(("build the last package", "build", (script,)))]
    await build(cmap, project, model)
    (entry,) = cmap.entries("mono")
    assert [(i["path"], i["text"]) for i in entry.evidence] == [(last, script)]

    commit(folder, {"packages/a0/package.json": json.dumps({"scripts": {"x": "y"}})})
    assert script not in {s.text for s in reachable.collect(head(project))}  # past the cap
    await build(cmap, project, model)
    assert jobs_of(cmap, "mono") == {"build the last package": "current"}

    # The file changes and still declares the script: read on its own, it is there.
    commit(folder, {last: json.dumps({"scripts": {"lint": "x", f"build-p{count - 1:02d}": "y"}})})
    await build(cmap, project, model)
    assert jobs_of(cmap, "mono") == {"build the last package": "current"}
    true_to_the_tree(cmap, project)

    # The script is gone from the file: now the entry is stale.
    commit(folder, {last: json.dumps({"scripts": {"lint": "x"}})})
    await build(cmap, project, model)
    assert jobs_of(cmap, "mono") == {"build the last package": "stale"}


def jobs_of(cmap: CapabilityMap, key: str) -> dict[str, str]:
    return {entry.job: entry.state for entry in cmap.entries(key)}


def test_a_route_the_file_does_not_declare_is_refused(store: FolioStore, project: Project) -> None:
    cmap, tree = CapabilityMap(store), head(project)
    with pytest.raises(
        Refused, match="not declared at revision .*'GET /import' in cmd/server/main.go"
    ):
        cmap.add(
            "boards",
            "import boards",
            "import",
            [{"kind": "route", "path": "cmd/server/main.go", "text": "GET /import"}],
            tree,
        )
    kept = cmap.add(
        "boards",
        "see every board",
        "boards",
        [{"kind": "route", "path": "cmd/server/main.go", "text": "GET /boards"}],
        tree,
    )
    assert kept.state == "current" and kept.evidence[0]["oid"] == tree.oid("cmd/server/main.go")


def test_a_command_its_readme_still_shows_stays_while_a_translation_shows_it_too(
    store: FolioStore, tmp_path: Path
) -> None:
    """A translation that repeats a command of the README it is made from took the
    command away from it: read with the translation, the README declared nothing, so its
    entry went stale, the whole tree did not list it, and the person could not cite it
    from both files."""
    folder = tmp_path / "tool"
    first = commit(
        folder,
        {"README.md": "# Tool\n\n```sh\n$ tool sync\n```\n", "README.de.md": "# Werkzeug\n"},
    )
    cmap = CapabilityMap(store)
    sync = {"kind": "command", "path": "README.md", "text": "tool sync"}
    cmap.add("tool", "sync the notes", "sync", [sync], Tree(folder, first))
    guide = {"kind": "doc", "path": "README.de.md", "text": "Werkzeug"}
    cmap.add("tool", "read the guide in German", "docs", [guide], Tree(folder, first))

    second = commit(
        folder,
        {
            "README.md": "# Tool\n\nIntro.\n\n```sh\n$ tool sync\n```\n",
            "README.de.md": "# Werkzeug\n\n```sh\n$ tool sync\n```\n",
        },
    )
    tree = Tree(folder, second)
    assert cmap.recheck("tool", tree) == 0
    assert jobs_of(cmap, "tool") == {
        "sync the notes": "current",
        "read the guide in German": "current",
    }
    both = reachable.declared_in(tree, ["README.md", "README.de.md"])
    assert {"command|README.md|tool sync", "command|README.de.md|tool sync"} <= both
    collected = {s.key for s in reachable.collect(tree)}
    assert {"command|README.md|tool sync", "command|README.de.md|tool sync"} <= collected
    offered = [s for s in reachable.shortlist(reachable.collect(tree)) if s.kind == "command"]
    assert [(s.path, s.text) for s in offered] == [("README.md", "tool sync")]  # put once
    cited = cmap.add("tool", "sync", "sync", [sync, {**sync, "path": "README.de.md"}], tree)
    assert [i["path"] for i in cited.evidence] == ["README.md", "README.de.md"]


def submodule_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    """A repository with ``files`` whose path ``vendored`` is a submodule of a local one."""
    library = tmp_path / "library"
    commit(library, {"lib.txt": "a library\n"})
    folder = tmp_path / "with-submodule"
    commit(folder, files)
    git(folder, "-c", "protocol.file.allow=always", "submodule", "add", str(library), "vendored")
    git(folder, "commit", "-m", "vendor the library")
    return folder


def test_a_submodule_is_no_evidence(store: FolioStore, tmp_path: Path) -> None:
    """git lists a submodule as the commit it points at: its files are not the tree's,
    and its path is no file of the revision. It was taken as one."""
    folder = submodule_repo(tmp_path, {"README.md": "# Main\n"})
    tree = Tree(folder, git(folder, "rev-parse", "HEAD"))
    assert not tree.has("vendored") and tree.oid("vendored") == ""
    assert tree.has(".gitmodules") and tree.has("README.md")
    cmap = CapabilityMap(store)
    with pytest.raises(Refused, match="no such file at revision .*: vendored"):
        cmap.add("main", "use the vendored library", "library", ["vendored"], tree)
    assert reachable.declared_in(tree, ["vendored"]) == frozenset()


def test_a_file_a_submodule_took_the_place_of_is_gone(store: FolioStore, tmp_path: Path) -> None:
    """Evidence is a file of the revision: a path a submodule took over is gone."""
    folder = tmp_path / "main"
    first = commit(folder, {"README.md": "# Main\n", "vendored": "a file for now\n"})
    cmap = CapabilityMap(store)
    cmap.add("main", "use the vendored library", "library", ["vendored"], Tree(folder, first))
    library = tmp_path / "library"
    commit(library, {"lib.txt": "a library\n"})
    git(folder, "rm", "-q", "vendored")
    git(folder, "-c", "protocol.file.allow=always", "submodule", "add", str(library), "vendored")
    git(folder, "commit", "-m", "vendor the library")
    assert cmap.recheck("main", Tree(folder, git(folder, "rev-parse", "HEAD"))) == 1
    (entry,) = cmap.entries("main")
    assert entry.state == "stale" and entry.evidence[0]["gone"] is True


# ------------------------------------------------------------ when git or a file fails


def failing_grep(monkeypatch: pytest.MonkeyPatch) -> None:
    real = gitcmd.git

    def git_call(args: list[str], cwd: Any, **kwargs: Any) -> gitcmd.Result:
        if "grep" in args:
            return gitcmd.Result(124, "", "git did not finish within 60 s")
        return real(args, cwd, **kwargs)

    monkeypatch.setattr(gitcmd, "git", git_call)


async def test_a_git_failure_changes_nothing_and_is_tried_again(
    store: FolioStore, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    cmap, model = await built(store, project)
    first = cmap.status("boards")
    commit(Path(project.folder), {"NOTES.txt": "unrelated\n"})

    failing_grep(monkeypatch)
    assert await cmap.step(project, model) is False
    assert set(jobs(cmap).values()) == {"current"} and cmap.status("boards") == first
    resting = int(store.meta("capabilities.rest.boards"))
    assert resting > capabilities.now_ms()
    monkeypatch.undo()

    # git works again; the map rests until its time is up, then surveys the revision.
    assert await cmap.step(project, model) is False and cmap.status("boards") == first
    monkeypatch.setattr(capabilities, "now_ms", lambda: resting + 1)
    await build(cmap, project, model)
    assert set(jobs(cmap).values()) == {"current"} and len(model.asked) == 1
    assert cmap.status("boards") == {"revision": head(project).rev, "sorted": 7, "of": 7}
    again = CapabilityMap(store)  # a restart reads the same
    assert {e.job: e.state for e in again.entries("boards")} == jobs(cmap)
    true_to_the_tree(cmap, project)


async def test_a_map_step_no_seat_answers_makes_the_whole_pass_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world(tmp_path, monkeypatch)
    folder = tmp_path / "work" / "boards"
    commit(folder, GO_SERVICE)
    key = world.add(folder, threads=4)
    await world.folio.sync()
    await world.folio.confirm()
    project = world.store.project(key)
    assert project
    done: list[str] = []
    seat: dict[str, Exception] = {
        "gone": CapacityDeferred("no subscription or local seat answered")
    }

    async def no_seat(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise seat["gone"]

    async def research_step(*args: Any, **kwargs: Any) -> None:
        done.append("research")

    async def charter_step(*args: Any, **kwargs: Any) -> bool:
        done.append("charter")
        return False

    monkeypatch.setattr(world.folio._research, "ask", no_seat)
    monkeypatch.setattr(world.folio._research, "step", research_step)
    monkeypatch.setattr(loop.charter, "step", charter_step)
    await world.folio._research_step(project)
    # No seat answered: not the map's failure, so it does not rest, and the loop backs
    # off as it does for research; research and the charter wait with it.
    assert done == []
    assert world.store.meta(f"capabilities.rest.{key}") == ""
    assert world.store.meta(f"research.failures.{key}") == "1"
    assert world.folio._research_wait == "retry"
    # The person's own sessions took every seat: the pass waits for them instead.
    seat["gone"] = ForegroundActive("foreground work occupies research capacity")
    await world.folio._research_step(project)
    assert done == [] and world.folio._research_wait == "capacity"
    assert world.store.meta(f"research.failures.{key}") == "1"
    await world.folio.close()


async def test_a_failing_map_never_holds_up_research_or_the_charter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world(tmp_path, monkeypatch)
    folder = tmp_path / "work" / "boards"
    commit(folder, {**GO_SERVICE, "web/package.json": "[" * 200_000 + "]" * 200_000})
    key = world.add(folder, threads=4)
    await world.folio.sync()
    await world.folio.confirm()
    project = world.store.project(key)
    assert project
    done: list[str] = []
    surveys: list[str] = []
    survey = world.folio._capabilities.survey

    def broken(project: Project, rev: str) -> Any:
        surveys.append(rev)
        survey(project, rev)  # a hostile manifest is read without an error ...
        raise RuntimeError("a bug in the map")  # ... and a bug in the map is contained

    async def research_step(*args: Any, **kwargs: Any) -> None:
        done.append("research")

    async def charter_step(*args: Any, **kwargs: Any) -> bool:
        done.append("charter")
        return False

    monkeypatch.setattr(world.folio._capabilities, "survey", broken)
    monkeypatch.setattr(world.folio._research, "ask", Model())
    monkeypatch.setattr(world.folio._research, "step", research_step)
    monkeypatch.setattr(loop.charter, "step", charter_step)
    await world.folio._research_step(project)
    assert done == ["research", "charter"] and len(surveys) == 1
    assert world.store.meta(f"research.failures.{key}") == "0"
    await world.folio._research_step(project)
    assert done == ["research", "charter"] * 2 and len(surveys) == 1  # the map rests
    await world.folio.close()


# ------------------------------------------------------------ over several revisions


async def test_a_route_that_left_its_file_stays_gone_at_every_later_revision(
    store: FolioStore, project: Project
) -> None:
    """An item keeps the object id of a file that held it. Found gone, it keeps that id:
    the next revision that leaves the file alone must not read "same file, so still
    there". An item a map stored before this rule, with the id of the file that dropped
    it, is read again as well."""
    cmap, model = await built(store, project)
    export = next(e for e in cmap.entries("boards") if e.area == "export")
    held = export.evidence[0]["oid"]
    folder = Path(project.folder)
    commit(folder, {"cmd/server/export.go": "package main\n\n// the export moved away\n"})
    await build(cmap, project, model)
    assert jobs(cmap)["export all boards to a file"] == "stale"
    for note in ("one", "two"):
        commit(folder, {"NOTES.txt": f"unrelated {note}\n"})
        await build(cmap, project, model)
        assert jobs(cmap)["export all boards to a file"] == "stale", note
        true_to_the_tree(cmap, project)
    gone = cmap.get(export.id)
    assert gone and [(i["gone"], i["oid"]) for i in gone.evidence] == [(True, held)]

    # As an earlier map stored it: the gone item with the id of the file that dropped it.
    dropped = head(project).oid("cmd/server/export.go")
    stored = [{**gone.evidence[0], "oid": dropped}]
    with cmap._lock:
        cmap._conn.execute(
            "UPDATE capabilities SET evidence = ? WHERE id = ?", (json.dumps(stored), export.id)
        )
        cmap._conn.commit()
    commit(folder, {"NOTES.txt": "unrelated three\n"})
    await build(cmap, project, model)
    assert jobs(cmap)["export all boards to a file"] == "stale"
    true_to_the_tree(cmap, project)


async def test_a_vanished_claim_the_first_map_kept_as_there_is_read_again_once(
    store: FolioStore, project: Project
) -> None:
    """The map as #2367 shipped it gave a route it found gone the object id of the file
    that dropped it, and read it back as there at the next revision that left the file
    alone. The person's own app may hold such rows: current, with evidence that does
    not exist. Opened on rows older than ``EVIDENCE_VERSION``, the map forgets the ids
    of its claims once and surveys again at the revision it was at."""
    cmap, model = await built(store, project)
    export = next(e for e in cmap.entries("boards") if e.area == "export")
    folder = Path(project.folder)
    commit(folder, {"cmd/server/export.go": "package main\n\nfunc init() {}\n"})
    await build(cmap, project, model)
    assert jobs(cmap)["export all boards to a file"] == "stale"
    rev = head(project).rev
    assert cmap.status("boards")["revision"] == rev

    # As the first map left it one revision later: there, with the id of the file that
    # dropped it; the revision noted as surveyed, and no version of the evidence noted.
    item = {**export.evidence[0], "oid": head(project).oid("cmd/server/export.go")}
    item.pop("gone", None)
    with cmap._lock:
        cmap._conn.execute(
            "UPDATE capabilities SET evidence = ?, state = 'current' WHERE id = ?",
            (json.dumps([item]), export.id),
        )
        cmap._conn.commit()
    store.set_meta(capabilities._VERSION_KEY, "")
    assert jobs(cmap)["export all boards to a file"] == "current"

    reopened = CapabilityMap(store)
    assert reopened.status("boards")["revision"] == ""  # surveyed again
    await build(reopened, project, model)
    assert jobs(reopened)["export all boards to a file"] == "stale"
    assert reopened.status("boards")["revision"] == rev
    true_to_the_tree(reopened, project)

    # Once: what the check then found there keeps its id at every later opening.
    def ids() -> list[str]:
        return [
            str(i.get("oid", ""))
            for e in CapabilityMap(store).entries("boards")
            for i in e.evidence
            if i["kind"] != "file" and not i.get("gone")
        ]

    proven = ids()
    assert proven and all(proven) and ids() == proven


# ------------------------------------------------------------ evidence that is there


async def test_evidence_that_is_there_is_never_dropped(store: FolioStore, tmp_path: Path) -> None:
    """Each surface is put to a model once, so a cited surface that is there is kept,
    however many an entry has; only what is gone is capped. Else an entry whose kept
    evidence vanished went stale while evidence it dropped was still there."""
    folder = tmp_path / "guide"
    count = capabilities.EVIDENCE_LIMIT + 6
    commit(folder, {"docs/a.md": "".join(f"## Heading {n}\n" for n in range(count))})
    project = Project(key="guide", folder=str(folder), name="guide")
    cmap, model = CapabilityMap(store), Model()
    model.script = [by_jobs(("read the guide", "docs", ("Heading",)))]
    await build(cmap, project, model)
    (entry,) = cmap.entries("guide")
    assert len(entry.evidence) == count  # every surface the round cited

    commit(folder, {"main.go": 'mux.HandleFunc("GET /guide", g)\n'})
    model.script = [answer_into(entry.id, "/guide")]
    await build(cmap, project, model)
    full = cmap.get(entry.id)
    assert full and len(full.evidence) == count + 1
    assert not any(item.get("gone") for item in full.evidence)

    # Only the last heading stays, and the route goes: that heading keeps it current.
    git(folder, "rm", "-q", "main.go")
    commit(folder, {"docs/a.md": f"## Heading {count - 1}\n"})
    await build(cmap, project, model)
    kept = cmap.get(entry.id)
    assert kept and kept.state == "current"
    assert [i["text"] for i in kept.evidence if not i.get("gone")] == [f"Heading {count - 1}"]
    assert len(kept.evidence) == capabilities.EVIDENCE_LIMIT  # what is gone fills the rest
    true_to_the_tree(cmap, project)


async def test_past_the_cap_what_is_there_stays_and_nothing_that_is_gone(
    store: FolioStore, tmp_path: Path
) -> None:
    """More items there than the cap holds leave no room for what is gone: 26 headings
    there and 10 gone are 26 items, not 34."""
    folder = tmp_path / "guide"
    count = capabilities.EVIDENCE_LIMIT + 12
    commit(folder, {"docs/a.md": "".join(f"## Heading {n}\n" for n in range(count))})
    project = Project(key="guide", folder=str(folder), name="guide")
    cmap, model = CapabilityMap(store), Model()
    model.script = [by_jobs(("read the guide", "docs", ("Heading",)))]
    await build(cmap, project, model)
    (entry,) = cmap.entries("guide")
    assert len(entry.evidence) == count

    there = capabilities.EVIDENCE_LIMIT + 2
    commit(folder, {"docs/a.md": "".join(f"## Heading {n}\n" for n in range(there))})
    await build(cmap, project, model)
    kept = cmap.get(entry.id)
    assert kept and kept.state == "current"
    assert sorted(item["text"] for item in kept.evidence) == sorted(
        f"Heading {n}" for n in range(there)
    )
    assert not any(item.get("gone") for item in kept.evidence)
    true_to_the_tree(cmap, project)


# ------------------------------------------------------------ rules of the map


async def test_the_persons_need_of_the_seat_makes_the_pass_wait_and_the_map_never_rests(
    store: FolioStore, project: Project
) -> None:
    cmap = CapabilityMap(store)

    async def taken(instruction: str, data: Any) -> dict[str, Any]:
        raise CapacityDeferred("the person's own session holds the seat")

    with pytest.raises(CapacityDeferred):
        await cmap.step(project, taken)
    assert store.meta("capabilities.rest.boards") == ""
    model = Model()
    assert await cmap.step(project, model) is True and len(model.asked) == 1


async def test_evidence_merged_into_a_stale_entry_makes_it_current(
    store: FolioStore, project: Project
) -> None:
    cmap, model = await built(store, project)
    entries = {entry.area: entry for entry in cmap.entries("boards")}
    folder = Path(project.folder)
    git(folder, "rm", "-q", "cmd/server/export.go")
    commit(folder, {"NOTES.txt": "unrelated\n"})
    await build(cmap, project, model)
    assert jobs(cmap)["export all boards to a file"] == "stale"
    merged = cmap.merge(entries["export"].id, [entries["boards"].id])
    assert merged.state == "current" and jobs(cmap) == {
        "export all boards to a file": "current",
        "share a board with someone": "current",
        "choose how long boards are kept": "current",
    }
    true_to_the_tree(cmap, project)


async def test_a_readable_answer_gives_the_next_batch_all_its_tries(
    store: FolioStore, tmp_path: Path
) -> None:
    routes = "".join(f'mux.HandleFunc("GET /r{n:02d}", h)\n' for n in range(50))
    commit(tmp_path / "two", {"main.go": routes})
    project = Project(key="two", folder=str(tmp_path / "two"), name="two")
    cmap, model = CapabilityMap(store), Model()

    def first(data: dict[str, Any]) -> dict[str, Any]:
        return {"jobs": [{"job": "open the first route", "area": "routes", "surfaces": [1]}]}

    def last(data: dict[str, Any]) -> dict[str, Any]:
        n = len(data["surfaces"])
        return {"jobs": [{"job": "open the last route", "area": "routes", "surfaces": [n]}]}

    model.script = [{}, {}, first, {}, last]
    await build(cmap, project, model)
    assert len(model.asked) == 5
    assert model.asked[3]["surfaces"] == model.asked[4]["surfaces"] != model.asked[2]["surfaces"]
    assert sorted(jobs_of(cmap, "two")) == ["open the first route", "open the last route"]


async def test_a_listed_entry_keeps_its_wording_from_a_tombstone_worded_the_same(
    store: FolioStore, project: Project
) -> None:
    cmap, model = await built(store, project)
    export = next(e for e in cmap.entries("boards") if e.area == "export")
    cmap.remove(export.id)
    again = cmap.add(
        "boards", "export all boards to a file", "export", ["README.md"], head(project)
    )
    zipped = 'package main\nfunc init() { mux.HandleFunc("GET /zip", z) }\n'
    commit(Path(project.folder), {"cmd/server/zip.go": zipped})
    model.script = [by_jobs(("Export all boards to a file.", "export", ("/zip",)))]
    await build(cmap, project, model)
    assert len(model.asked) == 2
    kept = cmap.get(again.id)
    assert kept and "GET /zip" in {item["text"] for item in kept.evidence}
    removed = cmap.get(export.id)
    assert removed and removed.state == "removed"


async def test_the_newest_wordings_the_person_replaced_still_mean_their_entry(
    store: FolioStore, project: Project
) -> None:
    cmap, _ = await built(store, project)
    boards = next(e for e in cmap.entries("boards") if e.area == "boards")
    names = "alpha bravo charlie delta echo foxtrot golf hotel india juliet".split()
    worded = [boards.job, *(f"browse the {name} boards" for name in names)]
    for wording in worded[1:]:
        cmap.correct(boards.id, job=wording)
    kept = cmap.get(boards.id)
    assert kept and kept.job == worded[-1]
    assert kept.aliases == worded[-1 - capabilities.WORDINGS_KEPT : -1]


async def test_one_job_worded_twice_in_a_round_is_one_entry(
    store: FolioStore, project: Project
) -> None:
    cmap, model = await built(store, project)
    archive = (
        'package main\nfunc init() {\n\tmux.HandleFunc("GET /archive", a)\n'
        '\tmux.HandleFunc("GET /archive/old", o)\n}\n'
    )
    commit(Path(project.folder), {"cmd/server/archive.go": archive})

    def twice(data: dict[str, Any]) -> dict[str, Any]:
        old = numbers(data, "/archive/old")
        return {
            "jobs": [
                {"job": "archive old boards", "area": "archive", "surfaces": old},
                {
                    "job": "Archive old boards.",
                    "area": "archive",
                    "surfaces": [n for n in numbers(data, "/archive") if n not in old],
                },
            ]
        }

    model.script = [twice]
    await build(cmap, project, model)
    archived = [entry for entry in cmap.entries("boards") if entry.area == "archive"]
    assert len(archived) == 1
    assert {item["text"] for item in archived[0].evidence} == {"GET /archive", "GET /archive/old"}


async def test_a_round_is_shown_a_bounded_list_the_entries_next_to_its_surfaces_first(
    store: FolioStore, tmp_path: Path
) -> None:
    folder = tmp_path / "wide"
    rev = commit(
        folder,
        {
            "README.md": "# Wide\n",
            "api/routes.go": 'mux.HandleFunc("GET /near", h)\n',
            "api/new.go": 'mux.HandleFunc("GET /new", h)\n',
        },
    )
    tree = Tree(folder, rev)
    cmap, model = CapabilityMap(store), Model()
    near = cmap.add("wide", "open the near route", "zeta", ["api/routes.go"], tree)
    far = [
        cmap.add("wide", f"do far thing {n}", "far", ["README.md"], tree)
        for n in range(2 * capabilities.KNOWN_SHOWN + 10)
    ]
    for entry in far[: capabilities.KNOWN_SHOWN + 5]:
        cmap.remove(entry.id)
    await cmap.round("wide", tree, [reachable.Surface("route", "api/new.go", "GET /new")], model)
    (shown,) = model.asked
    assert len(shown["known"]) == capabilities.KNOWN_SHOWN
    assert shown["known"][0]["id"] == near.id
    assert len(shown["removed"]) == capabilities.KNOWN_SHOWN


# ------------------------------------------------------------ nearest, whatever the length


async def test_nearest_finds_the_entry_in_a_long_text_as_surely_as_in_a_line(
    store: FolioStore, tmp_path: Path
) -> None:
    """A proposal can be a page. It names its job first; what follows is not read, so
    the entry it names scores as it does against that line alone."""
    cmap = await worded_map(store, tmp_path)
    line = "run a scheduled task each morning"
    padding = (
        "The proposal explains why people want this, what they tried before, and which"
        " questions remain open for the reviewers to answer soon. "
    )
    page = (line + ". " + padding * 40)[:4_000]
    short, long = cmap.nearest("many", line), cmap.nearest("many", page)
    assert short and long and long[0].entry.area == short[0].entry.area == "schedule"
    assert long[0].score == short[0].score
    assert cmap.nearest("many", padding * 30) == []
    titled = f"1. {line.capitalize()}\n\nSign in with a password first, then {line}."
    assert [n.entry.area for n in cmap.nearest("many", titled)] == ["schedule"]


def test_the_job_sentence_is_the_first_that_names_one_and_no_longer_than_a_job() -> None:
    sentence = capabilities._job_sentence
    assert sentence("1. Export all boards. Then share them.") == "Export all boards."
    assert sentence("  \n# Share a board\n\nwith someone") == "# Share a board"
    assert sentence("导出所有看板。然后分享") == "导出所有看板。"
    long = sentence("export every board " * 40)
    assert len(long) <= capabilities.JOB_LIMIT and long.endswith(("export", "every", "board"))
    assert len(sentence("看" * 400)) == capabilities.JOB_LIMIT
    assert sentence("1. 2. ...") == ""


#: Thirty everyday jobs of a notes app: a long text about anything holds words of many.
NOTES = [
    ("write a note", "notes"),
    ("open a note from the list", "notes"),
    ("search notes by word", "search"),
    ("tag a note", "notes"),
    ("pin a note to the top", "notes"),
    ("share a note with the team", "sharing"),
    ("export notes to a file", "export"),
    ("import notes from a file", "import"),
    ("set a reminder for a task", "tasks"),
    ("create a task from a note", "tasks"),
    ("assign a task to someone on the team", "tasks"),
    ("see every task of a project", "projects"),
    ("create a project", "projects"),
    ("archive a project", "projects"),
    ("invite people to the team", "team"),
    ("sign in with an email link", "account"),
    ("change the language of the app", "settings"),
    ("choose a dark or light theme", "settings"),
    ("sync notes across devices", "sync"),
    ("work offline and sync later", "sync"),
    ("attach an image to a note", "notes"),
    ("record audio in a note", "audio"),
    ("play back a recording", "audio"),
    ("print a note", "notes"),
    ("undo the last change", "editing"),
    ("see the history of a note", "history"),
    ("restore a deleted note", "trash"),
    ("schedule a daily summary by email", "email"),
    ("get a notification when someone comments", "notifications"),
    ("comment on a note", "comments"),
]
TRANSCRIBE = "transcribe a voice memo into text"
#: A page (160 words) about one job, that mentions two dozen others on its way.
TRANSCRIBE_PAGE = (
    "Transcribe voice memos into text. Today a person who records audio in a note has to play"
    " back the recording and type what was said by hand before they can search it, tag it or"
    " create a task from it. Add transcription: when a recording is saved, the app writes the"
    " text below it in the same note, in the language of the app, and keeps it in sync across"
    " devices. The person can open the note, read the text, change it, share it with the team"
    " and export it to a file like any other note. Works offline: the memo is transcribed later"
    " when the device is back online. The history of the note shows the change, and undo takes"
    " it back. A setting chooses whether this happens for every recording or only on request."
    " Success: most recordings get a transcript within a minute, and people search their notes"
    " by words they said, not only by words they typed."
)


def notes_map(store: FolioStore, tmp_path: Path) -> CapabilityMap:
    """The thirty everyday jobs, then the transcription job, as the person would add them."""
    tree = Tree(tmp_path / "notes", commit(tmp_path / "notes", {"README.md": "# Notes\n"}))
    cmap = CapabilityMap(store)
    for job, area in [*NOTES, (TRANSCRIBE, "dictation")]:
        cmap.add("notes", job, area, ["README.md"], tree)
    return cmap


def test_a_page_long_proposal_finds_the_job_it_names_among_everyday_words(
    store: FolioStore, tmp_path: Path
) -> None:
    """A page shares everyday words with most of a map. Read whole, a short entry it
    happens to hold in full scored as high as the job the page is about, and that job
    fell out of the first five."""
    cmap = notes_map(store, tmp_path)
    page = cmap.nearest("notes", TRANSCRIBE_PAGE)
    line = cmap.nearest("notes", TRANSCRIBE)
    assert [n.entry.job for n in page] == [n.entry.job for n in line] == [TRANSCRIBE]
    assert page[0].score == line[0].score < 1
    assert cmap.nearest("notes", "Turn a recorded voice memo into written text")[0].entry.job == (
        TRANSCRIBE
    )
    assert cmap.nearest("notes", "Bring back a note deleted by mistake")[0].entry.job == (
        "restore a deleted note"
    )


def test_a_new_job_that_mentions_jobs_on_the_map_in_passing_is_near_none_of_them(
    store: FolioStore, tmp_path: Path
) -> None:
    """What makes a job new are words no entry holds: they count against every entry,
    so a short entry the text holds in full is no match for that alone."""
    cmap = notes_map(store, tmp_path)
    for new in (
        "Let a person draw a sketch with a pen on a tablet and keep the drawing inside a note."
        " They can open the note, share it with the team, export it to a file, tag it and"
        " search it.",
        "Draw sketches inside notes. People attach an image to a note, open the note from the"
        " list, share it with the team, export it to a file, print it, tag it and search notes"
        " by word, and it works offline and syncs across devices.",
    ):
        assert cmap.nearest("notes", new) == [], new


def test_nearest_puts_the_closest_first_and_returns_at_most_the_limit(
    store: FolioStore, tmp_path: Path
) -> None:
    cmap = notes_map(store, tmp_path)
    text = "create a project task for the team"
    every = cmap.nearest("notes", text, limit=len(NOTES))
    assert len(every) > capabilities.NEAREST
    assert [n.score for n in every] == sorted((n.score for n in every), reverse=True)
    assert every[0].entry.job == "create a project" and every[0].score > every[1].score
    # the map lists by area: the closest is not the first of its list
    listed = [e.job for e in cmap.entries("notes") if e.job in {n.entry.job for n in every}]
    assert listed[0] != every[0].entry.job
    assert cmap.nearest("notes", text) == every[: capabilities.NEAREST]
    assert cmap.nearest("notes", text, limit=2) == every[:2]
    assert cmap.nearest("notes", text, limit=0) == []


def test_equal_scores_keep_the_entry_found_first_whatever_was_touched_since(
    store: FolioStore, tmp_path: Path
) -> None:
    """A check of a later revision touches entries; it must not reorder two that a text
    is equally near."""
    cmap = notes_map(store, tmp_path)
    text = "export and import notes to and from a file"
    first, second = cmap.nearest("notes", text)
    assert first.score == second.score
    assert first.entry.job == "export notes to a file"
    with cmap._lock:
        cmap._conn.execute(
            "UPDATE capabilities SET updated_ms = updated_ms + 60000 WHERE id = ?",
            (second.entry.id,),
        )
        cmap._conn.commit()
    assert [n.entry.job for n in cmap.nearest("notes", text)] == [
        "export notes to a file",
        "import notes from a file",
    ]


def test_equal_scores_keep_the_entry_added_first_whatever_its_area_or_its_time(
    store: FolioStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The map lists by area, and two entries added in one millisecond carry the same
    time, or a later one an earlier time once the clock stepped back: neither decides
    which of two equally near entries comes first. The one added first does."""
    tree = Tree(tmp_path / "t", commit(tmp_path / "t", {"README.md": "# T\n"}))
    cmap = CapabilityMap(store)
    clock = [5_000]
    monkeypatch.setattr(capabilities, "now_ms", lambda: clock[0])
    first = cmap.add("t", "export notes to a file", "zeta", ["README.md"], tree)
    clock[0] = 1_000  # the clock stepped back
    second = cmap.add("t", "import notes from a file", "alpha", ["README.md"], tree)
    for n in range(8):
        cmap.add("t", f"filler job number{n} words{n}", f"area{n}", ["README.md"], tree)
    assert first.created_ms > second.created_ms
    listed = [e.job for e in cmap.entries("t")]  # by area: alpha first, zeta last
    assert listed[0] == second.job and listed[-1] == first.job
    near = cmap.nearest("t", "export and import notes to and from a file")
    assert near[0].score == near[1].score
    assert [n.entry.job for n in near] == [first.job, second.job]


#: Job sentences of other languages with an abbreviation in them.
DE_DOTTED = "Notizen z.B. Einkaufslisten exportieren."  # i18n-allow: input vocabulary
DE_SPACED = "Notizen z. B. als PDF exportieren."  # i18n-allow: input vocabulary
DE_NEEDS_A_WORD = "Aufgaben bzw. Termine morgens planen."  # i18n-allow: input vocabulary
ES_SPACED = "Exportar notas, p. ej. a PDF."  # i18n-allow: input vocabulary
LONG_LAST_WORD = "Export an archive of the transcriptions."
#: A listed abbreviation of four letters, and the longest listed (six).
DE_FOUR_LETTERS = "Notizen inkl. Anhänge exportieren."  # i18n-allow: input vocabulary
SIX_LETTERS = "Export notes approx. Twice a day."
#: German writes a date or a rank as a number and a stop before the word it counts.
DE_ORDINAL = "Plane jeden 1. Montag ein Teamtreffen."  # i18n-allow: input vocabulary
DE_DATE = "Die Miete am 1. Tag des Monats überweisen."  # i18n-allow: input vocabulary
DE_MONTH = "Die Miete am 1. Okt. 2027 überweisen."  # i18n-allow: input vocabulary
EN_MONTH = "Remind me on Jan. 1 to pay the rent."
#: A day before a month, whatever comes before the day: a weekday and a comma, a
#: preposition that ranks nothing ("seit"); a month's short form after a day.
DE_WEEKDAY = "Am Freitag, 1. März die Miete überweisen."  # i18n-allow: input vocabulary
DE_SINCE = "Umsätze seit 1. Januar als CSV exportieren."  # i18n-allow: input vocabulary
DE_DAY_AND_MONTH = "Bis 15. Dez. Belege für die Steuer sammeln."  # i18n-allow: input vocabulary
#: A rank of three and of four digits after a rank word of five letters: "jeden 1000"
#: needs ten characters before the stop.
DE_HUNDREDTH = "Belohne jeden 100. Kunden mit einem Gutschein."  # i18n-allow: input vocabulary
DE_THOUSANDTH = "Belohne jeden 1000. Kunden mit einem Gutschein."  # i18n-allow: input vocabulary


@pytest.mark.parametrize(
    ("text", "sentence"),
    [
        (
            "Let a manager, e.g. the team lead, export notes to a file. Then share them.",
            "Let a manager, e.g. the team lead, export notes to a file.",
        ),
        ("Let people (i.e. anyone) export notes", "Let people (i.e. anyone) export notes"),
        (
            "Restore a deleted note etc. from the trash",
            "Restore a deleted note etc. from the trash",
        ),
        *((f"{one} Then share them.", one) for one in (DE_DOTTED, DE_SPACED, DE_NEEDS_A_WORD)),
        (f"{ES_SPACED} Then share them.", ES_SPACED),
        ("Export notes of the U.S. Office. Then share them.", "Export notes of the U.S. Office."),
        ("Mr. Smith exports notes. Then shares them.", "Mr. Smith exports notes."),
        ("Export notes! Then share them.", "Export notes!"),
        ("Export notes e.g.\nShare them.", "Export notes e.g."),
        ("Export notes in v2. Then share them.", "Export notes in v2."),
        ('Export the "notes". Then share them.', 'Export the "notes".'),
        ("Export every single note. Then share them.", "Export every single note."),
        (f"{LONG_LAST_WORD} Then share them.", LONG_LAST_WORD),
        *(
            (f"{one} Then share them.", one)
            for one in (
                DE_FOUR_LETTERS,
                SIX_LETTERS,
                DE_ORDINAL,
                DE_DATE,
                DE_MONTH,
                EN_MONTH,
                DE_WEEKDAY,
                DE_SINCE,
                DE_DAY_AND_MONTH,
                DE_HUNDREDTH,
                DE_THOUSANDTH,
            )
        ),
        # a number that counts nothing: after a word that names something, before a
        # function word, a year, a thousand
        ("Export notes in version 2. Share them.", "Export notes in version 2."),
        ("Export notes up to 10. Then share them.", "Export notes up to 10."),
        ("Export the notes of 2027. Share them.", "Export the notes of 2027."),
        ("Export up to 1,000. Notes stay.", "Export up to 1,000."),
        # English never writes a rank as a number and a stop: a number at the end of a
        # sentence ends it, whatever word comes before it or after it
        ("Set the page size to 50. Users can change it.", "Set the page size to 50."),
        ("Run the backup at 3. Send a report to the team.", "Run the backup at 3."),
        ("Export notes up to 10. Share them with the team.", "Export notes up to 10."),
        ("Limit each board to 50. Archive the rest.", "Limit each board to 50."),
        # nor does German after a word that ranks nothing ("um 8 Uhr", "bis 10")
        (
            "Sende die Übersicht um 8. Teams bekommen sie später.",  # i18n-allow: input vocabulary
            "Sende die Übersicht um 8.",  # i18n-allow: input vocabulary
        ),
        ("Notizen bis 10. Dann teilen.", "Notizen bis 10."),  # i18n-allow: input vocabulary
        # after a rank word, before a word that names nothing
        (
            "Zahle die Miete am 1. Und die Steuer am 15.",  # i18n-allow: input vocabulary
            "Zahle die Miete am 1.",  # i18n-allow: input vocabulary
        ),
        (
            "Zahle die Miete am 1. Dann die Steuer am 15.",  # i18n-allow: input vocabulary
            "Zahle die Miete am 1.",  # i18n-allow: input vocabulary
        ),
        # a rank's number is a word of its own: "AM4" and "A4" rank nothing
        ("List every board for socket AM4. Show its price.", "List every board for socket AM4."),
        ("Export notes as A4. Print them.", "Export notes as A4."),
        # a day is 1 to 31: "50. August" dates nothing
        ("Limit each board to 50. August reviews them.", "Limit each board to 50."),
        # a month's short form dates only beside a number: "Jan." here is a name
        ("Share a board with Jan. Export it as a PDF later.", "Share a board with Jan."),
        # a number with no word before it in its sentence numbers a list
        ("2. Export notes to a file. Then share them.", "Export notes to a file."),
        ("## 2. Export notes. Then share them.", "Export notes."),
        ("# To do\n1. Export notes to a file. Then share them.", "Export notes to a file."),
        (
            "# Für jeden\n1. Notizen exportieren. Dann teilen.",  # i18n-allow: input vocabulary
            "Notizen exportieren.",  # i18n-allow: input vocabulary
        ),
    ],
)
def test_the_job_sentence_runs_on_past_an_abbreviation(text: str, sentence: str) -> None:
    """A stop ends a sentence unless the next word starts with a small letter, the word
    before the stop is an abbreviation (one letter, letters with stops between them, or a
    word that always needs one after it), or the number before it counts the word after
    it. A line break always ends one. Cut at "e.g.", the job of a manager exporting notes
    read "Let a manager, e.g." and was near no entry; cut at "1.", "Plane jeden 1. Montag
    ein Teamtreffen" read "Plane jeden 1." and was near none either. Run on past "to 50.",
    a job took in the next sentence and the entries that sentence mentions."""
    assert capabilities._job_sentence(text) == sentence


def test_a_first_sentence_that_ends_in_a_number_keeps_the_next_one_out(
    store: FolioStore, tmp_path: Path
) -> None:
    """The sentence after the one that names the job mentions other entries in passing.
    Read with it, each of these texts found one of those first."""
    cmap = notes_map(store, tmp_path)
    for text, job in (
        (
            "Export notes in batches of 10. Users can then share each batch with the team.",
            "export notes to a file",
        ),
        (
            "Keep the history of a note for 30. People can restore a deleted note.",
            "see the history of a note",
        ),
        (
            "Print every note in groups of 5. People invited to the team can comment.",
            "print a note",
        ),
        ("Pin up to 3. Pinned notes sync across devices.", "pin a note to the top"),
        ("Share a note with Jan. Export it to a file later.", "share a note with the team"),
    ):
        assert cmap.nearest("notes", text)[0].entry.job == job, text


def test_a_job_with_an_abbreviation_in_it_finds_its_entry(
    store: FolioStore, tmp_path: Path
) -> None:
    cmap = notes_map(store, tmp_path)
    for text, job in (
        ("Let a manager, e.g. the team lead, export notes to a file", "export notes to a file"),
        ("Turn a recorded memo, e.g. a voice note, into written text", TRANSCRIBE),
        ("Turn a recorded memo, z. B. a voice note, into written text", TRANSCRIBE),
        ("On Jan. 1, export notes to a file", "export notes to a file"),
    ):
        assert cmap.nearest("notes", text)[0].entry.job == job, text


#: The jobs of a German calendar and accounts app (input vocabulary).
GERMAN = [
    ("Ein Teamtreffen für jeden Montag planen", "Kalender"),  # i18n-allow: input vocabulary
    ("Die Miete jeden Monat überweisen", "Zahlungen"),  # i18n-allow: input vocabulary
    ("Notizen als PDF exportieren", "Notizen"),  # i18n-allow: input vocabulary
    ("Eine Notiz mit dem Team teilen", "Teilen"),  # i18n-allow: input vocabulary
    ("Erinnerungen für Geburtstage anlegen", "Kalender"),  # i18n-allow: input vocabulary
    ("Aufgaben nach Fälligkeit sortieren", "Aufgaben"),  # i18n-allow: input vocabulary
    ("Belege für die Steuer sammeln", "Zahlungen"),  # i18n-allow: input vocabulary
    ("Kontakte importieren", "Kontakte"),  # i18n-allow: input vocabulary
]


def test_a_job_with_a_date_in_it_finds_its_entry(store: FolioStore, tmp_path: Path) -> None:
    """Cut at the stop of "1.", a German job with a day or a rank in it named none."""
    tree = Tree(tmp_path / "de", commit(tmp_path / "de", {"README.md": "# Kalender\n"}))
    cmap = CapabilityMap(store)
    for job, area in GERMAN:
        cmap.add("de", job, area, ["README.md"], tree)
    for text, job in (
        (DE_ORDINAL, GERMAN[0][0]),
        (DE_DATE, GERMAN[1][0]),
        (DE_MONTH, GERMAN[1][0]),
    ):
        found = cmap.nearest("de", text)
        assert found and found[0].entry.job == job and found[0].score > 0.5, (text, found)
    # a day before a month after a weekday, after "seit", a month's short form after a day
    for text, job in (
        (DE_WEEKDAY, GERMAN[1][0]),
        ("Die Miete seit 1. Januar jeden Monat überweisen", GERMAN[1][0]),  # i18n-allow
        (DE_DAY_AND_MONTH, GERMAN[6][0]),
    ):
        found = cmap.nearest("de", text)
        assert found and found[0].entry.job == job and found[0].score > 0.4, (text, found)


#: A title before a name never ends a sentence, in each language Folio speaks.
EN_TITLE = "Let Prof. Smith export notes to a file."
DE_TITLE = "Erinnere Fr. Schmidt an die Zahlung der Rechnung."  # i18n-allow: input vocabulary
ES_TITLE = "Recordar al Sr. García el pago de la factura."  # i18n-allow: input vocabulary
PT_TITLE = "Lembrar a Sra. Silva do pagamento."  # i18n-allow: input vocabulary
#: The German forms of address are written with a capital anywhere: no sentence starts.
DE_ADDRESS = "Exportieren Sie z. B. Ihre Notizen."  # i18n-allow: input vocabulary
#: A word joined to more by a hyphen is not the function word it starts with.
DE_JOINED = "Notizen z. B. In-App-Käufe zeigen."  # i18n-allow: input vocabulary
#: A rank of five and of six digits after a rank word of five letters: "jeden 100000"
#: takes the whole window of twelve characters.
DE_RANK_FIVE = "Belohne jeden 10000. Kunden mit einem Gutschein."  # i18n-allow: input vocabulary
DE_RANK_SIX = "Belohne jeden 100000. Kunden mit einem Gutschein."  # i18n-allow: input vocabulary


@pytest.mark.parametrize(
    ("text", "sentence"),
    [
        # a title before a name never ends a sentence, nor does an abbreviation that
        # always has a word after it
        *((f"{one} Then share them.", one) for one in (EN_TITLE, DE_TITLE, ES_TITLE, PT_TITLE)),
        (
            "Ask Dr. Jones and Ms. Lee to review the notes. Then share them.",
            "Ask Dr. Jones and Ms. Lee to review the notes.",
        ),
        ("Wait ca. 5 minutes, then retry. Share the log.", "Wait ca. 5 minutes, then retry."),
        ("Ca. 5 Minuten warten. Dann teilen.", "Ca. 5 Minuten warten."),  # i18n-allow
        ("Read the notes, e.g. The Times. Then share.", "Read the notes, e.g. The Times."),
        # ... only as they are written: a unit in small letters, an acronym in capitals
        (
            "Show a warning when a sync takes longer than 500 ms. Export the notes to a file.",
            "Show a warning when a sync takes longer than 500 ms.",
        ),
        ("Back up the vault after 1 hr. Then share the log.", "Back up the vault after 1 hr."),
        (
            "Trust a custom root CA. Then sync notes between devices.",
            "Trust a custom root CA.",
        ),
        ("Sync every note in MS. Export them.", "Sync every note in MS."),
        # letters with stops after a number are its unit or its time
        (
            "Back up the vault every night at 3 a.m. Then share the log with the team.",
            "Back up the vault every night at 3 a.m.",
        ),
        (
            "Back up the vault every night at 3 a.m. Export the log.",
            "Back up the vault every night at 3 a.m.",
        ),
        (
            "Enviar el informe a las 8 a.m. Luego compartirlo.",  # i18n-allow: input vocabulary
            "Enviar el informe a las 8 a.m.",  # i18n-allow: input vocabulary
        ),
        # one letter or letters with stops before a function word with a capital
        ("Plan B. Then export notes to a file.", "Plan B."),
        ("Open an office in the U.S. Then hire people.", "Open an office in the U.S."),
        ("Use option A. In the next step, export notes.", "Use option A."),
        ("Use option A. It exports the notes.", "Use option A."),
        # ... and before any other word: an initial, an abbreviation of the words after it
        ("Ask J. R. Smith to export notes. Then share them.", "Ask J. R. Smith to export notes."),
        ("Listen to the U.S. AM stations. Then share.", "Listen to the U.S. AM stations."),
        (f"{DE_ADDRESS} Dann teilen.", DE_ADDRESS),  # i18n-allow: input vocabulary
        (f"{DE_JOINED} Dann teilen.", DE_JOINED),  # i18n-allow: input vocabulary
        # an exclamation or a question mark ends a sentence after one letter too
        ("Share a board with team A! Export it as a PDF later.", "Share a board with team A!"),
        ("Is there a plan B? Export notes to a file.", "Is there a plan B?"),
        # a number before a bracket or a quote ends its sentence
        (
            "Export notes in batches of 10. (Users can then share each batch with the team.)",
            "Export notes in batches of 10.",
        ),
        ('Limit each board to 50. "Archive" the rest.', "Limit each board to 50."),
        # a day is a number of its own from 1 to 31: not the end of 2027, 45 or v2
        ("Export the notes of 2027. August reviews them.", "Export the notes of 2027."),
        ("Limit each board to 45. August reviews them.", "Limit each board to 45."),
        ("Export notes in v2. März bringt mehr.", "Export notes in v2."),  # i18n-allow
        # a file name is no abbreviation: no stop just before the letters, single ones
        ("Compile main.c. Export the binary.", "Compile main.c."),
        ("Compile main.c. Then share the notes with the team.", "Compile main.c."),
        ("Save the notes as notes.md. Export the rest.", "Save the notes as notes.md."),
        # a rank word of five letters with a number of five and of six digits
        *((f"{one} Dann teilen.", one) for one in (DE_RANK_FIVE, DE_RANK_SIX)),  # i18n-allow
    ],
)
def test_a_stop_is_read_by_the_word_before_it_and_what_follows(text: str, sentence: str) -> None:
    """A title or an abbreviation that always has a word after it never ends a sentence;
    one letter, letters with stops, a month's short form and a number may, and what
    follows tells; any other word ends one. Read by one list of abbreviations, "Let Prof."
    was a sentence and named no job, and "500 ms.", "root CA." and "3 a.m." ran on into
    the next sentence and the entries it mentions."""
    assert capabilities._job_sentence(text) == sentence


@pytest.mark.parametrize(
    ("text", "sentence"),
    [
        # one letter or letters with stops before a word with a capital that is no
        # function word: an initial, as far as the reader can tell
        ("Plan B. Export notes to a file.", "Plan B. Export notes to a file."),
        ("Plan B. Export notes.", "Plan B. Export notes."),
        (
            "Open an office in the U.S. Export the notes.",
            "Open an office in the U.S. Export the notes.",
        ),
        # ... or before an initial
        ("Use plan B. A. Smith exports notes.", "Use plan B. A. Smith exports notes."),
        # ... and before a name that starts with a function word: a sentence starts
        ("Ask J. De Souza to export notes.", "Ask J."),
        # a title at the end of a sentence: a street, a suffix, a day
        ("Ship to 5 Main St. Then send an invoice.", "Ship to 5 Main St. Then send an invoice."),
        (
            "Export the notes of John Smith Sr. Then share them.",
            "Export the notes of John Smith Sr. Then share them.",
        ),
        ("Einen Termin am Fr. Dann teilen.", "Einen Termin am Fr. Dann teilen."),  # i18n-allow
        # a number up to 31 before a German month, a rank past the window
        (
            "Limit each board to 20. August reviews them.",
            "Limit each board to 20. August reviews them.",
        ),
        (
            "Belohne jeden 1000000. Kunden mit einem Gutschein.",  # i18n-allow: input vocabulary
            "Belohne jeden 1000000.",
        ),
        # the word a rank ranks is letters: one that starts with a digit ends it
        ("Wechsle am 1. 100er Scheine. Dann teilen.", "Wechsle am 1."),  # i18n-allow
    ],
)
def test_the_readings_that_stay_wrong_are_the_documented_ones(text: str, sentence: str) -> None:
    """docs/folio.md lists what the sentence reader still reads wrong; a change to one of
    these readings is a decision, made in the docs too."""
    assert capabilities._job_sentence(text) == sentence


def test_a_job_with_a_title_a_unit_or_an_acronym_in_it_finds_its_entry(
    store: FolioStore, tmp_path: Path
) -> None:
    """Cut at "Prof." and "Fr.", a job named no entry; run on past "500 ms.", "root CA."
    and "3 a.m.", it took in the jobs the next sentence mentions."""
    tree = Tree(tmp_path / "t", commit(tmp_path / "t", {"README.md": "# Notes\n"}))
    cmap = CapabilityMap(store)
    extra = [
        ("trust a custom certificate", "security"),
        ("warn when a sync is slow", "sync"),
        ("back up the vault every night", "backup"),
    ]
    for job, area in [*NOTES, *extra]:
        cmap.add("notes", job, area, ["README.md"], tree)
    for text, job in (
        (EN_TITLE, "export notes to a file"),
        ("Trust a custom root CA. Then sync notes between devices.", extra[0][0]),
        (
            "Show a warning when a sync takes longer than 500 ms. Export the notes to a file.",
            extra[1][0],
        ),
        (
            "Back up the vault every night at 3 a.m. Then share the log with the team.",
            extra[2][0],
        ),
    ):
        found = cmap.nearest("notes", text)
        assert found and found[0].entry.job == job, (text, found)
    for job, area in [*GERMAN, ("An eine Zahlung erinnern", "Zahlungen")]:  # i18n-allow
        cmap.add("de", job, area, ["README.md"], tree)
    found = cmap.nearest("de", DE_TITLE)
    assert found and found[0].entry.job == "An eine Zahlung erinnern", found  # i18n-allow


#: The word lists of the sentence reader, each language's as it stands: a test below
#: reads a sentence that each word decides, so dropping one turns it red, and
#: :func:`test_the_word_lists_of_the_sentence_reader_are_these` makes adding one a
#: decision too, made in docs/folio.md as well.
FUNCTION_WORDS = {
    "en": (
        "about above after again all also and any are because been before being below"
        " between both but can could did does doing down during each every few for from"
        " further get gets got had has have having her here hers him his how into its"
        " itself just let lets more most not now off once one ones only other our ours out"
        " over own same she should some such than that the their theirs them then there"
        " these they this those through too under until upon very via was were what when"
        " where which while who whom why will with would you your yours"
    ).split(),
    "de": (  # i18n-allow: input vocabulary
        "alle allem allen aller alles als auch auf aus bei bin bis"  # i18n-allow
        " bist dann das dass dem den der des die dir doch durch ein eine"  # i18n-allow
        " einem einen einer eines für hat hatte habe haben ihm ihn"  # i18n-allow
        " ihr ihre im ist jede jedem jeden jeder jedes kann können"  # i18n-allow
        " man mit nach nicht noch nur oder sein seine sich sie sind"  # i18n-allow
        " über um und uns unter vom von vor war was wenn wer wie wir"  # i18n-allow
        " wird werden zum zur"  # i18n-allow
    ).split(),
    "es": (  # i18n-allow: input vocabulary
        "algo con cada como cual cuando del donde el ella ellos esa ese eso esta"  # i18n-allow
        " este esto está están las les los más mis muy nos para pero por que qué"  # i18n-allow
        " sin sobre son sus toda todas todo todos una unas uno unos"  # i18n-allow
    ).split(),
    "pt": (  # i18n-allow: input vocabulary
        "aos com como das dos ela ele eles essa esse isso esta este está estão"  # i18n-allow
        " lhe mais mas meu minha nas não onde para pela pelo por que quando seu"  # i18n-allow
        " seus sua suas são sem sobre toda todas todo todos uma umas uns"  # i18n-allow
    ).split(),
}
#: Function words of one and two letters, which only start a sentence.
SHORT_STARTERS = {
    "en": "a an as at be by do he if in is it my no of on or so to up we".split(),
    "de": "am da du er es im ob um wo zu".split(),  # i18n-allow: input vocabulary
    "es": "a al de e el en la lo me mi o se si su tu u un y ya".split(),  # i18n-allow
    "pt": "a ao à da do e é em eu na o os um".split(),  # i18n-allow: input vocabulary
}
#: The German forms of address, written with a capital anywhere.
ADDRESS = ["sie", "ihr", "ihre"]  # i18n-allow: input vocabulary
TITLES = "dr dra fr hr hrn mr mrs ms mx prof profa sr sra srta st".split()
NEEDS_A_WORD = {
    "en": "approx cf e.g esp i.e incl vs".split(),
    "de": "bspw bzw ca d.h evtl ggf inkl nr sog vgl z.b zzgl".split(),  # i18n-allow
    "es, pt": "aprox ej p.ej ex p.ex".split(),  # i18n-allow: input vocabulary
}
MONTH_SHORT = {
    "en": "jan feb mar apr jun jul aug sep sept oct nov dec".split(),
    "de, es, pt": "mär mrz okt dez ene abr dic fev".split(),  # i18n-allow: input vocabulary
}
MONTHS = (  # i18n-allow: input vocabulary
    "januar jänner februar märz april mai juni juli august september"  # i18n-allow
    " oktober november dezember jan feb mär mrz apr jun jul aug sep sept okt"  # i18n-allow
    " nov dez"
).split()
RANK_WORDS = (  # i18n-allow: input vocabulary
    "der die das den dem des am im vom zum zur beim ins"  # i18n-allow
    " jede jeden jedem jeder jedes"  # i18n-allow
).split()


def test_the_word_lists_of_the_sentence_reader_are_these() -> None:
    def every(lists: dict[str, list[str]]) -> frozenset[str]:
        return frozenset(word for words in lists.values() for word in words)

    assert capabilities._FUNCTION_WORDS == every(FUNCTION_WORDS)
    assert capabilities._STARTERS == (every(FUNCTION_WORDS) - set(ADDRESS)) | every(SHORT_STARTERS)
    assert set(ADDRESS) <= capabilities._FUNCTION_WORDS
    assert capabilities._TITLES == frozenset(TITLES)
    assert capabilities._NEEDS_A_WORD == every(NEEDS_A_WORD)
    assert capabilities._MONTH_SHORT == every(MONTH_SHORT)
    assert capabilities._MONTHS == frozenset(MONTHS)
    assert capabilities._RANK_WORDS == frozenset(RANK_WORDS)


def _misread(cases: list[tuple[str, str]]) -> dict[str, str]:
    """The texts of ``cases`` whose job sentence is not the one given, and what it is."""
    found = {text: capabilities._job_sentence(text) for text, _ in cases}
    return {text: found[text] for text, sentence in cases if found[text] != sentence}


def _capital(word: str) -> str:
    return word[0].upper() + word[1:]


@pytest.mark.parametrize("language", sorted(SHORT_STARTERS))
def test_every_function_word_with_a_capital_starts_a_sentence(language: str) -> None:
    """After one letter and its stop, each function word of the language with a capital
    starts a sentence ("Plan B. Then"); in capitals it is no such word ("U.S. AM"), and
    one letter with a stop after it is an initial ("J. A. Smith")."""
    words = [w for w in FUNCTION_WORDS[language] if w not in ADDRESS]
    cases = []
    for word in [*words, *SHORT_STARTERS[language]]:
        cases.append((f"Use plan B. {_capital(word)} notes stay.", "Use plan B."))
        if len(word) > 1:
            upper = f"Use plan B. {word.upper()} notes stay."
            cases.append((upper, upper))
        else:
            cases.append((f"Ask J. {word.upper()}. Smith to export notes.",) * 2)
    assert _misread(cases) == {}


def test_a_word_written_with_a_capital_anywhere_starts_no_sentence() -> None:
    """The German forms of address, each of them, and English "I"."""
    cases = []
    for word in map(_capital, ADDRESS):
        one = f"Exportieren z. B. {word} Notizen."  # i18n-allow: input vocabulary
        cases.append((f"{one} Dann teilen.", one))  # i18n-allow: input vocabulary
    cases.append(("Use plan B. I export the notes. Then share.", "Use plan B. I export the notes."))
    assert _misread(cases) == {}


def test_every_title_runs_on_only_as_a_title_is_written() -> None:
    cases = []
    for title in TITLES:
        cases.append(
            (
                f"Ask {_capital(title)}. Smith to export notes. Then share them.",
                f"Ask {_capital(title)}. Smith to export notes.",
            )
        )
        for form in (title, title.upper()):  # a unit, an acronym
            cases.append((f"Ask {form}. Smith to export notes.", f"Ask {form}."))
    assert _misread(cases) == {}


@pytest.mark.parametrize("language", sorted(NEEDS_A_WORD))
def test_every_abbreviation_that_needs_a_word_runs_on_but_in_capitals(language: str) -> None:
    """Before a word that starts a sentence, so letters with stops between them ("e.g.")
    are read by the list and not as an initial."""
    cases = []
    for word in NEEDS_A_WORD[language]:
        for form in (word, _capital(word)):
            cases.append(
                (
                    f"Export notes {form}. The boards stay. Then share.",
                    f"Export notes {form}. The boards stay.",
                )
            )
        upper = word.upper()
        cases.append((f"Export notes {upper}. The boards stay.", f"Export notes {upper}."))
    assert _misread(cases) == {}


@pytest.mark.parametrize("language", sorted(MONTH_SHORT))
def test_every_short_month_runs_on_only_beside_a_number(language: str) -> None:
    cases = []
    for month in map(_capital, MONTH_SHORT[language]):
        cases.append(
            (
                f"Remind me on {month}. 1 to pay the rent. Then share.",
                f"Remind me on {month}. 1 to pay the rent.",
            )
        )
        cases.append(
            (f"Share a board with {month}. Export it later.", f"Share a board with {month}.")
        )
    assert _misread(cases) == {}


def test_every_german_month_is_dated_by_the_day_before_it() -> None:
    cases = []
    for month in map(_capital, MONTHS):
        one = f"Die Miete seit 1. {month} überweisen."  # i18n-allow: input vocabulary
        cases.append((f"{one} Dann teilen.", one))  # i18n-allow: input vocabulary
    assert _misread(cases) == {}


def test_every_rank_word_ranks_the_word_after_its_number_in_any_case() -> None:
    cases = []
    for word in RANK_WORDS:
        for form in (f"Plane {word}", _capital(word)):  # i18n-allow: input vocabulary
            one = f"{form} 1. Montag ein Treffen."  # i18n-allow: input vocabulary
            cases.append((f"{one} Dann teilen.", one))  # i18n-allow: input vocabulary
    assert _misread(cases) == {}


def test_a_day_is_a_number_from_1_to_31() -> None:
    def text(day: str) -> str:
        return f"Am Freitag, {day}. März die Miete überweisen."  # i18n-allow

    days = [str(n) for n in range(1, 32)] + [f"0{n}" for n in range(1, 10)]
    cases = [(f"{text(day)} Dann teilen.", text(day)) for day in days]  # i18n-allow
    for number in ("0", "00", "32", "39", "40", "99", "100", "131", "1,1", "1.1", "v1"):
        cases.append((text(number), f"Am Freitag, {number}."))  # i18n-allow
    assert _misread(cases) == {}


@pytest.mark.parametrize(
    ("text", "sentence"),
    [
        # a mark ends a sentence before a space, not before a letter ("main.c"): ".NET"
        ("Build the .NET app. Then share the notes.", "Build the .NET app."),
        # ... after the quotes and brackets it closes, as each language writes them
        *(
            (f"Rename the tab to {pair[0]}Archive.{pair[1]} Then share.",)
            + (f"Rename the tab to {pair[0]}Archive.{pair[1]}",)
            for pair in ("()", "[]", '""', "''", "‘’", "“”", "„“", "«»", "»«")
        ),
        ('Rename the tab to "Archive." Then share.', 'Rename the tab to "Archive."'),
        ("Rename the tab (Archive.) Then share.", "Rename the tab (Archive.)"),
        (
            "Benenne den Tab »Archiv.« Dann teilen.",  # i18n-allow: input vocabulary
            "Benenne den Tab »Archiv.«",  # i18n-allow: input vocabulary
        ),
        ("Rename the tab to (Archive?) Then share.", "Rename the tab to (Archive?)"),
        ("Rename the tab to (Archive!) Then share.", "Rename the tab to (Archive!)"),
        ('Ask for "Mr." Smith to export notes.', 'Ask for "Mr." Smith to export notes.'),
        # the marks of Chinese and Japanese end a sentence before any letter
        *((f"导出笔记{mark}then share", f"导出笔记{mark}") for mark in "。！？"),
        # "!" and "?" before a small letter go on, as a stop does
        ("Add a Yahoo! account to sync notes. Then share.", "Add a Yahoo! account to sync notes."),
        ("Open the What? menu to share notes. Then export.", "Open the What? menu to share notes."),
        # the word before a stop starts after any character that is no letter, digit or stop
        ("Ask (Mr. Smith) to export notes. Then share them.", "Ask (Mr. Smith) to export notes."),
        # the examples docs/folio.md gives of each list, before a word that starts a
        # sentence where the list decides
        ("Ask Mrs. Lee to export notes. Then share them.", "Ask Mrs. Lee to export notes."),
        (
            "Erinnere Hr. Weber an die Zahlung. Dann teilen.",  # i18n-allow: input vocabulary
            "Erinnere Hr. Weber an die Zahlung.",  # i18n-allow: input vocabulary
        ),
        (
            "Compare notes vs. The boards in a table. Then share.",
            "Compare notes vs. The boards in a table.",
        ),
        (
            "Notizen z.B. Die Belege exportieren. Dann teilen.",  # i18n-allow: input vocabulary
            "Notizen z.B. Die Belege exportieren.",  # i18n-allow: input vocabulary
        ),
        (
            "Notizen vgl. Die Belege exportieren. Dann teilen.",  # i18n-allow: input vocabulary
            "Notizen vgl. Die Belege exportieren.",  # i18n-allow: input vocabulary
        ),
        (
            "Exportar notas, p. ex. O PDF de cada uma. Depois partilhar.",  # i18n-allow
            "Exportar notas, p. ex. O PDF de cada uma.",  # i18n-allow: input vocabulary
        ),
        ("Notizen, Aufgaben usw. Dann teilen.", "Notizen, Aufgaben usw."),  # i18n-allow
        ("Open an office in the U.S. In 2020 hire people.", "Open an office in the U.S."),
        (
            "Am Freitag, 1. Mai die Miete überweisen. Dann teilen.",  # i18n-allow
            "Am Freitag, 1. Mai die Miete überweisen.",  # i18n-allow: input vocabulary
        ),
        ("Set the factor to 1,15. August reviews it.", "Set the factor to 1,15."),
        # ... and holds as many letters with stops between them as there are
        (
            "Export notes of the U.S.A. Office. Then share them.",
            "Export notes of the U.S.A. Office.",
        ),
        # ... and ends in letters: a number of one digit is a number, not one letter, and
        # only letters have stops between them
        ("Limit each board to 5. Archive the rest.", "Limit each board to 5."),
        ("Read section 3.a. Export the notes.", "Read section 3.a."),
        # a number makes letters its unit only just before them, a space or more between
        ("Pay 50 to J. Smith each month.", "Pay 50 to J. Smith each month."),
        ("Back up the vault at 3  a.m. Export the log.", "Back up the vault at 3 a.m."),
        # a digit, "_" or a hyphen joins a word to more: no function word
        ("Use plan B. In2Go exports the notes.",) * 2,
        ("Use plan B. In_Go exports the notes.",) * 2,
        ("Use plan B. In-Go exports the notes.",) * 2,
        # a rank word starts its sentence written with a capital too, and is a word of
        # its own: the window cuts "Team" to "am"
        ("Am 3. Tag die Miete überweisen.", "Am 3. Tag die Miete überweisen."),  # i18n-allow
        (
            "Belohne das Team 123456789. Kunden staunen.",  # i18n-allow: input vocabulary
            "Belohne das Team 123456789.",  # i18n-allow: input vocabulary
        ),
        # a day dates the month just after it, a space or more between them; a day
        # further back dates nothing ("Jan" is a name)
        (
            "Bis 15.  Dez. Belege sammeln. Dann teilen.",  # i18n-allow: input vocabulary
            "Bis 15. Dez. Belege sammeln.",  # i18n-allow: input vocabulary
        ),
        (
            "Treffen am 3. Tag mit Jan. Dann teilen.",  # i18n-allow: input vocabulary
            "Treffen am 3. Tag mit Jan.",  # i18n-allow: input vocabulary
        ),
        # the word after a stop is read whole, the longest function word too
        ("Use plan B. There the notes are exported.", "Use plan B."),
        ("Use plan B. Further notes stay.", "Use plan B."),
        # one letter after a stop is a function word only as a word of its own
        (
            "Archive a project under plan B. A teammate can then share each note.",
            "Archive a project under plan B.",
        ),
        ("Use plan B. Y luego exportar las notas.", "Use plan B."),  # i18n-allow
        ("Ask J. A. Smith to export notes. Then share them.", "Ask J. A. Smith to export notes."),
        ("Ask Mr. A. Smith to export notes.", "Ask Mr. A. Smith to export notes."),
        ("Export notes as in plan B. A4 paper prints them.",) * 2,
        # ... while one of two letters with a stop after it is a sentence
        ("Pick option A. No. Pick option B.", "Pick option A."),
        # a stop before no word, a number or a bracket, is no start of a sentence
        ("Use plan B. 2 boards stay. Then share.", "Use plan B. 2 boards stay."),
        ("Use plan B. (The default.) Then share.", "Use plan B. (The default.)"),
        # a stop closes every quote and bracket after it, two of them too
        (
            'Rename the tab (to "Archive.") Then share the notes.',
            'Rename the tab (to "Archive.")',
        ),
        (
            "Benenne den Tab (»Archiv.«) Dann teilen.",  # i18n-allow: input vocabulary
            "Benenne den Tab (»Archiv.«)",  # i18n-allow: input vocabulary
        ),
        # a rank word and its number, a space or more between them, the number just
        # before the stop
        (
            "Plane jeden  1. Montag ein Treffen. Dann teilen.",  # i18n-allow: input vocabulary
            "Plane jeden 1. Montag ein Treffen.",  # i18n-allow: input vocabulary
        ),
        ("Rabatt am 1 Tag 50%. Kunden staunen.", "Rabatt am 1 Tag 50%."),  # i18n-allow
        ("Zahle am 1 Tag (5). Kunden staunen.", "Zahle am 1 Tag (5)."),  # i18n-allow
    ],
)
def test_each_part_of_a_stop_rule_decides_a_reading(text: str, sentence: str) -> None:
    """Every condition of the rules of a stop, each class and anchor of their patterns,
    has a reading that turns when it does: a condition no reading needs is not a rule."""
    assert capabilities._job_sentence(text) == sentence


def test_a_function_word_of_one_letter_keeps_the_next_sentence_out(
    store: FolioStore, tmp_path: Path
) -> None:
    """Run on past "plan B.", the job took in the next sentence and the entry it names."""
    cmap = notes_map(store, tmp_path)
    text = "Archive a project under plan B. A teammate can then share each note with the team."
    assert cmap.nearest("notes", text)[0].entry.job == "archive a project"


@pytest.mark.parametrize(
    ("text", "sentence"),
    [
        # the short forms of months that are words a sentence ends with, before a number:
        # "may", "set", "out", "ago" and "mai"
        (
            "Export as many notes as you may. 2 boards stay. Then share.",
            "Export as many notes as you may.",
        ),
        ("The timer is set. 2 teams wait. Then share.", "The timer is set."),
        ("Send the boards out. 2 teams wait. Then share.", "Send the boards out."),
        (
            "The notes were shared long ago. 2 teams wait. Then share.",
            "The notes were shared long ago.",
        ),
        (
            "Die Miete seit 1. Mai. Dann teilen.",  # i18n-allow: input vocabulary
            "Die Miete seit 1. Mai.",  # i18n-allow: input vocabulary
        ),
        # the abbreviations that often end one, before a word that starts one
        ("Export notes, boards etc. Then share them.", "Export notes, boards etc."),
        ("Notizen, Aufgaben usw. Dann teilen.", "Notizen, Aufgaben usw."),  # i18n-allow
    ],
)
def test_a_word_its_list_leaves_out_ends_its_sentence(text: str, sentence: str) -> None:
    """The words the lists leave out on purpose, the short months that are words ("may",
    "set", "out", "ago", "mai") and the abbreviations that often end a sentence ("etc.",
    "usw."), end one where a listed word runs on: each has a reading that turns when it is
    listed."""
    assert capabilities._job_sentence(text) == sentence


#: Pieces that, repeated, are one sentence however long: every stop in them is read by
#: one rule of a stop and ends nothing.
ONE_SENTENCE = [
    "Mr. Smith ",  # a title
    "Aufgaben bzw. Termine ",  # i18n-allow: an abbreviation that has a word after it
    "U.S. Office ",  # letters with stops between them
    "z. B. Notizen ",  # one letter, twice
    "J. A. Smith ",  # an initial that is a function word too
    "jeden 1. Montag ",  # i18n-allow: a rank
    "seit 1. Mai ",  # i18n-allow: a day before a month
    "15. Dez. Belege ",  # i18n-allow: a month's short form after a day and its stop
    "Jan. 1 ",  # a month's short form before a number
    "Yahoo! account ",  # an exclamation mark before a small letter
]


#: Methods of ``str`` that read only the range given after their first argument.
_RANGED = frozenset({"count", "find", "index", "rfind", "rindex", "startswith", "endswith"})


class _Reading:
    """Counts the characters the sentence reader reads of a text, the same on any machine
    and under any load, and fails on a read it cannot count. The text is a :class:`_Text`,
    no ``str``: a slice counts what it copies, a method of ``str`` all of the text or the
    range it is given, and a pattern the span it may scan, one of ``capabilities`` or one
    built where it is used through ``capabilities.re``. A pattern from anywhere else,
    ``str(text)`` or ``"".join(text)`` raises: no read goes uncounted."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.chars = 0
        monkeypatch.setattr(capabilities, "re", _CountedRe(self))
        for name, value in list(vars(capabilities).items()):
            if isinstance(value, re.Pattern):
                monkeypatch.setattr(capabilities, name, _CountedPattern(value, self))

    def of(self, text: str) -> int:
        """The characters read to find the job sentence of ``text``."""
        self.chars = 0
        capabilities._job_sentence(_Text(text, self))  # type: ignore[arg-type]
        return self.chars


class _Text:
    """A text the reader reads only through what counts (:class:`_Reading`). What it
    gives back as a text is a :class:`_Text` too; the pieces of a ``split`` are ``str``,
    as the job sentence joins them, and cost the whole text."""

    __slots__ = ("reading", "value")

    def __init__(self, value: str, reading: _Reading) -> None:
        self.value, self.reading = value, reading

    def __len__(self) -> int:
        return len(self.value)

    def __getitem__(self, key: int | slice) -> _Text:
        piece = self.value[key]
        self.reading.chars += len(piece)
        return _Text(piece, self.reading)

    def __iter__(self) -> Iterator[_Text]:
        return (self[at] for at in range(len(self.value)))

    def __contains__(self, part: object) -> bool:
        return bool(self._call("__contains__", part))

    def __eq__(self, other: object) -> bool:
        return bool(self._call("__eq__", other))

    def __hash__(self) -> int:
        return int(self._call("__hash__"))

    def __add__(self, other: object) -> Any:
        return self._call("__add__", other)

    def __radd__(self, other: str) -> _Text:
        self.reading.chars += len(self.value)
        return _Text(other + self.value, self.reading)

    def __str__(self) -> str:
        raise TypeError("the sentence reader takes no copy of the whole text")

    def __repr__(self) -> str:
        return f"<a text of {len(self.value)} characters>"

    def __getattr__(self, name: str) -> Callable[..., Any]:
        getattr(str, name)  # AttributeError for anything that is no method of str
        return lambda *args, **kwargs: self._call(name, *args, **kwargs)

    def _call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        plain = [arg.value if isinstance(arg, _Text) else arg for arg in args]
        found = getattr(str, name)(self.value, *plain, **kwargs)
        self.reading.chars += self._scanned(name, plain)
        return _Text(found, self.reading) if isinstance(found, str) else found

    def _scanned(self, name: str, args: list[Any]) -> int:
        """What ``str.<name>`` may read: the range it is given, or the whole text."""
        if name not in _RANGED:
            return len(self.value)
        start, end = (*args[1:3], None, None)[:2]
        span = len(self.value[start:end])
        if name not in ("startswith", "endswith"):
            return span
        parts = args[0] if isinstance(args[0], tuple) else (args[0],)
        return sum(min(span, len(part)) for part in parts)


def _plain(string: _Text | str) -> str:
    return string.value if isinstance(string, _Text) else string


class _CountedPattern:
    """A pattern that counts the span it may scan of the text it is given, and hands out
    matches that give the text back as it was given."""

    def __init__(self, pattern: re.Pattern[str], reading: _Reading) -> None:
        self.compiled, self.reading = pattern, reading
        self.groups, self.groupindex = pattern.groups, pattern.groupindex

    def _span(self, string: _Text | str, pos: int = 0, endpos: int = sys.maxsize) -> str:
        plain = _plain(string)
        self.reading.chars += max(0, min(endpos, len(plain)) - max(0, pos))
        return plain

    def _match(self, string: _Text | str, found: re.Match[str] | None) -> _CountedMatch | None:
        return None if found is None else _CountedMatch(found, string)

    def search(self, string: _Text | str, pos: int = 0, endpos: int = sys.maxsize) -> Any:
        found = self.compiled.search(self._span(string, pos, endpos), pos, endpos)
        return self._match(string, found)

    def match(self, string: _Text | str, pos: int = 0, endpos: int = sys.maxsize) -> Any:
        found = self.compiled.match(self._span(string, pos, endpos), pos, endpos)
        return self._match(string, found)

    def fullmatch(self, string: _Text | str, pos: int = 0, endpos: int = sys.maxsize) -> Any:
        found = self.compiled.fullmatch(self._span(string, pos, endpos), pos, endpos)
        return self._match(string, found)

    def finditer(
        self, string: _Text | str, pos: int = 0, endpos: int = sys.maxsize
    ) -> Iterator[_CountedMatch]:
        plain = self._span(string, pos, endpos)
        return (_CountedMatch(m, string) for m in self.compiled.finditer(plain, pos, endpos))

    def findall(self, string: _Text | str, pos: int = 0, endpos: int = sys.maxsize) -> list[Any]:
        return self.compiled.findall(self._span(string, pos, endpos), pos, endpos)

    def split(self, string: _Text | str, maxsplit: int = 0) -> list[Any]:
        return self.compiled.split(self._span(string), maxsplit)

    def sub(self, repl: Any, string: _Text | str, count: int = 0) -> Any:
        return self.subn(repl, string, count)[0]

    def subn(self, repl: Any, string: _Text | str, count: int = 0) -> tuple[Any, int]:
        found, n = self.compiled.subn(repl, self._span(string), count)
        return (_Text(found, self.reading) if isinstance(string, _Text) else found), n


class _CountedMatch:
    """A match whose ``string`` is the text the pattern was given."""

    def __init__(self, match: re.Match[str], string: _Text | str) -> None:
        self.found, self.string = match, string

    def __getattr__(self, name: str) -> Any:
        return getattr(self.found, name)

    def __getitem__(self, group: int | str) -> Any:
        return self.found[group]


class _CountedRe:
    """``capabilities.re``: a pattern built where it is used counts as the module's own."""

    def __init__(self, reading: _Reading) -> None:
        self.reading = reading

    def __getattr__(self, name: str) -> Any:  # flags, escape, error
        return getattr(re, name)

    def compile(self, pattern: Any, flags: int = 0) -> _CountedPattern:
        if isinstance(pattern, _CountedPattern):
            return pattern
        return _CountedPattern(re.compile(pattern, flags), self.reading)

    def search(self, pattern: Any, string: Any, flags: int = 0) -> Any:
        return self.compile(pattern, flags).search(string)

    def match(self, pattern: Any, string: Any, flags: int = 0) -> Any:
        return self.compile(pattern, flags).match(string)

    def fullmatch(self, pattern: Any, string: Any, flags: int = 0) -> Any:
        return self.compile(pattern, flags).fullmatch(string)

    def finditer(self, pattern: Any, string: Any, flags: int = 0) -> Any:
        return self.compile(pattern, flags).finditer(string)

    def findall(self, pattern: Any, string: Any, flags: int = 0) -> Any:
        return self.compile(pattern, flags).findall(string)

    def split(self, pattern: Any, string: Any, maxsplit: int = 0, flags: int = 0) -> Any:
        return self.compile(pattern, flags).split(string, maxsplit)

    def sub(self, pattern: Any, repl: Any, string: Any, count: int = 0, flags: int = 0) -> Any:
        return self.compile(pattern, flags).sub(repl, string, count)

    def subn(self, pattern: Any, repl: Any, string: Any, count: int = 0, flags: int = 0) -> Any:
        return self.compile(pattern, flags).subn(repl, string, count)


@pytest.mark.parametrize("piece", ONE_SENTENCE)
def test_a_stop_costs_the_same_however_long_the_sentence_before_it(
    piece: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each stop reads the words next to it in a window of twelve characters, never the
    sentence before it: four times the text reads four times the characters, not sixteen.
    Read from the start of its sentence, a stop of a text of 80 KB took 15 to 45 seconds.
    Counted, not timed: a clock measures the machine too, and a loaded one failed this
    test on code that reads linearly."""
    small, large = piece * 250, piece * 1_000
    assert next(capabilities._sentences(large)) == large  # one sentence: every stop read
    reading = _Reading(monkeypatch)
    read, four_times = reading.of(small), reading.of(large)
    assert four_times <= 4 * read, (piece, four_times / read)


@pytest.mark.parametrize("size", [10, 40])
def test_the_floor_lets_one_rare_shared_word_through_and_not_a_common_one(
    store: FolioStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, size: int
) -> None:
    """``NEAREST_FLOOR`` as documented: five words each, the rest of the text new to the
    map and the rest of the entry its own."""
    floor = capabilities.NEAREST_FLOOR
    tree = Tree(tmp_path / "f", commit(tmp_path / "f", {"README.md": "# F\n"}))
    cmap = CapabilityMap(store)
    own = [[f"own{n}x{k}" for k in range(5)] for n in range(size)]
    for n, words in enumerate(own):
        if n < size // 2:
            words[0] = "common"  # held by half of the entries
        cmap.add("f", " ".join(words[:4]), words[4], ["README.md"], tree)
    rare = cmap.nearest("f", f"{own[-1][0]} new1 new2 new3 new4")
    assert [n.entry.job for n in rare] == [" ".join(own[-1][:4])]
    assert floor < rare[0].score < 2 * floor
    assert cmap.nearest("f", "common new1 new2 new3 new4") == []
    monkeypatch.setattr(capabilities, "NEAREST_FLOOR", 0.0)
    common = cmap.nearest("f", "common new1 new2 new3 new4", limit=size)
    assert len(common) == size // 2 and all(n.score < floor / 2 for n in common)


async def worded_map(store: FolioStore, tmp_path: Path) -> CapabilityMap:
    """A map of seven entries, four of which hold "board"."""
    routes = "".join(f'mux.HandleFunc("GET /r{n}", h)\n' for n in range(8))
    commit(tmp_path / "many", {"main.go": routes})
    project = Project(key="many", folder=str(tmp_path / "many"), name="many")
    cmap, model = CapabilityMap(store), Model()
    model.script = [
        {"jobs": [{"job": j, "area": a, "surfaces": [n]} for n, (j, a) in enumerate(WORDED, 1)]}
    ]
    await build(cmap, project, model)
    assert len(cmap.entries("many")) == len(WORDED)
    return cmap
