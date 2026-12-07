"""The capability map: evidence that must exist, the person's edits, staleness, nearest.

The project is a small Go service on purpose: nothing in the map may need Python.
A scripted answer stands in for the model; no model is asked.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from dodaios.folio import capabilities, loop, reachable
from dodaios.folio.capabilities import CapabilityMap, Refused
from dodaios.folio.reachable import Tree
from dodaios.folio.store import FolioStore, Project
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
    assert gone.id not in [e.id for e in cmap.nearest("boards", "export all boards")]
    assert cmap.nearest("boards", "see the boards of my team")[0].id == merged.id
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


# ------------------------------------------------------------ nearest


@pytest.mark.parametrize("fts", [True, False])
async def test_nearest_returns_the_expected_entry(
    store: FolioStore, project: Project, fts: bool
) -> None:
    cmap, _ = await built(store, project)
    if not fts:
        cmap._fts = False  # a SQLite build without FTS5 counts shared words instead
    elif not cmap._fts:
        pytest.skip("this SQLite has no FTS5")
    found = cmap.nearest("boards", "Let people share one board with a colleague")
    assert found[0].job == "share a board with someone"
    assert cmap.nearest("boards", "export everything", limit=1)[0].area == "export"
    kept = cmap.nearest("boards", "How long is a board kept?")
    assert kept[0].job == "choose how long boards are kept"
    assert cmap.nearest("boards", "play a video") == []
    assert cmap.nearest("boards", 'a "?" (') == []
    assert cmap.nearest("another-project", "share a board") == []
    cmap.remove(found[0].id)
    assert "share a board with someone" not in {
        e.job for e in cmap.nearest("boards", "share a board")
    }
    assert capabilities.nearest(store, "boards", "export everything")[0].area == "export"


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
