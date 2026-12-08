"""Opportunities: capabilities a project lacks, from outside its code, filtered in Python.

Real git repositories in a temp folder and the test world's fake GitHub; the
"model" is a function that answers each kind of call with fixed JSON, and the
public search is a function that records what it was asked. No model is asked
and nothing reaches the network.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from dodaios.folio import bets, charter, sources
from dodaios.folio import investigate as inv
from dodaios.folio import opportunities as opp
from dodaios.folio.capabilities import CapabilityMap
from dodaios.folio.reachable import Tree
from dodaios.folio.store import Investigation, Project, new_id
from dodaios.self_build import brain
from tests.unit.self_build.code_sandbox import git, make_issue, sandbox

from .world import World, make_world

PRINCIPLES = ["Everything works offline first.", "One click does one thing."]
LIMITS = [
    "No change may need a server of our own.",
    "No change may send the person's files to a third party.",
]
MAP = [
    ("export a board to a file", "export"),
    ("share a board with someone", "sharing"),
    ("schedule a reminder for a card", "reminders"),
]

Answer = Callable[[str, dict[str, Any]], dict[str, Any]]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


class Model:
    """Answers PROPOSE, CHECK and RESHAPE from scripted functions; records every call."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.propose: Answer = lambda kind, data: {"candidates": []}
        self.check: Answer = lambda kind, data: passes_all(data)
        self.reshape: Answer = lambda kind, data: {"candidates": []}
        #: A case drafted from a chosen candidate (#2361); the default drafts none.
        self.draft: Answer = lambda kind, data: {}

        async def ask(system: str, prompt: str, max_tokens: int) -> str:
            for kind, instruction in (
                ("propose", opp.PROPOSE),
                ("check", opp.CHECK),
                ("reshape", opp.RESHAPE),
                ("draft", bets.DRAFT),
            ):
                if system.startswith(instruction):
                    data = json.loads(prompt)
                    self.calls.append((kind, data))
                    return json.dumps(getattr(self, kind)(kind, data))
            self.calls.append(("other", {"system": system[:80]}))
            return "{}"

        monkeypatch.setattr(brain, "_override", ask)

    def kinds(self) -> list[str]:
        """The round's calls, in order; the drafts of cases after it are :meth:`drafts`."""
        return [kind for kind, _data in self.calls if kind != "draft"]

    def drafts(self) -> list[dict[str, Any]]:
        return [data for kind, data in self.calls if kind == "draft"]

    def data(self, kind: str, nth: int = 0) -> dict[str, Any]:
        return [data for k, data in self.calls if k == kind][nth]


def passes_all(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "verdicts": [
            {
                "candidate": c["candidate"],
                "limits": [{"limit": li["limit"], "crosses": False} for li in data["limits"]],
            }
            for c in data["candidates"]
        ]
    }


def crossing(data: dict[str, Any], jobs: dict[str, int]) -> dict[str, Any]:
    """``passes_all``, except that the candidate whose job is a key crosses that limit."""
    answer = passes_all(data)
    for verdict, candidate in zip(answer["verdicts"], data["candidates"], strict=True):
        limit = jobs.get(candidate["job"])
        if limit:
            verdict["limits"][limit - 1] = {"limit": limit, "crosses": True, "why": "It does."}
    return answer


def cand(source: str, move: str, job: str, **extra: Any) -> dict[str, Any]:
    return {"source": source, "move": move, "job": job, "text": f"{job.capitalize()}.", **extra}


async def looked_after(world: World, tmp_path: Path, *, name: str = "proj") -> tuple[Project, Path]:
    work = sandbox(tmp_path, name=name)
    (work / "README.md").write_text("# Boards\n\nBoards for field teams.\n", encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-m", "Say what it is")
    key = world.add(work, threads=3)
    await world.folio.sync()
    await world.folio.confirm()
    project = world.store.project(key)
    assert project is not None and not project.blocked
    return project, work


def confirm_charter(
    world: World,
    key: str,
    *,
    principles: list[str] = PRINCIPLES,
    limits: list[str] = LIMITS,
) -> None:
    lines = {
        "audience": [{"text": "Field teams that plan work on boards."}],
        "principles": [{"text": text} for text in principles],
        "limits": [{"text": text} for text in limits],
    }
    edited = charter.edit(world.store.path, key, lines, 0)
    charter.confirm(world.store.path, key, edited.stamp)


def build_map(world: World, project: Project, jobs: list[tuple[str, str]] = MAP) -> dict[str, str]:
    """A complete map with these jobs; returns ``{job: "map:<id>"}``."""
    cmap = CapabilityMap(world.store)
    rev = git(Path(project.folder), "rev-parse", "HEAD")
    tree = Tree(project.folder, rev)
    refs = {
        job: f"map:{cmap.add(project.key, job, area, ['README.md'], tree).id}" for job, area in jobs
    }
    world.store.set_meta(
        f"capabilities.status.{project.key}",
        json.dumps({"revision": rev, "sorted": 4, "of": 4}),
    )
    return refs


class Search:
    """The public search: records each subject it is asked for."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    async def __call__(self, subject: str) -> list[dict[str, Any]]:
        self.asked.append(subject)
        return [
            {
                "url": "https://arxiv.org/pdf/2601.00001",
                "title": "Planning boards in the field",
                "text": "Teams that plan on paper boards photograph them at the end of the day.",
            },
            {"url": "https://arxiv.org/pdf/2601.00002", "title": "Unread", "text": ""},
        ]


async def ready(
    world: World, tmp_path: Path, *, threads: list[str] | None = None, name: str = "proj"
) -> tuple[Project, dict[str, str], Search, list[str]]:
    """A project with a confirmed charter, a complete map and a recording search."""
    project, _work = await looked_after(world, tmp_path, name=name)
    confirm_charter(world, project.key)
    refs = build_map(world, project)
    search = Search()
    world.folio._research.read = search
    world.folio._research.opportunities.noticed = lambda: [
        {"ref": "noticed:7", "text": "copy the board's cards into the weekly report"}
    ]
    return project, refs, search, threads if threads is not None else ["move cards by hand"]


def rows(world: World, project: Project) -> dict[str, opp.Candidate]:
    return {row.job: row for row in opp.candidates(world.store, project.key)}


async def run(world: World, project: Project, threads: list[str], room: int = 8) -> bool:
    return await world.folio._research.opportunities.step(project, threads, room=room)


# ------------------------------------------------------------------ the charter


async def test_a_candidate_crossing_a_limit_is_refused_naming_it_and_its_reshaping_is_judged_again(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "sync boards through a hosted relay", field="aviation"),
            cand("need", "automate", "move finished cards to the archive", refs=["thread:1"]),
        ]
    }
    model.check = lambda kind, data: crossing(data, {"sync boards through a hosted relay": 1})
    model.reshape = lambda kind, data: {
        "candidates": [
            {
                "candidate": 1,
                "job": "sync boards between two laptops directly",
                "text": "Peer to peer.",
            }
        ]
    }
    assert await run(world, project, threads)

    found = rows(world, project)
    refused = found["sync boards through a hosted relay"]
    assert refused.state == "refused"
    assert refused.reason["code"] == "limit" and refused.reason["limit"] == LIMITS[0]
    assert refused.reason["limits"] == [LIMITS[0]] and refused.reason["why"] == "It does."
    assert refused.reason["final"] is False
    again = found["sync boards between two laptops directly"]
    assert again.reshaped_from == refused.id and refused.reason["reshaped_into"] == again.id
    assert (again.source, again.move, again.detail["field"]) == ("transfer", "transfer", "aviation")
    assert again.state in ("passed", "chosen")
    # The reshaped candidate went through the charter again, against every limit.
    assert model.kinds() == ["propose", "check", "reshape", "check"]
    rejudged = model.data("check", 1)
    assert [c["job"] for c in rejudged["candidates"]] == [
        "sync boards between two laptops directly"
    ]
    assert [li["text"] for li in rejudged["limits"]] == LIMITS
    assert model.data("reshape")["candidates"][0]["limits"] == [LIMITS[0]]
    # Counted as it ended: each written candidate once, a reshaped one as its reshaping.
    summary = opp.last_round(world.store, project.key)
    assert (summary["written"], summary["reshaped"], summary["calls"]) == (2, 1, 4)
    assert (summary["refused"], summary["passed"] + summary["chosen"]) == (0, 2)


async def test_a_second_refusal_is_final(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "upload boards to a cloud drive", field="banking")
        ]
    }
    model.check = lambda kind, data: crossing(
        data, {"upload boards to a cloud drive": 2, "mirror boards to a partner's drive": 2}
    )
    model.reshape = lambda kind, data: {
        "candidates": [
            {"candidate": 1, "job": "mirror boards to a partner's drive", "text": "Still out."}
        ]
    }
    assert await run(world, project, threads)
    found = rows(world, project)
    first, second = (
        found["upload boards to a cloud drive"],
        found["mirror boards to a partner's drive"],
    )
    assert first.state == second.state == "refused"
    assert second.reason["limit"] == LIMITS[1] and second.reason["final"] is True
    assert second.reshaped_from == first.id
    # One reshaping attempt: no second reshape, no third judgement.
    assert model.kinds() == ["propose", "check", "reshape", "check"]
    assert opp.chosen(world.store, project.key) == []
    summary = opp.last_round(world.store, project.key)
    assert (summary["written"], summary["reshaped"], summary["refused"]) == (1, 1, 1)


async def test_a_reshaping_that_does_not_come_back_leaves_the_refusal_final(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "remove", "host boards on our own server", field="retail")]
    }
    model.check = lambda kind, data: crossing(data, {"host boards on our own server": 1})
    assert await run(world, project, threads)
    (row,) = rows(world, project).values()
    assert row.state == "refused" and row.reason["final"] is True
    assert model.kinds() == ["propose", "check", "reshape"]


def test_a_verdict_left_out_or_unclear_counts_as_crossing() -> None:
    answer = {
        "verdicts": [
            {
                "candidate": 1,
                "limits": [{"limit": 1, "crosses": False}, {"limit": 2, "crosses": False}],
            },
            # Limit 2 is not answered for candidate 2.
            {"candidate": 2, "limits": [{"limit": 1, "crosses": False}]},
            # "no" is not false.
            {
                "candidate": 3,
                "limits": [{"limit": 1, "crosses": "no"}, {"limit": 2, "crosses": False}],
            },
            # Said both ways: it crosses.
            {
                "candidate": 4,
                "limits": [{"limit": 1, "crosses": False}, {"limit": 2, "crosses": False}],
            },
            {"candidate": 4, "limits": [{"limit": 2, "crosses": True, "why": "Second thoughts."}]},
            "not a verdict",
        ]
    }
    verdicts = opp.crossed(answer, 5, LIMITS)
    assert verdicts[1] == []
    assert verdicts[2] == [(2, "")]
    assert verdicts[3] == [(1, "")]
    assert verdicts[4] == [(2, "Second thoughts.")]
    assert verdicts[5] == [(1, ""), (2, "")]  # no verdict at all
    assert opp.crossed({}, 1, []) == {1: []}  # a charter without limits refuses nothing


async def test_a_charter_without_limits_needs_no_judgement(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _work = await looked_after(world, tmp_path)
    confirm_charter(world, project.key, limits=[])
    build_map(world, project)
    world.folio._research.read = Search()
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "plan cards like a flight roster", field="aviation")
        ]
    }
    assert await run(world, project, ["x"])
    assert model.kinds() == ["propose"]
    assert [row.state for row in rows(world, project).values()] == ["chosen"]


# ------------------------------------------------------------------ novelty


async def test_a_candidate_that_restates_a_capability_is_dropped_as_a_duplicate(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "export boards to a file", field="publishing"),
            cand(
                "transfer", "combine", "turn a photo of a paper board into cards", field="archiving"
            ),
            # The same job twice in one round: the second restates the first.
            cand("transfer", "serve", "turn a photo of a paper board into cards", field="museums"),
        ]
    }
    assert await run(world, project, threads)
    found = opp.candidates(world.store, project.key)
    restated = next(row for row in found if row.job == "export boards to a file")
    assert restated.state == "duplicate"
    assert restated.reason["code"] == "duplicate" and restated.reason["of"] == "capability"
    assert f"map:{restated.reason['id']}" == refs["export a board to a file"]
    assert restated.reason["job"] == "export a board to a file"
    assert restated.distance < opp.MIN_DISTANCE
    photo = [row for row in found if row.job == "turn a photo of a paper board into cards"]
    assert sorted(row.state for row in photo) == ["chosen", "duplicate"]
    twice = next(row for row in photo if row.state == "duplicate")
    assert twice.reason["of"] == "candidate" and twice.distance == 0.0

    # A later round: a candidate that restates an earlier one is a duplicate of it.
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "remove", "turn photos of paper boards into cards", field="archiving"),
            cand(
                "transfer",
                "invert",
                "work on a board with no network at all",
                field="mining",
                inverts=1,
            ),
        ]
    }
    assert await run(world, project, threads)
    assert "turn a photo of a paper board into cards" in model.data("propose", 1)["earlier"]
    later = {row.job: row for row in opp.candidates(world.store, project.key)}
    again = later["turn photos of paper boards into cards"]
    assert again.state == "duplicate" and again.reason["of"] == "candidate"
    assert later["work on a board with no network at all"].state == "chosen"


def test_closest_measures_by_the_words_that_name_a_job() -> None:
    others = [("a", "export a board to a file"), ("b", "schedule a reminder for a card")]
    key, job, score = opp.closest("Export boards to a file", others)
    assert (key, job, score) == ("a", "export a board to a file", 1.0)
    assert opp.closest("the and of with", others) == ("", "", 0.0)
    assert opp.closest("translate the interface", others) == ("", "", 0.0)
    assert opp.closest("anything", []) == ("", "", 0.0)
    near = opp.closest("export a board as a PDF file", others)
    assert near[0] == "a" and 1 - near[2] < opp.MIN_DISTANCE


# ------------------------------------------------------------------ evidence


async def test_need_evidence_from_anything_but_the_persons_own_actions_is_refused(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, refs, _search, _threads = await ready(world, tmp_path)
    world.host.issues = (
        make_issue(11, title="Copy cards into the weekly report", author="me"),
        make_issue(12, title="Please add a dark theme", author="stranger"),
    )
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand(
                "need",
                "automate",
                "fill the weekly report from cards",
                refs=["issue:11", "noticed:7"],
            ),
            cand("need", "automate", "move cards to the next week by itself", refs=["thread:1"]),
            cand("need", "serve", "show boards in a dark theme", refs=["issue:12"]),
            cand(
                "need",
                "combine",
                "remind people of shared boards",
                refs=[refs["share a board with someone"]],
            ),
            cand("need", "remove", "drop the card colours", refs=[]),
            cand("need", "automate", "plan sprints from cards", refs=["thread:1", "source:1"]),
        ]
    }
    assert await run(world, project, ["move cards to next week by hand"])

    need = {item["ref"]: item["text"] for item in model.data("propose")["need"]}
    assert need == {
        "thread:1": "move cards to next week by hand",
        "noticed:7": "copy the board's cards into the weekly report",
        "issue:11": "Copy cards into the weekly report",
    }
    found = rows(world, project)
    kept = found["fill the weekly report from cards"]
    assert kept.state in ("passed", "chosen")
    assert [item["ref"] for item in kept.evidence] == ["issue:11", "noticed:7"]
    assert found["move cards to the next week by itself"].state in ("passed", "chosen")
    for job, foreign in (
        ("show boards in a dark theme", ["issue:12"]),  # a stranger's issue
        ("remind people of shared boards", [refs["share a board with someone"]]),  # the map
        ("drop the card colours", []),  # nothing at all
        ("plan sprints from cards", ["source:1"]),  # a public reading
    ):
        row = found[job]
        assert row.state == "refused", job
        assert row.reason == {"code": "need_not_person", "refs": foreign}, job
    # Only founded candidates are put to the charter's judgement.
    assert [c["job"] for c in model.data("check")["candidates"]] == [
        "fill the weekly report from cards",
        "move cards to the next week by itself",
    ]


async def test_each_source_and_the_move_invert_keep_their_evidence_rule(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, refs, _search, threads = await ready(world, tmp_path)
    share, remind = refs["share a board with someone"], refs["schedule a reminder for a card"]
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand(
                "adjacent",
                "combine",
                "remind everyone a board is shared with",
                refs=[share, remind],
            ),
            cand(
                "adjacent",
                "combine",
                "remind the owner when nobody opened a board",
                refs=[share, share],
            ),
            cand("adjacent", "combine", "plan boards from calendars", refs=[share, "map:nothere"]),
            cand("outside", "transfer", "photograph a paper board into cards", refs=["source:1"]),
            cand("outside", "serve", "boards for schools", refs=["source:2"]),  # unread
            cand("transfer", "transfer", "rotate who leads a board", field="watchkeeping"),
            cand("transfer", "remove", "drop due dates entirely"),
            cand(
                "transfer",
                "invert",
                "plan only what fits on one screen",
                field="theatre",
                inverts=2,
            ),
            cand("transfer", "invert", "work online first", field="banking", inverts=3),
            cand("transfer", "invert", "boards that need no click", field="kiosks"),
            {"source": "rumour", "move": "combine", "job": "x", "text": "y"},
            {"source": "need", "move": "dance", "job": "x", "text": "y"},
            {"source": "need", "move": "automate", "job": "", "text": "y"},
            "not an entry",
        ]
    }
    assert await run(world, project, threads)
    found = rows(world, project)
    states = {job: (row.state, row.reason.get("code")) for job, row in found.items()}
    assert states["remind everyone a board is shared with"][0] in ("passed", "chosen")
    assert states["remind the owner when nobody opened a board"] == ("refused", "adjacent_no_pair")
    assert states["plan boards from calendars"] == ("refused", "adjacent_no_pair")
    assert states["photograph a paper board into cards"][0] in ("passed", "chosen")
    assert found["photograph a paper board into cards"].detail["subject"] in sources.SUBJECTS
    assert found["photograph a paper board into cards"].evidence == [
        {"ref": "source:1", "text": "https://arxiv.org/pdf/2601.00001"}
    ]
    assert states["boards for schools"] == ("refused", "outside_no_source")
    assert states["rotate who leads a board"][0] in ("passed", "chosen")
    assert states["drop due dates entirely"] == ("refused", "transfer_no_field")
    assert states["plan only what fits on one screen"][0] in ("passed", "chosen")
    assert found["plan only what fits on one screen"].detail["principle"] == PRINCIPLES[1]
    assert states["work online first"] == ("refused", "invert_no_principle")
    assert states["boards that need no click"] == ("refused", "invert_no_principle")
    assert len(found) == 10  # what could not be read is counted, not stored
    assert opp.last_round(world.store, project.key)["unreadable"] == 4


async def test_inverting_a_principle_that_is_also_a_limit_is_refused(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _work = await looked_after(world, tmp_path)
    confirm_charter(world, project.key, principles=[LIMITS[0]], limits=LIMITS)
    build_map(world, project)
    world.folio._research.read = Search()
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "invert", "run boards on our own server", field="saas", inverts=1)
        ]
    }
    assert await run(world, project, ["x"])
    (row,) = rows(world, project).values()
    assert row.state == "refused" and row.reason == {"code": "invert_limit", "limit": LIMITS[0]}
    assert model.kinds() == ["propose"]


# ------------------------------------------------------------------ ranking


def candidate(source: str, move: str, distance: float, n: int) -> opp.Candidate:
    return opp.Candidate(
        id=f"c{n}", project="p", round="r", n=n, source=source, move=move,
        job=f"job {n}", text="t", distance=distance,
    )  # fmt: skip


def test_spread_comes_first_and_no_two_top_candidates_share_a_source_and_move() -> None:
    passed = [
        candidate("need", "automate", 0.99, 1),
        candidate("need", "automate", 0.98, 2),
        candidate("need", "combine", 0.97, 3),
        candidate("adjacent", "automate", 0.6, 4),
        candidate("outside", "serve", 0.5, 5),
        candidate("need", "automate", 0.97, 6),
    ]
    ranked = opp.spread(passed)
    assert [c.n for c in ranked] == [1, 5, 4, 3, 2, 6]
    # Untried cells all: the record's slots follow the spread, the third is the lot's.
    top = opp.rank(passed, {}, {}, project="p", shown=0)
    assert len(top) == opp.PASS_ON
    assert len({(c.source, c.move) for c in top}) == len(top)
    assert [c.n for c in top[:2]] == [1, 5] and top[2].n in (3, 4)
    # Every candidate is ranked once; the same pair comes back only after every other.
    assert sorted(c.n for c in ranked) == [1, 2, 3, 4, 5, 6]
    assert [c.n for c in ranked[-2:]] == [2, 6]
    # Too few different pairs: fewer than three go on, never a pair twice.
    alike = [candidate("need", "automate", 0.9 - i / 10, i) for i in range(1, 5)]
    assert [c.n for c in opp.rank(alike, {}, {}, project="p", shown=0)] == [1]


async def test_at_most_three_go_on_and_the_bets_read_them_best_first(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    fields = ["aviation", "shipping", "medicine", "theatre", "farming", "mining"]
    jobs = [
        "plan cards like a flight roster",
        "hand a board over at shift change",
        "triage new cards by urgency",
        "rehearse a plan before it starts",
        "plan cards by season",
        "log the cards worked on underground",
    ]
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", move, job, field=other)
            for move, job, other in zip(
                ["transfer", "transfer", "serve", "automate", "transfer", "remove"],
                jobs,
                fields,
                strict=True,
            )
        ]
        + [cand("need", "automate", "carry unfinished cards over", refs=["thread:1"])]
    }
    assert await run(world, project, threads)
    picked = opp.chosen(world.store, project.key)
    assert len(picked) == opp.PASS_ON
    assert len({(p["source"], p["move"]) for p in picked}) == opp.PASS_ON
    # Spread first: the only need is among them, beside the transfers.
    assert {p["source"] for p in picked} == {"need", "transfer"}
    assert {"id", "title", "text", "source", "move"} <= set(picked[0])
    assert [p["rank"] for p in picked] == [1, 2, 3]
    summary = opp.last_round(world.store, project.key)
    assert (summary["written"], summary["passed"], summary["chosen"]) == (7, 4, 3)


# ------------------------------------------------------------------ when it runs


async def test_with_no_charter_in_force_nothing_runs_and_nothing_fails(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _work = await looked_after(world, tmp_path)
    build_map(world, project)
    world.folio._research.read = Search()
    model = Model(monkeypatch)
    assert not await run(world, project, ["x"])
    # A draft is not a charter in force, nor are the person's unconfirmed lines.
    charter.edit(world.store.path, project.key, {"limits": [{"text": LIMITS[0]}]}, 0)
    assert charter.in_force(world.store.path, project.key) is None
    assert not await run(world, project, ["x"])
    assert model.calls == []
    assert opp.candidates(world.store, project.key) == []
    assert opp.last_round(world.store, project.key) == {}
    assert opp.page(world.store, project.key) == {
        "project": project.key,
        "round": None,
        "next_ms": 0,
        "candidates": [],
    }


async def test_with_no_free_seat_nothing_runs_and_nothing_fails(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    engine = world.folio._research.opportunities
    # No subscription or local model at all.
    free = {"any": False}
    monkeypatch.setattr(brain, "available", lambda config: free["any"])
    assert not await run(world, project, threads)
    free["any"] = True
    # Every seat is the person's.
    engine.occupied_seats = lambda: {"*"}
    assert not await run(world, project, threads)
    engine.occupied_seats = None
    assert model.calls == [] and search.asked == []
    assert opp.last_round(world.store, project.key) == {}

    # A seat that stops answering half way: nothing is stored, the round is still due.
    async def gone(system: str, prompt: str, max_tokens: int) -> str:
        if system.startswith(opp.CHECK):
            raise brain.BackgroundDeferred("no subscription or local model answered")
        return json.dumps({"candidates": [cand("transfer", "remove", "drop columns", field="x")]})

    monkeypatch.setattr(brain, "_override", gone)
    assert await run(world, project, threads)  # it took the slot, and did not fail
    assert opp.candidates(world.store, project.key) == []
    assert opp.last_round(world.store, project.key) == {}
    assert opp.due(world.store, project.key, opp.now_ms())


async def test_a_round_runs_once_a_week_never_with_a_full_queue_nor_an_unfinished_map(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    assert not await run(world, project, threads, room=0)
    status = world.store.meta(f"capabilities.status.{project.key}")
    world.store.set_meta(
        f"capabilities.status.{project.key}", json.dumps({**json.loads(status), "sorted": 3})
    )
    assert not await run(world, project, threads)
    world.store.set_meta(f"capabilities.status.{project.key}", status)
    assert model.calls == []
    assert await run(world, project, threads)
    assert model.kinds() == ["propose"]  # no candidate came back: nothing to judge
    first = opp.last_round(world.store, project.key)
    assert first["written"] == 0
    assert not await run(world, project, threads)  # within the week
    later = first["at_ms"] + opp.ROUND_EVERY_MS
    monkeypatch.setattr(opp, "now_ms", lambda: later - 1)
    assert not await run(world, project, threads)
    monkeypatch.setattr(opp, "now_ms", lambda: later)
    assert await run(world, project, threads)
    assert model.kinds() == ["propose", "propose"]
    assert opp.page(world.store, project.key)["next_ms"] == later + opp.ROUND_EVERY_MS


async def test_no_private_name_path_or_thread_text_leaves_the_machine_in_a_public_search(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    private_name = "acme-ledger-zx81"
    threads = ["refund the invoices of Globex by hand", "rename acme-ledger-zx81 exports"]
    project, _refs, search, _ = await ready(world, tmp_path, threads=threads, name=private_name)
    world.host.issues = (make_issue(3, title="Payroll for Initech is copied by hand"),)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {"candidates": []}
    seen: list[str] = []
    for week in range(3):
        monkeypatch.setattr(opp, "now_ms", lambda week=week: 10**13 + week * opp.ROUND_EVERY_MS)
        assert await run(world, project, threads)
        seen.extend(search.asked)
    assert len(search.asked) == 3
    private = [private_name, project.folder, project.repo, "Globex", "Initech", *threads]
    for subject in search.asked:
        assert subject in sources.SUBJECTS
        assert not any(word.casefold() in subject.casefold() for word in private if word)
    # Week by week another subject: the one read longest ago.
    assert len(set(search.asked)) == 3
    # A subject this project's research chose before comes first.
    other = sandbox(tmp_path / "other", name="other")
    key = world.add(other, threads=1)
    await world.folio.sync()
    second = world.store.project(key)
    assert second is not None
    world.store.start_investigation(
        Investigation(
            new_id(), key, "How do teams plan?", "", "closed", {"subject": "accessibility"}
        )
    )
    assert opp._subject(world.store, key) == "accessibility"


# ------------------------------------------------------------------ in research and on the page


async def test_the_round_is_researchs_second_kind_of_investigation_and_the_page_counts_it(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "hand a board over at shift change", field="nursing"),
            cand("transfer", "transfer", "export boards to a file", field="print"),
        ]
    }
    engine = world.folio._research

    async def no_team() -> list[str]:
        return []

    await engine.step(project, threads, room=8, team=no_team)
    assert model.kinds() == ["propose", "check"]
    # The next pass, with the round done for the week, is an ordinary discovery.
    await engine.step(project, threads, room=8, team=no_team)
    assert model.kinds()[2:] == ["other"]
    assert [data for kind, data in model.calls if kind != "draft"][2]["system"] == inv.QUESTION[:80]
    overview = await world.folio.overview()
    (shown,) = [p for p in overview["opportunities"] if p["project"] == project.key]
    assert shown["round"]["written"] == 2
    assert (shown["round"]["chosen"], shown["round"]["duplicate"]) == (1, 1)
    assert [row["state"] for row in shown["candidates"]] == ["chosen", "duplicate"]
    assert shown["candidates"][0]["title"] == "hand a board over at shift change"
