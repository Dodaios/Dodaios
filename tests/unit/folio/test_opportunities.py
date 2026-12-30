"""Opportunities: capabilities a project lacks, from outside its code, filtered in Python.

Real git repositories in a temp folder and the test world's fake GitHub; the
"model" is a function that answers each kind of call with fixed JSON, and the
public search is a function that records what it was asked. No model is asked
and nothing reaches the network.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import math
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.core.trigger_context import CapacityDeferred
from dodaios.folio import capabilities, charter, sources
from dodaios.folio import investigate as inv
from dodaios.folio import opportunities as opp
from dodaios.folio.capabilities import CapabilityMap
from dodaios.folio.capacity import ForegroundActive
from dodaios.folio.reachable import Tree
from dodaios.folio.store import Investigation, Project, Proposal, new_id
from dodaios.self_build import brain, signals
from dodaios.self_build import loop as self_build_loop
from dodaios.self_build.miner import Miner, Observation
from dodaios.self_build.signals import SignalStore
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
        #: The ``max_tokens`` of each call, by kind.
        self.budgets: list[tuple[str, int]] = []
        self.propose: Answer = lambda kind, data: {"candidates": []}
        self.check: Answer = lambda kind, data: passes_all(data)
        self.reshape: Answer = lambda kind, data: {"candidates": []}
        #: When set, an answer is written as indented JSON and cut off at its budget,
        #: at this many characters a token, as a model's answer is.
        self.chars_per_token = 0

        async def ask(system: str, prompt: str, max_tokens: int) -> str:
            for kind, instruction in (
                ("propose", opp.PROPOSE),
                ("check", opp.CHECK),
                ("reshape", opp.RESHAPE),
            ):
                if system.startswith(instruction):
                    data = json.loads(prompt)
                    self.calls.append((kind, data))
                    self.budgets.append((kind, max_tokens))
                    answer = getattr(self, kind)(kind, data)
                    if not self.chars_per_token:
                        return json.dumps(answer)
                    return json.dumps(answer, indent=2)[: max_tokens * self.chars_per_token]
            self.calls.append(("other", {"system": system[:80]}))
            return "{}"

        monkeypatch.setattr(brain, "_override", ask)

    def kinds(self) -> list[str]:
        return [kind for kind, _data in self.calls]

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
    mailed = "email the board to everyone on the team"
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "sync boards through a hosted relay", field="aviation"),
            cand("need", "automate", "move finished cards to the archive", refs=["thread:1"]),
            cand("need", "automate", mailed, refs=["thread:1"]),
        ]
    }
    model.check = lambda kind, data: crossing(
        data, {"sync boards through a hosted relay": 1, mailed: 2}
    )
    model.reshape = lambda kind, data: {
        "candidates": [
            {
                "candidate": 1,
                "job": "sync boards between two laptops directly",
                "text": "Peer to peer.",
            },
            {
                "candidate": 2,
                "job": "show the team what changed since yesterday",
                "text": "A list.",
            },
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
    # A reshaped candidate keeps the evidence of the one it reshapes.
    shown = found["show the team what changed since yesterday"]
    assert shown.reshaped_from == found[mailed].id
    assert (shown.source, shown.move) == ("need", "automate")
    assert (
        shown.evidence
        == found[mailed].evidence
        == [{"ref": "thread:1", "text": "move cards by hand"}]
    )
    # The reshaped candidate went through the charter again, against every limit.
    assert model.kinds() == ["propose", "check", "reshape", "check"]
    rejudged = model.data("check", 1)
    assert [c["job"] for c in rejudged["candidates"]] == [
        "sync boards between two laptops directly",
        "show the team what changed since yesterday",
    ]
    assert [li["text"] for li in rejudged["limits"]] == LIMITS
    assert [c["limits"] for c in model.data("reshape")["candidates"]] == [[LIMITS[0]], [LIMITS[1]]]
    # Counted as it ended: each written candidate once, a reshaped one as its reshaping.
    summary = opp.last_round(world.store, project.key)
    assert (summary["written"], summary["reshaped"], summary["calls"]) == (3, 2, 4)
    assert (summary["refused"], summary["passed"] + summary["chosen"]) == (0, 3)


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


async def test_a_candidate_crossing_two_limits_is_refused_naming_both_and_reshaped_around_both(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first limit crossed is named, every one crossed is kept, the first reason given
    explains it, and nothing is noted as unanswered when the judgement answered all."""
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    relay = "mail boards to everyone through our own relay"
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", relay, field="aviation")]
    }
    sent_out = "It sends the person's boards out."

    def check(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        answer = passes_all(data)
        answer["verdicts"][0]["limits"] = [
            {"limit": 1, "crosses": True},  # crossed, without a reason
            {"limit": 2, "crosses": True, "why": sent_out},
        ]
        return answer

    model.check = check
    assert await run(world, project, threads)
    (row,) = rows(world, project).values()
    assert row.state == "refused"
    assert row.reason == {
        "code": "limit",
        "limit": LIMITS[0],
        "limits": LIMITS,
        "why": sent_out,
        "final": True,  # its reshaping did not come back
    }
    assert model.data("reshape")["candidates"] == [
        {"candidate": 1, "job": relay, "text": f"{relay.capitalize()}.", "limits": LIMITS}
    ]


def test_a_verdict_left_out_or_unclear_never_passes_and_a_true_anywhere_wins() -> None:
    both_false = [{"limit": 1, "crosses": False}, {"limit": 2, "crosses": False}]
    answer = {
        "verdicts": [
            {"candidate": 1, "limits": both_false},
            # Limit 2 is not answered for candidate 2.
            {"candidate": 2, "limits": [{"limit": 1, "crosses": False}]},
            # "no" is not false.
            {
                "candidate": 3,
                "limits": [{"limit": 1, "crosses": "no"}, {"limit": 2, "crosses": False}],
            },
            # Said both ways, the true last: it crosses.
            {"candidate": 4, "limits": both_false},
            {"candidate": 4, "limits": [{"limit": 2, "crosses": True, "why": "Second thoughts."}]},
            # Said both ways, the true first: it still crosses, with the reason given.
            {"candidate": 5, "limits": [{"limit": 1, "crosses": True, "why": "It does."}]},
            {"candidate": 5, "limits": both_false},
            # Unclear, then false: still not plainly false.
            {"candidate": 6, "limits": [{"limit": 1, "crosses": "maybe"}]},
            {"candidate": 6, "limits": both_false},
            # A limit or a candidate that does not exist is not a verdict.
            {"candidate": 8, "limits": [{"limit": 3, "crosses": True}, {"limit": 0}]},
            {"candidate": 99, "limits": both_false},
            "not a verdict",
            # A limit named with no plain boolean: no crosses at all, null, 0 or "".
            {"candidate": 9, "limits": [{"limit": 1}, {"limit": 2, "crosses": 0}]},
            {
                "candidate": 10,
                "limits": [{"limit": 1, "crosses": None}, {"limit": 2, "crosses": ""}],
            },
        ]
    }
    verdicts = opp.crossed(answer, 10, LIMITS)
    assert verdicts[1] == opp.Judged() and verdicts[1].clear
    assert verdicts[2] == opp.Judged((), (2,)) and not verdicts[2].clear
    assert verdicts[3] == opp.Judged((), (1,))
    assert verdicts[4] == opp.Judged(((2, "Second thoughts."),), ())
    assert verdicts[5] == opp.Judged(((1, "It does."),), ())
    assert verdicts[6] == opp.Judged((), (1,))
    # No verdict at all: unanswered, never named as crossed.
    assert verdicts[7] == verdicts[8] == opp.Judged((), (1, 2))
    # Only an explicit false passes a limit.
    assert verdicts[9] == verdicts[10] == opp.Judged((), (1, 2))
    assert set(verdicts) == set(range(1, 11))
    # A charter without limits refuses nothing.
    assert opp.crossed({}, 1, []) == {1: opp.Judged()} and opp.crossed({}, 1, [])[1].clear


def test_a_second_judgement_answers_what_the_first_left_open() -> None:
    first = opp.Judged((), (1, 2))
    assert first.then(opp.Judged((), (2,))) == opp.Judged((), (2,))
    assert first.then(opp.Judged()) == opp.Judged()
    assert first.then(opp.Judged(((2, "No."),), ())) == opp.Judged(((2, "No."),), ())
    # What the first plainly cleared stays cleared when the second says nothing of it.
    assert opp.Judged((), (2,)).then(opp.Judged((), (1, 2))) == opp.Judged((), (2,))


async def test_a_reshaping_the_judgement_leaves_unanswered_is_refused(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    relay, local = "sync boards through a hosted relay", "sync boards over the office network"
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", relay, field="aviation")]
    }

    def check(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        answer = crossing(data, {relay: 1})
        for verdict, c in zip(answer["verdicts"], data["candidates"], strict=True):
            if c["job"] == local:  # limit 2 is never answered for the reshaping
                verdict["limits"] = [{"limit": 1, "crosses": False}]
        return answer

    model.check = check
    model.reshape = lambda kind, data: {
        "candidates": [{"candidate": 1, "job": local, "text": "On site."}]
    }
    assert await run(world, project, threads)
    # The reshaping was asked about once more, and is refused: not plainly cleared.
    assert model.kinds() == ["propose", "check", "reshape", "check", "check"]
    again = rows(world, project)[local]
    assert again.state == "refused"
    assert again.reason == {"code": "unjudged", "unanswered": [LIMITS[1]], "final": True}
    assert opp.chosen(world.store, project.key) == []


async def test_what_a_readable_judgement_said_stands_when_the_second_cannot_be_read(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    clear, left = "plan cards like a flight roster", "hand a board over at shift change"
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", clear, field="aviation"),
            cand("transfer", "serve", left, field="nursing"),
        ]
    }
    asked: list[list[str]] = []

    def check(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        asked.append([c["job"] for c in data["candidates"]])
        answer = passes_all(data)
        answer["verdicts"] = [
            v
            for v, c in zip(answer["verdicts"], data["candidates"], strict=True)
            if c["job"] != left
        ]
        return answer

    model.check = check
    judge = brain._override
    assert judge is not None

    async def ask(system: str, prompt: str, max_tokens: int) -> str:
        if system.startswith(opp.CHECK) and asked:  # the second asking: prose
            asked.append([c["job"] for c in json.loads(prompt)["candidates"]])
            return "I could not decide about this one."
        return await judge(system, prompt, max_tokens)

    monkeypatch.setattr(brain, "_override", ask)
    assert await run(world, project, threads)
    assert asked == [[clear, left], [left]]
    # The first answer was read: its verdict stands, and the round is a round.
    found = rows(world, project)
    assert found[clear].state == "chosen"
    assert found[left].reason == {"code": "unjudged", "unanswered": LIMITS, "final": True}
    assert opp.last_round(world.store, project.key)["calls"] == 3
    assert opp.deferred(world.store, project.key) == {}


async def test_a_reshaping_that_cannot_be_read_is_not_a_round(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    clock = {"now": 10**13}
    monkeypatch.setattr(opp, "now_ms", lambda: clock["now"])
    relay = "sync boards through a hosted relay"
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", relay, field="aviation")]
    }
    model.check = lambda kind, data: crossing(data, {relay: 1})
    judge = brain._override
    assert judge is not None

    async def ask(system: str, prompt: str, max_tokens: int) -> str:
        if system.startswith(opp.RESHAPE):  # cut off at its budget
            model.calls.append(("reshape", json.loads(prompt)))
            return '{"candidates": [{"candidate": 1, "job": "sync boards over the off'
        return await judge(system, prompt, max_tokens)

    monkeypatch.setattr(brain, "_override", ask)
    assert await run(world, project, threads)  # a model was asked: research's slot is taken
    assert model.kinds() == ["propose", "check", "reshape"]
    # Not a round whose refusal is final: nothing stored, and it runs again in an hour.
    assert opp.candidates(world.store, project.key) == []
    assert opp.last_round(world.store, project.key) == {}
    assert opp.deferred(world.store, project.key) == {"at_ms": 10**13 + 3_600_000, "times": 1}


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


async def test_a_candidate_the_judgement_leaves_out_is_asked_again_and_never_named_as_crossing(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    never, later, relay = (
        "plan cards like a flight roster",
        "hand a board over at shift change",
        "sync boards through a hosted relay",
    )
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", never, field="aviation"),
            cand("transfer", "serve", later, field="nursing"),
            cand("transfer", "remove", relay, field="retail"),
        ]
    }
    asked: list[list[str]] = []

    def check(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        asked.append([c["job"] for c in data["candidates"]])
        verdicts = []
        for verdict, c in zip(passes_all(data)["verdicts"], data["candidates"], strict=True):
            if c["job"] == never or (c["job"] == later and len(asked) == 1):
                continue  # left out: always, or the first time only
            if c["job"] == relay:  # crosses limit 1; limit 2 is left out
                verdict["limits"] = [{"limit": 1, "crosses": True, "why": "A relay is a server."}]
            verdicts.append(verdict)
        return {"verdicts": verdicts}

    model.check = check
    assert await run(world, project, threads)
    # Only what named no crossing is asked about again; only a named crossing is reshaped.
    assert model.kinds() == ["propose", "check", "check", "reshape"]
    assert asked == [[never, later, relay], [never, later]]
    assert [c["job"] for c in model.data("reshape")["candidates"]] == [relay]
    found = rows(world, project)
    assert found[never].state == "refused"
    assert found[never].reason == {"code": "unjudged", "unanswered": LIMITS, "final": True}
    assert found[later].state in ("passed", "chosen")
    assert found[relay].reason == {
        "code": "limit",
        "limit": LIMITS[0],
        "limits": [LIMITS[0]],
        "why": "A relay is a server.",
        "final": True,  # its reshaping did not come back
        "unanswered": [LIMITS[1]],
    }
    assert opp.last_round(world.store, project.key)["calls"] == 4

    # A week later the same idea comes back and is judged: one no judgement could judge
    # is no earlier idea, neither shown as one nor a duplicate of it.
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", never, field="aviation")]
    }
    model.check = lambda kind, data: passes_all(data)
    assert await run(world, project, threads)
    shown = model.data("propose", 1)["earlier"]
    assert never not in shown and later in shown and relay in shown
    newest = opp.last_round(world.store, project.key)
    (again,) = opp.candidates(world.store, project.key, round_id=newest["id"])
    assert (again.job, again.state, again.reason) == (never, "chosen", {})


async def test_the_judgement_is_asked_in_calls_sized_so_no_answer_is_cut_off(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    six = [f"No change may break rule number {i} of this project." for i in range(1, 7)]
    project, _work = await looked_after(world, tmp_path)
    confirm_charter(world, project.key, limits=six)
    refs = build_map(world, project)
    world.folio._research.read = Search()
    pair = [refs[job] for job, _area in MAP[:2]]
    fields = ["aviation", "shipping", "medicine", "theatre", "farming", "mining"]
    nouns = ["roster", "handover", "triage", "rehearsal", "season", "logbook"]
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            entry
            for other, noun in zip(fields, nouns, strict=True)
            for entry in (
                cand("transfer", "transfer", f"plan cards with a {other} {noun}", field=other),
                cand(
                    "need", "automate", f"automate the {noun} chore of {other}", refs=["thread:1"]
                ),
                cand("adjacent", "combine", f"share a {noun} reminder in {other}", refs=pair),
                cand("outside", "serve", f"serve {other} crews a paper {noun}", refs=["source:1"]),
            )
        ]
    }
    # Every verdict gives a reason as long as Python keeps, and every answer is cut off
    # at its budget, at 3 characters a token.
    model.check = lambda kind, data: reasoned(passes_all(data))
    model.chars_per_token = 3
    assert await run(world, project, ["the weekly chore by hand"])
    checks = [data for kind, data in model.calls if kind == "check"]
    # 24 candidates against 6 limits: 144 verdicts, 48 to a call.
    assert [len(data["candidates"]) for data in checks] == [8, 8, 8]
    assert all([li["text"] for li in data["limits"]] == six for data in checks)
    # 600 tokens for the frame and 140 for each of the 48 pairs.
    assert [tokens for kind, tokens in model.budgets if kind == "check"] == [7_320] * 3
    # Every answer fit: no candidate is refused for a verdict its answer lost.
    summary = opp.last_round(world.store, project.key)
    assert (summary["written"], summary["refused"], summary["calls"]) == (24, 0, 4)


def twenty_four(pair: list[str]) -> list[dict[str, Any]]:
    """Six readable candidates of each source, every one founded."""
    fields = ["aviation", "shipping", "medicine", "theatre", "farming", "mining"]
    nouns = ["roster", "handover", "triage", "rehearsal", "season", "logbook"]
    return [
        entry
        for other, noun in zip(fields, nouns, strict=True)
        for entry in (
            cand("transfer", "transfer", f"plan cards with a {other} {noun}", field=other),
            cand("need", "automate", f"automate the {noun} chore of {other}", refs=["thread:1"]),
            cand("adjacent", "combine", f"share a {noun} reminder in {other}", refs=pair),
            cand("outside", "serve", f"serve {other} crews a paper {noun}", refs=["source:1"]),
        )
    ]


async def test_a_last_judgement_call_of_fewer_candidates_has_a_budget_for_those_only(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    five = [f"No change may break rule number {i} of this project." for i in range(1, 6)]
    project, _work = await looked_after(world, tmp_path)
    confirm_charter(world, project.key, limits=five)
    refs = build_map(world, project)
    world.folio._research.read = Search()
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": twenty_four([refs[job] for job, _area in MAP[:2]])
    }
    assert await run(world, project, ["the weekly chore by hand"])
    checks = [data for kind, data in model.calls if kind == "check"]
    # 48 pairs to a call hold 9 candidates of five limits: 9, 9 and the last 6.
    assert [len(data["candidates"]) for data in checks] == [9, 9, 6]
    assert [tokens for kind, tokens in model.budgets if kind == "check"] == [6_900, 6_900, 4_800]


async def test_every_entry_of_a_proposal_is_read_six_kept_a_source_and_the_rest_counted(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    need = [
        cand("need", "automate", f"sort the cards of lane {i}", refs=["thread:1"])
        for i in range(48)
    ]
    outside = [
        cand("outside", "transfer", f"photograph board number {i}", refs=["source:1"])
        for i in range(3)
    ]
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [*need, *outside, {"source": "nowhere"}, "prose"]
    }
    assert await run(world, project, threads)
    summary = opp.last_round(world.store, project.key)
    assert (summary["written"], summary["unreadable"]) == (9, 2)
    assert Counter(row.source for row in opp.candidates(world.store, project.key)) == {
        "need": 6, "outside": 3,
    }  # fmt: skip


async def test_a_candidate_never_measured_carries_no_distance(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    relay = "sync boards through a hosted relay"
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            # The map's own job, but refused by the evidence rule before novelty.
            cand("need", "automate", "export a board to a file"),
            cand("transfer", "transfer", relay, field="aviation"),
        ]
    }
    model.check = lambda kind, data: crossing(data, {relay: 1})
    assert await run(world, project, threads)
    shown = {row["job"]: row for row in opp.page(world.store, project.key)["candidates"]}
    assert [shown[job]["state"] for job in ("export a board to a file", relay)] == ["refused"] * 2
    assert [shown[job]["distance"] for job in ("export a board to a file", relay)] == [None] * 2
    conn, lock = world.store.database()
    with lock:
        stored = conn.execute("SELECT distance FROM opportunities").fetchall()
    assert stored == [(None,), (None,)]


async def test_the_page_carries_every_field_of_a_candidate(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    monkeypatch.setattr(opp, "now_ms", lambda: 10**13)
    relay = "sync boards through a hosted relay"
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("outside", "transfer", "photograph paper boards at day's end", refs=["source:1"]),
            cand("transfer", "serve", "export boards to a file", field="print"),
            cand("transfer", "invert", relay, field="aviation", inverts=2),
        ]
    }
    model.check = lambda kind, data: crossing(data, {relay: 1})
    model.reshape = lambda kind, data: {
        "candidates": [{"candidate": 1, "job": "sync boards between laptops", "text": "Direct."}]
    }
    assert await run(world, project, threads)
    page = opp.page(world.store, project.key)
    stored = {row.id: row for row in opp.candidates(world.store, project.key)}
    for shown in page["candidates"]:
        row = stored[shown["id"]]
        assert shown == {
            "id": row.id,
            "project": project.key,
            "round": page["round"]["id"],
            "source": row.source,
            "move": row.move,
            "title": row.job,
            "job": row.job,
            "text": row.text,
            "evidence": row.evidence,
            "detail": row.detail,
            "state": row.state,
            "reason": row.reason,
            "reshaped_from": row.reshaped_from,
            "distance": row.distance,
            "rank": row.rank,
            "at_ms": 10**13,
        }
    by_job = {shown["job"]: shown for shown in page["candidates"]}
    photo = by_job["photograph paper boards at day's end"]
    assert photo["evidence"] == [{"ref": "source:1", "text": "https://arxiv.org/pdf/2601.00001"}]
    assert photo["detail"] == {"subject": page["round"]["subject"]}
    assert photo["reason"] == {} and photo["rank"] >= 1 and photo["distance"] > 0.4
    duplicate = by_job["export boards to a file"]
    assert duplicate["reason"]["distance"] == duplicate["distance"] == 0.0
    original, again = by_job[relay], by_job["sync boards between laptops"]
    assert original["reason"]["reshaped_into"] == again["id"]
    assert again["reshaped_from"] == original["id"] and original["reshaped_from"] == ""
    assert again["detail"] == {"field": "aviation", "inverts": 2, "principle": PRINCIPLES[1]}


async def test_the_page_lists_every_ranked_candidate_by_rank_then_the_rest_as_written(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("need", "automate", "file a weekly digest of the board"),  # refused
            cand("transfer", "combine", "print a plan of the week", field="print"),
            cand("transfer", "serve", "export boards to a file", field="print"),  # duplicate
            cand("transfer", "remove", "drop the login for guests", field="retail"),
            cand("adjacent", "combine", "remind whoever a board is shared with",
                 refs=[refs["share a board with someone"]]),  # refused
            cand("transfer", "automate", "colour cards by their due day", field="kitchens"),
            cand("transfer", "invert", "work on a board without a column", field="art",
                 inverts=1),
        ]
    }  # fmt: skip
    assert await run(world, project, threads)
    shown = opp.page(world.store, project.key)["candidates"]
    stored = {row.id: row for row in opp.candidates(world.store, project.key)}
    assert [row["rank"] for row in shown] == [1, 2, 3, 4, 0, 0, 0]
    assert [row["state"] for row in shown][:4] == ["chosen", "chosen", "chosen", "passed"]
    assert [stored[row["id"]].n for row in shown[4:]] == [1, 3, 5]


async def test_a_reason_keeps_240_characters_and_a_need_names_8_refs_not_the_persons(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    relay = "sync boards through a hosted relay"
    why = " ".join(f"It needs server number {n} of ours." for n in range(20))
    foreign = [f"issue:{n}" for n in range(100, 110)]
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", relay, field="aviation"),
            cand("need", "automate", "copy cards into the weekly report", refs=foreign),
        ]
    }

    def check(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        answer = crossing(data, {relay: 1})
        answer["verdicts"][0]["limits"][0]["why"] = why
        return answer

    model.check = check
    assert await run(world, project, threads)
    found = rows(world, project)
    assert len(why) > opp.WHY_CHARS and found[relay].reason["why"] == why[: opp.WHY_CHARS]
    assert found["copy cards into the weekly report"].reason == {
        "code": "need_not_person", "refs": foreign[:8],
    }  # fmt: skip


async def test_the_proposal_is_shown_the_whole_charter_and_the_maps_jobs_with_their_area(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _work = await looked_after(world, tmp_path)
    lines = {
        "audience": [{"text": "Field teams that plan work on boards."}],
        "jobs": [{"text": "Plan a week of field work."}],
        "principles": [{"text": text} for text in PRINCIPLES],
        "limits": [{"text": text} for text in LIMITS],
        "not": [{"text": "Not a chat app."}],
    }
    edited = charter.edit(world.store.path, project.key, lines, 0)
    charter.confirm(world.store.path, project.key, edited.stamp)
    refs = build_map(world, project)
    world.folio._research.read = Search()
    world.folio._research.opportunities.noticed = lambda: []
    model = Model(monkeypatch)
    assert await run(world, project, ["move cards by hand"])
    shown = model.data("propose")
    assert shown["charter"] == {
        "audience": ["Field teams that plan work on boards."],
        "jobs": ["Plan a week of field work."],
        "principles": [{"n": 1, "text": PRINCIPLES[0]}, {"n": 2, "text": PRINCIPLES[1]}],
        "limits": LIMITS,
        "not": ["Not a chat app."],
    }
    assert sorted(shown["capabilities"], key=lambda row: row["ref"]) == sorted(
        ({"ref": refs[job], "job": job, "area": area} for job, area in MAP),
        key=lambda row: row["ref"],
    )


async def test_a_public_search_that_fails_leaves_the_other_sources_to_run(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)

    async def offline(subject: str) -> list[dict[str, Any]]:
        raise OSError("no network")

    world.folio._research.read = offline
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("outside", "transfer", "photograph paper boards at day's end", refs=["source:1"]),
            cand("need", "automate", "copy cards into the weekly report", refs=["thread:1"]),
        ]
    }
    assert await run(world, project, threads)
    assert model.data("propose")["readings"] == []
    found = rows(world, project)
    assert found["photograph paper boards at day's end"].reason == {"code": "outside_no_source"}
    assert found["copy cards into the weekly report"].state == "chosen"


def reasoned(answer: dict[str, Any]) -> dict[str, Any]:
    """``answer`` with a reason on every verdict, as long as Python keeps one (240)."""
    for verdict in answer["verdicts"]:
        for row in verdict["limits"]:
            row["why"] = ("Because the change would rely on it. " * 10)[:240]
    return answer


async def test_every_answer_has_room_for_the_longest_entries_python_reads(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads = [f"chore number {n} by hand" for n in range(1, 9)]
    project, refs, _search, _ = await ready(world, tmp_path, threads=threads)
    pair = [refs[job] for job, _area in MAP[:2]]
    cited = {
        "need": [f"thread:{n}" for n in range(1, 9)],
        "adjacent": [*pair, *(f"thread:{n}" for n in range(1, 7))],
        "outside": ["source:1", *(f"thread:{n}" for n in range(1, 8))],
        "transfer": [f"thread:{n}" for n in range(1, 9)],
    }

    def long(text: str, size: int) -> str:
        """``text`` filled up to exactly ``size`` characters."""
        filled = (text + " and more of the same words" * 20)[:size]
        return filled[:-1] + "s" if filled.endswith(" ") else filled

    model = Model(monkeypatch)
    # 24 candidates at the longest Python keeps: a job of 160 characters, a text of
    # 320, a field of 80 and 8 refs; every one crosses limit 1.
    model.propose = lambda kind, data: {
        "candidates": [
            {
                "source": source,
                "move": "automate",
                "job": long(f"automate {source} chore {n}", 160),
                "text": long(f"It does {source} chore {n}.", 320),
                "refs": cited[source],
                "field": long(f"farming {n}", 80),
            }
            for source in opp.SOURCES
            for n in range(1, 7)
        ]
    }

    def check(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        if len(model.kinds()) == 2:  # the first judgement: every one crosses limit 1
            return reasoned(crossing(data, {c["job"]: 1 for c in data["candidates"]}))
        return reasoned(passes_all(data))

    model.check = check
    model.reshape = lambda kind, data: {
        "candidates": [
            {
                "candidate": c["candidate"],
                "job": long(f"reshaped {c['candidate']} kept local", 160),
                "text": long(f"Kept on the machine {c['candidate']}.", 320),
            }
            for c in data["candidates"]
        ]
    }
    model.chars_per_token = 3  # every answer is cut off at its budget
    assert await run(world, project, threads)
    # The proposal: 600 tokens for the frame and 340 for each of 24 candidates; the
    # judgement: 140 for each of 48 pairs; the reshaping: 200 for each of 24.
    assert model.budgets == [
        ("propose", 8_760),
        ("check", 7_320),
        ("reshape", 5_400),
        ("check", 7_320),
    ]
    summary = opp.last_round(world.store, project.key)
    # Nothing was lost to a cut-off answer: every candidate read, judged and reshaped.
    assert (summary["written"], summary["unreadable"], summary["reshaped"]) == (24, 0, 24)
    found = opp.candidates(world.store, project.key)
    assert all(len(row.job) == 160 and len(row.text) == 320 for row in found)
    assert not [row for row in found if row.reason.get("code") == "unjudged"]


async def test_a_round_keeps_six_candidates_a_source_and_24_in_all(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, refs, _search, threads = await ready(world, tmp_path)
    founded: dict[str, dict[str, Any]] = {
        "need": {"refs": ["thread:1"]},
        "adjacent": {"refs": [refs[job] for job, _area in MAP[:2]]},
        "outside": {"refs": ["source:1"]},
        "transfer": {"field": "aviation"},
    }
    # Seven of every source, in the order written.
    written = [
        cand(source, "combine", f"{source} idea number {n}", **founded[source])
        for source in opp.SOURCES
        for n in range(1, opp.PER_SOURCE + 2)
    ]
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {"candidates": written}
    assert await run(world, project, threads)
    kept = opp.candidates(world.store, project.key)
    assert Counter(row.source for row in kept) == {source: 6 for source in opp.SOURCES}
    assert sorted(row.job for row in kept) == sorted(
        entry["job"] for entry in written if not entry["job"].endswith(" 7")
    )
    summary = opp.last_round(world.store, project.key)
    # Kept beyond the share, not unreadable: just never read.
    assert (summary["written"], summary["unreadable"]) == (opp.ROUND_CANDIDATES, 0) == (24, 0)
    assert len(model.data("check")["candidates"]) == 24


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
    assert restated.distance is not None and restated.distance < opp.MIN_DISTANCE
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


async def test_a_capability_the_project_lost_is_not_a_duplicate(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    folder = Path(project.folder)
    (folder / "PRINT.md").write_text("# Printing\n\nPrint a board on paper.\n", encoding="utf-8")
    git(folder, "add", "-A")
    git(folder, "commit", "-m", "Print boards")
    cmap = CapabilityMap(world.store)
    tree = Tree(project.folder, git(folder, "rev-parse", "HEAD"))
    printing = cmap.add(project.key, "print a board on paper", "print", ["PRINT.md"], tree)
    git(folder, "rm", "-q", "PRINT.md")
    git(folder, "commit", "-m", "Drop printing")
    assert cmap.recheck(project.key, Tree(project.folder, git(folder, "rev-parse", "HEAD"))) == 1
    job = "print boards on paper"
    # The lost capability is the nearest by far: were it counted, the job would restate it.
    (nearest, *_rest) = cmap.nearest(project.key, job)
    assert (nearest.entry.id, nearest.entry.state) == (printing.id, "stale")
    assert 1 - nearest.score < opp.MIN_DISTANCE
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", job, field="publishing")]
    }
    assert await run(world, project, threads)
    (row,) = rows(world, project).values()
    assert row.state == "chosen" and (row.distance or 0.0) >= opp.MIN_DISTANCE


def held(*jobs: str) -> opp.JobIndex:
    """An index of earlier candidates' jobs, ``e0``, ``e1``, ... in this order."""
    return opp.JobIndex((f"e{i}", job, capabilities._words(job)) for i, job in enumerate(jobs))


def test_the_nearest_job_is_measured_by_the_words_that_name_a_job() -> None:
    index = held("export a board to a file", "schedule a reminder for a card")
    assert index.nearest("Export boards to a file") == ("e0", "export a board to a file", 1.0)
    assert index.nearest("the and of with") == ("", "", 0.0)
    assert index.nearest("translate the interface") == ("", "", 0.0)
    assert opp.JobIndex().nearest("anything") == ("", "", 0.0)
    near = index.nearest("export a board as a PDF file")
    assert near[0] == "e0" and 1 - near[2] < opp.MIN_DISTANCE
    # Of equals, the first held.
    twice = held("share a board with someone", "share boards with someone", "print a board")
    assert twice.nearest("share a board with someone")[0] == "e0"


def nearest_of_all(index: opp.JobIndex, job: str) -> tuple[str, str, float]:
    """The nearest job by scoring every job held, the first held of equals."""
    query = capabilities._words(job)
    jobs = index._jobs
    held_by = Counter(word for _key, _job, words in jobs for word in words)

    def weighs(word: str) -> float:
        return capabilities.weight(held_by[word], len(jobs))

    best: tuple[str, str, float] = ("", "", 0.0)
    for key, text, words in jobs:
        if query & words:
            score = opp._score(query, words, weighs, math.fsum(map(weighs, query)))
            if score > best[2]:
                best = (key, text, score)
    return best


def natural_jobs(count: int, seed: int) -> list[str]:
    """Jobs of a board app, worded the way a map's jobs are."""
    import random

    pick = random.Random(seed)  # noqa: S311 - wordings for a test, not a secret
    verbs = "export share print sync archive copy move schedule plan assign tag filter".split()
    things = ["a board", "the cards", "a column", "a site plan", "a weekly report", "a photo"]
    ends = ["to a file", "with the crew", "by email", "as a pdf", "every night", "on paper"]
    return [
        f"{pick.choice(verbs)} {pick.choice(things)} {pick.choice(ends)}"
        + (f" and {pick.choice(verbs)} {pick.choice(things)}" if pick.random() < 0.3 else "")
        for _ in range(count)
    ]


def test_the_nearest_is_the_one_scoring_every_job_finds_and_only_jobs_that_can_win_are_scored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    index = held(*natural_jobs(400, seed=1))
    for job in natural_jobs(80, seed=2):
        assert index.nearest(job) == nearest_of_all(index, job), job
    # A job that shares only a word most jobs hold is never scored once a nearer one is
    # found: of 400 that hold "board", one is scored.
    scored: list[frozenset[str]] = []
    score = opp._score

    def counted(query: frozenset[str], words: frozenset[str], *rest: Any) -> float:
        scored.append(words)
        return score(query, words, *rest)

    monkeypatch.setattr(opp, "_score", counted)
    many = held(*[f"open board number {n}" for n in range(400)], "photograph a paper board")
    assert many.nearest("photograph a whiteboard board")[0] == "e400"
    assert len(scored) == 1


def test_of_equally_near_jobs_the_first_held_is_the_nearest_whichever_word_reaches_it() -> None:
    """Jobs that tie are reached through different words, a later one often first: the
    first held is still the nearest, so a job that can only tie the best is scored too."""
    # "bravo" and "foxtrot" weigh the same and "bravo" is taken first: e2 is scored
    # before e1, which ties it.
    index = held("echo hotel", "foxtrot", "bravo", "golf charlie")
    assert index.nearest("bravo foxtrot") == ("e1", "foxtrot", pytest.approx(2 / 3))
    # "delta" reaches e2 first, "golf" then reaches e1 at the same score.
    index = held("charlie", "golf echo bravo hotel", "delta echo foxtrot alpha")
    assert index.nearest("foxtrot hotel golf delta")[0] == "e1"
    # Small indexes of few words are full of ties: the answer is always the one scoring
    # every job finds, the first held of equals.
    import random

    pick = random.Random(0)  # noqa: S311 - jobs for a test, not a secret
    words = "alpha bravo charlie delta echo foxtrot golf hotel".split()
    for _ in range(2_000):
        jobs = [" ".join(pick.sample(words, pick.randint(1, 4))) for _ in range(pick.randint(2, 6))]
        job = " ".join(pick.sample(words, pick.randint(1, 4)))
        index = held(*jobs)
        assert index.nearest(job) == nearest_of_all(index, job), (jobs, job)


def test_a_candidate_of_the_round_is_held_by_its_job_not_its_text() -> None:
    """One that passed earlier in the round is measured as an earlier round's is, by
    its job: a later one restating that job is a duplicate whatever their texts say."""
    found = [
        opp.Candidate(
            id="c1", project="p", round="r", n=1, source="transfer", move="transfer",
            job="print a plan to a file", text="Surveyors hand the crew a sheet.",
        ),
        opp.Candidate(
            id="c2", project="p", round="r", n=2, source="transfer", move="serve",
            job="print a plan as a pdf file", text="Architects send a drawing.",
        ),
    ]  # fmt: skip
    opp._measure(found, [], [])
    assert (found[0].state, found[1].state) == ("chosen", "duplicate")
    assert found[1].reason == {
        "code": "duplicate", "of": "candidate", "id": "c1", "job": "print a plan to a file",
        "distance": 0.301,
    }  # fmt: skip


def test_a_restatement_is_a_duplicate_however_few_jobs_are_held_and_another_job_is_new() -> None:
    """One job alone cannot tell a word that names its job from one every job would
    have: weighed as one of two, its words still say what it is."""
    assert capabilities.weight(1, 1) == capabilities.weight(1, 2)
    others = [
        "print a board on paper",
        "schedule a reminder for a card",
        *[f"{verb} a board" for verb in ("copy", "rename", "close", "pin", "watch", "star")],
        *[f"{verb} the cards by colour" for verb in ("sort", "tag", "filter", "group")],
    ]
    for old, restated, new in (
        ("export a board to a file", "export a board as a PDF file", "share a board with a link"),
        ("print a plan to a file", "print a plan as a pdf file", "translate the interface"),
        ("share a board with someone", "share boards with someone", "share a board with a link"),
    ):
        for jobs in ([old], [old, others[0]], [old, others[1]], [old, *others]):
            earlier = held(*jobs)
            # The same jobs on the map, each with an area that adds no word of its own.
            on_map = opp.JobIndex(
                (f"m{i}", job, capabilities._words(f"{job} {job.split()[0]}"))
                for i, job in enumerate(jobs)
            )
            for distance, near in (
                opp.novelty(opp.JobIndex(), earlier, restated),
                opp.novelty(on_map, opp.JobIndex(), restated),
            ):
                assert distance < opp.MIN_DISTANCE and near["job"] == old, (restated, jobs)
            for distance, _near in (
                opp.novelty(opp.JobIndex(), earlier, new),
                opp.novelty(on_map, opp.JobIndex(), new),
            ):
                assert distance >= opp.MIN_DISTANCE, (new, jobs)
    # The documented examples, with only the restated job held.
    assert round(opp.novelty(opp.JobIndex(), held("export a board to a file"),
                             "export a board as a PDF file")[0], 3) == 0.301  # fmt: skip
    assert round(opp.novelty(opp.JobIndex(), held("share a board with someone"),
                             "share a board with a link")[0], 3) == 0.473  # fmt: skip


async def test_a_duplicate_is_nearer_than_0_4_and_a_new_job_is_not(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    jobs = [
        "export a board as a PDF file",  # the documented example: 0.3 from the map's export
        "export a PDF file",  # just inside 0.4
        "schedule a reminder for a whole board",  # just outside
        "share a board with a link",  # the documented example: 0.513 from sharing
    ]
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", move, job, field="print")
            for move, job in zip(["combine", "serve", "remove", "automate"], jobs, strict=True)
        ]
    }
    assert await run(world, project, threads)
    found = rows(world, project)
    assert [(found[job].state, found[job].distance) for job in jobs] == [
        ("duplicate", 0.3),
        ("duplicate", 0.394),
        ("chosen", 0.474),
        ("chosen", 0.513),
    ]
    assert f"map:{found[jobs[0]].reason['id']}" == refs["export a board to a file"]
    assert f"map:{found[jobs[1]].reason['id']}" == refs["export a board to a file"]


def stale_entries(world: World, project: Project, jobs: list[tuple[str, str]]) -> list[str]:
    """Map entries the project had and lost (their file is gone); their refs."""
    folder = Path(project.folder)
    cmap = CapabilityMap(world.store)
    names = [f"OLD{n}.md" for n in range(len(jobs))]
    for name in names:
        (folder / name).write_text("# Old\n\nAn old way.\n", encoding="utf-8")
    git(folder, "add", "-A")
    git(folder, "commit", "-m", "Old ways")
    tree = Tree(project.folder, git(folder, "rev-parse", "HEAD"))
    refs = [
        f"map:{cmap.add(project.key, job, area, [name], tree).id}"
        for (job, area), name in zip(jobs, names, strict=True)
    ]
    git(folder, "rm", "-q", *names)
    git(folder, "commit", "-m", "Drop the old ways")
    assert cmap.recheck(project.key, Tree(project.folder, git(folder, "rev-parse", "HEAD"))) == len(
        jobs
    )
    return refs


async def test_the_nearest_current_capability_counts_however_many_lost_ones_are_nearer(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, refs, _search, threads = await ready(world, tmp_path)
    job = "export a board to a pdf file"
    # Six capabilities the project lost, each nearer to the job than the current one.
    lost = stale_entries(world, project, [(job, "export")] * 6)
    cmap = CapabilityMap(world.store)
    assert [near.entry.state for near in cmap.nearest(project.key, job, limit=6)] == ["stale"] * 6
    share = refs["share a board with someone"]
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", job, field="publishing"),
            # Adjacent cites two current entries; a lost one is no capability.
            cand("adjacent", "combine", "share a reminder of a lost export", refs=[share, lost[0]]),
        ]
    }
    assert await run(world, project, threads)
    found = rows(world, project)
    restated = found[job]
    assert (restated.state, restated.reason["of"]) == ("duplicate", "capability")
    assert f"map:{restated.reason['id']}" == refs["export a board to a file"]
    assert restated.distance is not None and restated.distance < 0.4
    assert found["share a reminder of a lost export"].reason == {"code": "adjacent_no_pair"}
    # What the round is shown of the map is the current entries only.
    assert {row["ref"] for row in model.data("propose")["capabilities"]} == set(refs.values())


async def test_novelty_is_measured_against_every_earlier_candidate(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)

    def earlier(job: str, n: int, at: int) -> opp.Candidate:
        return opp.Candidate(
            id=f"e{n}", project=project.key, round=f"r{at}", n=n, source="transfer",
            move="transfer", job=job, text="t", state="passed", created_ms=at,
        )  # fmt: skip

    oldest = earlier("weigh the cards of a board like a harvest", 1, 1)
    newer = [earlier(f"an idea of a later week, number {n}", n, 2) for n in range(2, 1_202)]
    opp._save(world.store, [oldest, *newer], {"id": "r2", "project": project.key, "at_ms": 2})
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "weigh a board's cards like a harvest", field="x")
        ]
    }
    assert await run(world, project, threads)
    newest = opp.last_round(world.store, project.key)
    (row,) = opp.candidates(world.store, project.key, round_id=newest["id"])
    # The oldest of 1,201 earlier candidates, never shown to the round, is the one it restates.
    assert oldest.job not in model.data("propose")["earlier"]
    assert (row.state, row.reason["of"], row.reason["id"]) == ("duplicate", "candidate", "e1")


async def test_a_first_round_drops_a_restatement_of_its_own_first_candidate(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    first, again = "print a plan to a file", "print a plan as a pdf file"
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", first, field="surveying"),
            cand("transfer", "serve", again, field="architecture"),
        ]
    }
    assert await run(world, project, threads)
    found = rows(world, project)
    assert found[first].state == "chosen"
    assert (found[again].state, found[again].reason["of"]) == ("duplicate", "candidate")
    assert (found[again].reason["id"], found[again].distance) == (found[first].id, 0.301)


async def test_a_restatement_of_the_only_capability_on_the_map_is_a_duplicate(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _work = await looked_after(world, tmp_path)
    confirm_charter(world, project.key)
    refs = build_map(world, project, [("export a board to a file", "export")])
    world.folio._research.read = Search()
    world.folio._research.opportunities.noticed = lambda: []
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "export a board as a PDF file", field="printing"),
            cand("transfer", "serve", "share a board with a link", field="publishing"),
        ]
    }
    assert await run(world, project, ["move cards by hand"])
    found = rows(world, project)
    restated = found["export a board as a PDF file"]
    assert (restated.state, restated.distance) == ("duplicate", 0.301)
    assert f"map:{restated.reason['id']}" == refs["export a board to a file"]
    assert found["share a board with a link"].state == "chosen"


def test_the_state_follows_the_distance_as_it_is_kept() -> None:
    """A distance is kept to three places, and a duplicate is one whose kept distance
    is below 0.4: what the page shows and the state never disagree."""
    jobs = [
        "voice email on paper at a site",
        "plan a photo schedule for a card to assign",
        "an office board",
        "export a file of the crew's office move",
    ]
    earlier = [(f"e{i}", job, capabilities._words(job)) for i, job in enumerate(jobs)]
    job = "assign the crew a photo export schedule"
    measured, _near = opp.novelty(opp.JobIndex(), opp.JobIndex(earlier), job)
    assert 0.3995 <= measured < opp.MIN_DISTANCE  # 0.4 but for the last bit
    row = opp.Candidate(
        id="c", project="p", round="r", n=1, source="transfer", move="serve", job=job, text="t"
    )
    opp._measure([row], [], earlier)
    assert (row.distance, row.state) == (0.4, "chosen")
    assert row.to_json()["distance"] == 0.4


async def test_novelty_against_earlier_candidates_counts_their_distance_and_duplicates(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "plan cards like a flight roster", field="aviation"),
            cand("transfer", "serve", "export boards to a PDF file", field="printing"),
        ]
    }
    assert await run(world, project, threads)
    first = rows(world, project)
    pdf = first["export boards to a PDF file"]
    assert (pdf.state, pdf.reason["of"]) == ("duplicate", "capability")
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "plan cards like a ship roster", field="shipping"),
            # The same words as the earlier duplicate: nearer to it than to the map.
            cand("transfer", "serve", "export the boards as PDF files", field="printing"),
        ]
    }
    assert await run(world, project, threads)
    later = rows(world, project)
    ship = later["plan cards like a ship roster"]
    assert (ship.state, ship.reason["of"]) == ("duplicate", "candidate")
    assert (ship.reason["id"], ship.distance) == (
        first["plan cards like a flight roster"].id,
        0.309,
    )
    again = later["export the boards as PDF files"]
    assert (again.reason["of"], again.reason["id"], again.distance) == ("candidate", pdf.id, 0.0)


async def test_a_capability_is_measured_by_its_job_and_its_area(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _work = await looked_after(world, tmp_path)
    confirm_charter(world, project.key)
    # The area "printing" is a word the job does not have.
    refs = build_map(world, project, [("export a board to a file", "printing"), *MAP[1:]])
    world.folio._research.read = Search()
    world.folio._research.opportunities.noticed = lambda: []
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", "export boards to a file", field="x")]
    }
    assert await run(world, project, ["move cards by hand"])
    (row,) = rows(world, project).values()
    assert (row.state, row.reason["of"], row.distance) == ("duplicate", "capability", 0.168)
    assert f"map:{row.reason['id']}" == refs["export a board to a file"]


async def test_an_idea_refused_by_an_evidence_rule_or_left_unjudged_may_come_again(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only what the charter refused for crossing a limit, what was a duplicate and what
    passed count for later rounds: an idea refused for how it was founded was never
    judged as an idea."""
    project, refs, _search, threads = await ready(world, tmp_path)
    share, remind = refs["share a board with someone"], refs["schedule a reminder for a card"]
    relay = "sync boards through a hosted relay"
    founded = [
        cand("need", "automate", "copy cards into the weekly report", refs=["thread:1"]),
        cand("adjacent", "combine", "send a reminder to whoever shares", refs=[share, remind]),
        cand("outside", "transfer", "photograph paper boards at day's end", refs=["source:1"]),
        cand("transfer", "transfer", "plan cards like a flight roster", field="aviation"),
        cand("transfer", "invert", "work on a board with no network", field="mining", inverts=1),
        cand("transfer", "remove", "drop the column limit", field="retail"),
    ]
    unfounded = [
        {**founded[0], "refs": [share]},  # need_not_person
        {**founded[1], "refs": [share]},  # adjacent_no_pair
        {**founded[2], "refs": []},  # outside_no_source
        {**founded[3], "field": ""},  # transfer_no_field
        {**founded[4], "inverts": 9},  # invert_no_principle
        cand("transfer", "remove", "drop the column limit", field="retail"),  # left unjudged
        cand("transfer", "serve", relay, field="aviation"),  # crosses a limit, not reshaped
    ]
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {"candidates": unfounded}

    def first_check(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        answer = crossing(data, {relay: 1})
        answer["verdicts"] = [
            v for v, c in zip(answer["verdicts"], data["candidates"], strict=True)
            if c["job"] != "drop the column limit"
        ]  # fmt: skip
        return answer

    model.check = first_check
    assert await run(world, project, threads)
    before = rows(world, project)
    assert [before[c["job"]].reason["code"] for c in unfounded] == [
        "need_not_person", "adjacent_no_pair", "outside_no_source", "transfer_no_field",
        "invert_no_principle", "unjudged", "limit",
    ]  # fmt: skip
    # A week later the same ideas come back founded, and the judge passes them all.
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    model.propose = lambda kind, data: {
        "candidates": [*founded, cand("transfer", "serve", relay, field="aviation")]
    }
    model.check = lambda kind, data: passes_all(data)
    assert await run(world, project, threads)
    assert model.data("propose", 1)["earlier"] == [relay]
    newest = opp.last_round(world.store, project.key)["id"]
    later = {row.job: row for row in opp.candidates(world.store, project.key, round_id=newest)}
    assert all(later[c["job"]].state in ("passed", "chosen") for c in founded)
    again = later[relay]
    assert (again.state, again.reason["of"], again.reason["id"]) == (
        "duplicate", "candidate", before[relay].id,
    )  # fmt: skip
    assert opp.counts("refused", '{"code": "limit"}') and opp.counts("duplicate", "{}")
    assert not opp.counts("refused", '{"code": "unjudged"}')


def evidence_codes() -> set[str]:
    """Every code an evidence rule refuses with, read from the rules themselves, so a
    rule added later is covered by the test below as soon as it exists."""
    import inspect
    import re

    rules = inspect.getsource(opp.founded) + inspect.getsource(opp._source_unfounded)
    return set(re.findall(r'\{"code": "(\w+)"', rules))


async def test_an_idea_refused_by_any_evidence_rule_may_come_again(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Of the refused, only a candidate that crosses a hard limit counts for later rounds:
    one refused by any evidence rule, inverting a limit among them, was never judged as
    an idea, however its reason is worded."""
    project, _work = await looked_after(world, tmp_path)
    # The third principle is also a hard limit: an invert of it is refused.
    confirm_charter(world, project.key, principles=[*PRINCIPLES, LIMITS[0]])
    refs = build_map(world, project)
    world.folio._research.read = Search()
    world.folio._research.opportunities.noticed = lambda: []
    share, remind = refs["share a board with someone"], refs["schedule a reminder for a card"]
    # Each idea founded, and as each evidence rule refuses it.
    ideas: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
        "need_not_person": (
            cand("need", "automate", "copy cards into the weekly report", refs=["thread:1"]),
            {"refs": [share]},
        ),
        "adjacent_no_pair": (
            cand("adjacent", "combine", "send a reminder to whoever shares", refs=[share, remind]),
            {"refs": [share]},
        ),
        "outside_no_source": (
            cand("outside", "transfer", "photograph paper boards at day's end", refs=["source:1"]),
            {"refs": []},
        ),
        "transfer_no_field": (
            cand("transfer", "transfer", "plan cards like a flight roster", field="aviation"),
            {"field": ""},
        ),
        "invert_no_principle": (
            cand("transfer", "invert", "work on a board with no network", field="mining",
                 inverts=1),
            {"inverts": 9},
        ),
        "invert_limit": (
            cand("outside", "invert", "keep every board on our own machines", refs=["source:1"],
                 inverts=2),
            {"inverts": 3},
        ),
    }  # fmt: skip
    assert set(ideas) == evidence_codes()
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [{**idea, **unfounded} for idea, unfounded in ideas.values()]
    }
    assert await run(world, project, ["move cards by hand"])
    before = rows(world, project)
    for code, (idea, _unfounded) in ideas.items():
        row = before[idea["job"]]
        assert (row.state, row.reason["code"]) == ("refused", code)
        assert not opp.counts(row.state, json.dumps(row.reason)), code
    assert before["keep every board on our own machines"].reason["limit"] == LIMITS[0]
    # A week later each comes back founded: none is a duplicate of its refusal.
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    model.propose = lambda kind, data: {"candidates": [idea for idea, _u in ideas.values()]}
    assert await run(world, project, ["move cards by hand"])
    assert model.data("propose", 1)["earlier"] == []
    newest = opp.last_round(world.store, project.key)["id"]
    later = {row.job: row for row in opp.candidates(world.store, project.key, round_id=newest)}
    assert {job: row.state in ("passed", "chosen") for job, row in later.items()} == {
        idea["job"]: True for idea, _u in ideas.values()
    }


async def test_a_round_is_shown_the_jobs_of_the_40_newest_earlier_candidates(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)

    def earlier(job: str, n: int, at: int) -> opp.Candidate:
        return opp.Candidate(
            id=new_id(), project=project.key, round=f"r{at}", n=n, source="transfer",
            move="transfer", job=job, text="t", state="passed", created_ms=at,
        )  # fmt: skip

    oldest = earlier("an idea from the first week", 1, 1)
    newer = [earlier(f"an idea of the second week, number {n}", n, 2) for n in range(1, 41)]
    opp._save(world.store, [oldest, *newer], {"id": "r2", "project": project.key, "at_ms": 2})
    model = Model(monkeypatch)
    assert await run(world, project, threads)
    shown = model.data("propose")["earlier"]
    assert len(shown) == opp.EARLIER_SHOWN == 40
    assert shown == [row.job for row in newer] and oldest.job not in shown


async def test_what_a_round_is_shown_and_keeps_is_cut_at_the_documented_limits(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads = [f"chore number {n} by hand" for n in range(1, 26)]
    project, _refs, _search, _ = await ready(world, tmp_path, threads=threads)
    world.host.issues = tuple(make_issue(n, title=f"Issue {n}", author="me") for n in range(1, 26))
    world.folio._research.opportunities.noticed = lambda: [
        {"ref": f"noticed:{n}", "text": f"request {n}"} for n in range(1, 26)
    ]
    # 62 current capabilities: the round is shown 60 of them, by area, and measures
    # novelty against all of them.
    weighed = "weigh the cards of a board like a harvest"
    more = [(f"keep a board tidy in way {n}", f"zz{n:02d}") for n in range(58)] + [(weighed, "zzz")]
    unshown = build_map(world, project, more)[weighed]

    async def long_reading(subject: str) -> list[dict[str, Any]]:
        return [{"url": "https://arxiv.org/pdf/2601.00003", "title": "Long", "text": "w " * 1_500}]

    world.folio._research.read = long_reading
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "weigh a board's cards like a harvest", field="farming"),
            {
                "source": "transfer",
                "move": "serve",
                "job": "plan " + "cards " * 40,
                "text": "It plans. " * 50,
                "field": "aviation " * 20,
            },
        ]
    }
    assert await run(world, project, threads)
    shown = model.data("propose")
    assert [item["ref"] for item in shown["need"]] == [
        *(f"thread:{n}" for n in range(1, 21)),
        *(f"noticed:{n}" for n in range(1, 21)),
        *(f"issue:{n}" for n in range(1, 21)),
    ]
    assert len(shown["capabilities"]) == 60 and unshown not in {
        c["ref"] for c in shown["capabilities"]
    }
    assert [len(row["text"]) for row in shown["readings"]] == [2_000]
    found = rows(world, project)
    restated = found["weigh a board's cards like a harvest"]
    assert (restated.state, f"map:{restated.reason['id']}") == ("duplicate", unshown)
    (cut,) = [row for job, row in found.items() if job.startswith("plan cards")]
    assert (len(cut.job), len(cut.text), len(cut.detail["field"])) == (160, 320, 80)


# ------------------------------------------------------------------ evidence


async def test_need_evidence_from_anything_but_the_persons_own_actions_is_refused(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, refs, _search, _threads = await ready(world, tmp_path)
    world.host.issues = (
        make_issue(11, title="Copy cards into the weekly report", author="me"),
        make_issue(12, title="Please add a dark theme", author="stranger"),
    )
    world.folio._research.opportunities.noticed = lambda: [
        {"ref": "noticed:7", "text": "copy the board's cards into the weekly report"},
        {"ref": "issue:12", "text": "add a dark theme"},  # not a counted request's ref
        {"ref": "noticed:8", "text": ""},
    ]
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


async def test_every_ref_a_need_cites_is_checked_and_eight_are_kept(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads = [f"copy card {n} by hand" for n in range(1, 11)]
    project, _refs, _search, _ = await ready(world, tmp_path, threads=threads)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand(
                "need",
                "automate",
                "copy cards by itself",
                refs=[f"thread:{n}" for n in range(1, 11)],
            ),
            # Eight of the person's own, then a public reading.
            cand(
                "need",
                "automate",
                "plan the week from a reading",
                refs=[*(f"thread:{n}" for n in range(1, 9)), "source:1"],
            ),
        ]
    }
    assert await run(world, project, threads)
    found = rows(world, project)
    kept = found["copy cards by itself"]
    assert kept.state == "chosen"
    assert [item["ref"] for item in kept.evidence] == [f"thread:{n}" for n in range(1, 9)]
    refused = found["plan the week from a reading"]
    assert refused.reason == {"code": "need_not_person", "refs": ["source:1"]}


async def test_a_need_that_cannot_be_read_leaves_the_others_and_no_login_is_nobody(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    world.host.issues = (make_issue(5, title="Copy cards by hand", author=""),)

    down = {"github": True}
    snapshot = world.host.snapshot

    def unreadable() -> list[dict[str, str]]:
        raise sqlite3.OperationalError("database is locked")

    def offline(repo: str) -> Any:
        if down["github"]:
            raise ConnectionError("GitHub is not answering")
        return snapshot(repo)

    world.folio._research.opportunities.noticed = unreadable
    monkeypatch.setattr(world.host, "snapshot", offline)
    model = Model(monkeypatch)
    assert await run(world, project, threads)
    # The counted requests and GitHub could not be read: the person's threads still are.
    assert model.data("propose")["need"] == [{"ref": "thread:1", "text": threads[0]}]
    # A week later GitHub answers, but names nobody: an issue without an author is
    # nobody's, not the person's.
    down["github"] = False
    world.folio._research.opportunities.noticed = list
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    monkeypatch.setattr(world.host, "login", lambda: "")
    assert await run(world, project, threads)
    assert [item["ref"] for item in model.data("propose", 1)["need"]] == ["thread:1"]
    # With the person's login, their issue is a need again.
    monkeypatch.setattr(opp, "now_ms", lambda: 2 * 10**15)
    monkeypatch.setattr(world.host, "login", lambda: "Me")
    world.host.issues = (make_issue(5, title="Copy cards by hand", author="me"),)
    assert await run(world, project, threads)
    assert [item["ref"] for item in model.data("propose", 2)["need"]] == ["thread:1", "issue:5"]


@pytest.fixture
def utc_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The person's wall clock is UTC, for the self-build store's turns. Pinned here, not
    through the zone the UI reports, so these tests need nothing the check's CI job lacks
    (``dodaios.tasks`` loads the task store and its database driver)."""
    monkeypatch.setattr(signals, "person_zone", lambda: UTC)


def test_the_requests_the_self_build_loop_counted_more_than_once_are_needs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, utc_clock: None
) -> None:
    day = 86_400_000
    monkeypatch.setattr(self_build_loop, "_current", None)
    assert opp.self_build_noticed() == []  # no self-build loop running: no counted request
    now = int(time.time() * 1000)
    store = SignalStore(tmp_path / "signals.db")
    miner = Miner(store)
    said = [
        ("what is on my calendar tomorrow morning", 3),
        ("What is on my calendar tomorrow morning?", 1),
        ("translate this sentence into french please", 2),  # once only
        ("summarise the standup notes of the sprint", 40),  # outside the window
        ("summarise the standup notes of the sprint", 39),
    ]
    for text, ago in said:
        miner.observe(
            Observation(text=text, channel="chat", conversation=f"c{ago}", ts_ms=now - ago * day)
        )
    monkeypatch.setattr(self_build_loop, "_current", SimpleNamespace(store=store))
    try:
        found = opp.self_build_noticed()
    finally:
        store.close()
    # The person's own words, as they said them last.
    assert [item["text"] for item in found] == ["What is on my calendar tomorrow morning?"]
    assert found[0]["ref"].startswith("noticed:")


def test_a_coding_thread_in_a_worktree_folio_made_is_no_need_of_the_person(
    tmp_path: Path,
) -> None:
    """The need source reads the person's own coding threads; Folio's own never count."""
    from dodaios.folio import library

    root = str(tmp_path / "boards")
    repos = {root: library.Repo(root)}
    now = time.time()
    library.add_chat_threads(
        repos,
        [
            (f"{root}{library.FOLIO_WORKTREE}/run-1", now, "Folio's own run"),
            (root, now, "move the finished cards by hand"),
        ],
        now=now,
    )
    assert repos[root].last_asked() == ["move the finished cards by hand"]


def test_at_most_20_counted_requests_are_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, utc_clock: None
) -> None:
    now = int(time.time() * 1000)
    store = SignalStore(tmp_path / "signals.db")
    for n in range(1, 26):
        cluster = store.new_cluster(f"request-{n}", [f"word{n}"], now - n)
        for _ in range(2):
            store.add_turn(
                ts_ms=now - n, channel="chat", conversation="c", text=f"request number {n}",
                stems=[f"word{n}"], cluster=cluster.id,
            )  # fmt: skip
    monkeypatch.setattr(self_build_loop, "_current", SimpleNamespace(store=store))
    try:
        found = opp.self_build_noticed()
    finally:
        store.close()
    assert len(found) == 20 and len({item["ref"] for item in found}) == 20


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
            # Two current entries and one that is not on the map: the evidence is the two.
            cand(
                "adjacent",
                "serve",
                "remind the team before a shared board is due",
                refs=[share, "map:nothere", remind],
            ),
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
            cand("transfer", "invert", "plan boards from the last rule", field="law", inverts=0),
            # Every source's invert names a principle, not only a transfer's.
            cand("need", "invert", "move cards against no rule at all", refs=["thread:1"]),
            cand("outside", "invert", "invert a rule nobody wrote", refs=["source:1"], inverts=9),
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
    # Principles are numbered from 1: there is no principle 0 (nor the last, from the end).
    assert states["plan boards from the last rule"] == ("refused", "invert_no_principle")
    assert states["move cards against no rule at all"] == ("refused", "invert_no_principle")
    assert states["invert a rule nobody wrote"] == ("refused", "invert_no_principle")
    both = found["remind the team before a shared board is due"]
    assert both.state in ("passed", "chosen")
    assert both.evidence == [
        {"ref": share, "text": "share a board with someone"},
        {"ref": remind, "text": "schedule a reminder for a card"},
    ]
    # The round is shown the principles by the numbers an invert names.
    assert model.data("propose")["charter"]["principles"] == [
        {"n": 1, "text": PRINCIPLES[0]},
        {"n": 2, "text": PRINCIPLES[1]},
    ]
    assert len(found) == 14  # what could not be read is counted, not stored
    assert opp.last_round(world.store, project.key)["unreadable"] == 4


async def test_a_json_true_is_never_read_as_the_number_1(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where the proposal or a judgement means a number, ``true`` is no number: an invert
    of principle ``true`` names no principle, and a verdict of candidate ``true`` or limit
    ``true`` answers nothing."""
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    tap, leads = "boards a single tap opens", "rotate who leads a board"
    checklist, offline = "pair each card with a checklist", "keep a paper copy of each board"
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "invert", tap, field="arcades", inverts=True),
            cand("transfer", "transfer", leads, field="watchkeeping"),
            cand("transfer", "transfer", checklist, field="aviation"),
            cand("transfer", "transfer", offline, field="archives"),
        ]
    }

    def check(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        answer = passes_all(data)
        for verdict, candidate in zip(answer["verdicts"], data["candidates"], strict=True):
            if candidate["job"] == leads:
                verdict["candidate"] = True
                verdict["limits"][0] = {"limit": 1, "crosses": True, "why": "It does."}
            elif candidate["job"] == checklist:
                verdict["limits"][0] = {"limit": True, "crosses": True, "why": "It does."}
        return answer

    model.check = check
    assert await run(world, project, threads)
    found = rows(world, project)
    assert [c["job"] for c in model.data("check")["candidates"]] == [leads, checklist, offline]
    assert (found[tap].state, found[tap].reason) == ("refused", {"code": "invert_no_principle"})
    assert found[tap].detail == {"field": "arcades"}
    assert (found[leads].state, found[leads].reason) == (
        "refused",
        {"code": "unjudged", "unanswered": LIMITS, "final": True},
    )
    assert (found[checklist].state, found[checklist].reason) == (
        "refused",
        {"code": "unjudged", "unanswered": [LIMITS[0]], "final": True},
    )
    assert found[offline].state in ("passed", "chosen")


async def test_inverting_a_principle_that_is_also_a_limit_is_refused(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _work = await looked_after(world, tmp_path)
    # The second is the same limit in other letter case and spacing.
    shouted = LIMITS[1].upper().replace(" ", "  ")
    confirm_charter(world, project.key, principles=[LIMITS[0], shouted], limits=LIMITS)
    build_map(world, project)
    world.folio._research.read = Search()
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "invert", "run boards on our own server", field="saas", inverts=1),
            cand("transfer", "invert", "send boards to a partner", field="mail", inverts=2),
        ]
    }
    assert await run(world, project, ["x"])
    found = rows(world, project)
    row = found["run boards on our own server"]
    assert row.state == "refused" and row.reason == {"code": "invert_limit", "limit": LIMITS[0]}
    other = found["send boards to a partner"]
    assert other.state == "refused" and other.reason["code"] == "invert_limit"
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
    top = opp.pick(ranked)
    assert len(top) == opp.PASS_ON
    assert len({(c.source, c.move) for c in top}) == len(top)
    # Every candidate is ranked once; the same pair comes back only after every other.
    assert sorted(c.n for c in ranked) == [1, 2, 3, 4, 5, 6]
    assert [c.n for c in ranked[-2:]] == [2, 6]
    # Too few different pairs: fewer than three go on, never a pair twice.
    alike = [candidate("need", "automate", 0.9 - i / 10, i) for i in range(1, 5)]
    assert [c.n for c in opp.pick(opp.spread(alike))] == [1]
    # Among equals the more distant comes first, though it was written later.
    equals = [candidate("need", "automate", 0.5, 1), candidate("need", "automate", 0.9, 2)]
    assert [c.n for c in opp.spread(equals)] == [2, 1]
    assert [c.n for c in opp.spread([*equals, candidate("need", "automate", 0.5, 3)])] == [2, 1, 3]
    # A pair not seen yet comes before one seen already, though its source and its move
    # were each seen and the other is more distant.
    pairs = [
        candidate("need", "automate", 0.9, 1),
        candidate("adjacent", "combine", 0.9, 2),
        candidate("need", "automate", 0.99, 3),
        candidate("need", "combine", 0.5, 4),
    ]
    assert [c.n for c in opp.spread(pairs)] == [3, 2, 4, 1]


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
    assert {p["round"] for p in picked} == {summary["id"]}

    # A week later another round chooses three: the bets read those, never the earlier.
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("outside", "serve", "serve school classes a printed timetable", refs=["source:1"]),
            cand("transfer", "combine", "merge a sailing logbook into cards", field="sailing"),
            cand("need", "remove", "stop copying the weekly report", refs=["thread:1"]),
        ]
    }
    assert await run(world, project, threads)
    newest = opp.last_round(world.store, project.key)
    assert newest["id"] != summary["id"] and newest["chosen"] == 3
    later = opp.chosen(world.store, project.key)
    assert len(later) == opp.PASS_ON and {p["round"] for p in later} == {newest["id"]}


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
    # Each seat, by name, is the person's.
    seats = [brain.Seat("sub", None, "subscription"), brain.Seat("local", None, "local")]
    monkeypatch.setattr(brain, "seats", lambda config: list(seats))
    engine.occupied_seats = lambda: {"sub", "local"}
    assert not await run(world, project, threads)
    assert model.calls == [] and search.asked == []
    assert opp.last_round(world.store, project.key) == {}
    assert opp.deferred(world.store, project.key) == {}
    # With one of them free, the round runs on that one.
    answer = brain._override
    assert answer is not None
    asked: list[str] = []

    async def ask_seat(seat: brain.Seat, system: str, prompt: str, **kwargs: Any) -> str:
        asked.append(seat.provider)
        return await answer(system, prompt, int(kwargs.get("max_tokens", 0)))

    monkeypatch.setattr(brain, "ask_seat", ask_seat)
    engine.occupied_seats = lambda: {"sub"}
    assert await run(world, project, threads)
    assert asked == ["local"] and model.kinds() == ["propose"]


def gone(kind: str, data: dict[str, Any]) -> dict[str, Any]:
    raise brain.BackgroundDeferred("no subscription or local model answered")


async def test_the_page_gives_the_earliest_time_the_next_round_may_run(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``next_ms`` is the earliest time the week and any wait allow the next round: a
    time at or before now means it may run now, and it is 0 only while no round ran and
    none had to wait."""
    project, _refs, _search, threads = await ready(world, tmp_path)
    key, hour, day = project.key, 3_600_000, 86_400_000
    clock = {"now": 10**13}
    monkeypatch.setattr(opp, "now_ms", lambda: clock["now"])
    assert opp.page(world.store, key)["next_ms"] == 0 and opp.due(world.store, key, clock["now"])
    model = Model(monkeypatch)
    model.propose = gone  # a first round that could not finish
    with pytest.raises(CapacityDeferred):
        await run(world, project, threads)
    start = clock["now"]
    assert opp.page(world.store, key)["next_ms"] == start + hour
    # Long after its wait, with no round run yet: it may run now, and the page still
    # gives the end of the wait, a time already passed, not 0.
    clock["now"] = start + 30 * day
    page = opp.page(world.store, key)
    assert page["round"] is None and opp.due(world.store, key, clock["now"])
    assert page["next_ms"] == start + hour < clock["now"]
    # A round that finishes ends the wait: the next may run a week after it.
    model.propose = lambda kind, data: {"candidates": []}
    assert await run(world, project, threads)
    assert opp.page(world.store, key)["next_ms"] == clock["now"] + 7 * day


async def test_a_seat_that_stops_answering_half_way_stores_nothing_and_the_round_waits(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    clock = {"now": 10**13}
    monkeypatch.setattr(opp, "now_ms", lambda: clock["now"])
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "remove", "drop columns", field="x")]
    }
    model.check = gone
    # The loop is told, so research backs off as for a discovery the seat did not answer.
    with pytest.raises(CapacityDeferred):
        await run(world, project, threads)
    assert opp.candidates(world.store, project.key) == []
    assert opp.last_round(world.store, project.key) == {}
    start = clock["now"]
    hour, day = 3_600_000, 86_400_000
    assert opp.deferred(world.store, project.key) == {"at_ms": start + hour, "times": 1}
    assert opp.page(world.store, project.key)["next_ms"] == start + hour
    # The passes before then are not the round's: the large call is not repeated.
    clock["now"] = start + hour - 1
    assert not opp.due(world.store, project.key, clock["now"])
    assert not await run(world, project, threads)
    assert model.kinds() == ["propose", "check"]
    # Again, twice in a row: the wait doubles, and never grows beyond a day.
    clock["now"] = start + hour
    with pytest.raises(CapacityDeferred):
        await run(world, project, threads)
    assert opp.deferred(world.store, project.key) == {"at_ms": clock["now"] + 2 * hour, "times": 2}
    waits = []
    for _ in range(6):
        clock["now"] = opp.deferred(world.store, project.key)["at_ms"]
        with pytest.raises(CapacityDeferred):
            await run(world, project, threads)
        waits.append(opp.deferred(world.store, project.key)["at_ms"] - clock["now"])
    assert waits == [4 * hour, 8 * hour, 16 * hour, day, day, day]
    waited = opp.deferred(world.store, project.key)
    assert (waited["at_ms"] - clock["now"], waited["times"]) == (day, 8)
    # A round that finishes ends the wait.
    model.check = lambda kind, data: passes_all(data)
    clock["now"] = waited["at_ms"]
    assert await run(world, project, threads)
    assert opp.deferred(world.store, project.key) == {}
    assert opp.last_round(world.store, project.key)["written"] == 1
    assert opp.page(world.store, project.key)["next_ms"] == clock["now"] + 7 * day
    # The next round that cannot finish waits an hour again, not a day.
    clock["now"] += 7 * day
    model.check = gone
    with pytest.raises(CapacityDeferred):
        await run(world, project, threads)
    assert opp.deferred(world.store, project.key)["times"] == 1


async def test_a_round_no_seat_finishes_backs_research_off_and_discovery_takes_the_next_pass(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    model.propose = gone  # a local model that cannot finish the proposal in time
    folio = world.folio
    await folio._research_step(project)
    assert model.kinds() == ["propose"]
    assert world.store.meta(f"research.failures.{project.key}") == "1"
    assert int(world.store.meta(f"research.retry.{project.key}", "0")) > opp.now_ms()
    assert folio._research_wait == "retry"
    # The next research pass is a discovery, not the same round again.
    await folio._research_step(project)
    assert "propose" not in model.kinds()[1:]
    assert ("other", {"system": inv.QUESTION[:80]}) in model.calls[1:]
    assert world.store.meta(f"research.failures.{project.key}") == "0"


async def test_a_free_seat_that_cannot_finish_backs_off_while_the_other_is_the_persons(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, _threads = await ready(world, tmp_path)
    seats = [brain.Seat("sub", None, "subscription"), brain.Seat("local", None, "local")]
    monkeypatch.setattr(brain, "seats", lambda config: list(seats))
    monkeypatch.setattr(brain, "available", lambda config: True)
    asked: list[tuple[str, str]] = []

    async def ask_seat(seat: brain.Seat, system: str, prompt: str, **kwargs: Any) -> str | None:
        kind = "propose" if system.startswith(opp.PROPOSE) else system[:40]
        asked.append((seat.provider, kind))
        # The local model cannot write the proposal in time; it answers the rest.
        return None if kind == "propose" else "{}"

    def busy() -> set[str]:
        return {"sub"}  # the person codes on their subscription the whole time

    monkeypatch.setattr(brain, "ask_seat", ask_seat)
    world.folio._research.occupied_seats = busy
    world.folio._research.opportunities.occupied_seats = busy
    folio = world.folio
    await folio._research_step(project)
    assert asked == [("local", "propose")]
    # Not the person's need of the seat: the free seat failed, so research backs off
    # and the round waits, as when no seat answered at all.
    assert world.store.meta(f"research.failures.{project.key}") == "1"
    assert int(world.store.meta(f"research.retry.{project.key}", "0")) > opp.now_ms()
    assert folio._research_wait == "retry"
    assert opp.deferred(world.store, project.key)["times"] == 1
    # The passes after it are discoveries, not the same large call again.
    for _ in range(3):
        await folio._research_step(project)
    kinds = [kind for _seat, kind in asked]
    assert kinds.count("propose") == 1
    assert kinds.count(inv.QUESTION[:40]) == 3
    assert {seat for seat, _kind in asked} == {"local"}


async def test_the_person_taking_the_seat_mid_round_stores_nothing_and_leaves_the_round_due(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "remove", "drop columns", field="x")]
    }

    def taken(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        raise ForegroundActive("foreground work occupies research capacity")

    model.check = taken
    with pytest.raises(ForegroundActive):
        await run(world, project, threads)
    assert opp.candidates(world.store, project.key) == []
    assert opp.last_round(world.store, project.key) == {}
    # Not a round that could not finish: it runs as soon as the person is done.
    assert opp.deferred(world.store, project.key) == {}
    assert opp.due(world.store, project.key, opp.now_ms())


async def test_a_proposal_that_cannot_be_read_is_not_counted_as_a_round_and_runs_again(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    clock = {"now": 10**13}
    monkeypatch.setattr(opp, "now_ms", lambda: clock["now"])
    answers = [
        "Sorry, I cannot help with that.",
        # Cut off at its budget.
        '{"candidates": [{"source": "transfer", "move": "remove", "job": "drop col',
    ]
    asked: list[str] = []

    async def model(system: str, prompt: str, max_tokens: int) -> str:
        asked.append(system[:40])
        return answers.pop(0)

    monkeypatch.setattr(brain, "_override", model)
    assert await run(world, project, threads)  # a model was asked: research's slot is taken
    assert opp.last_round(world.store, project.key) == {}
    assert opp.candidates(world.store, project.key) == []
    assert opp.page(world.store, project.key)["round"] is None
    assert opp.deferred(world.store, project.key) == {
        "at_ms": clock["now"] + opp.RETRY_MS,
        "times": 1,
    }
    assert not opp.due(world.store, project.key, clock["now"])
    clock["now"] += opp.RETRY_MS
    assert await run(world, project, threads)
    assert opp.last_round(world.store, project.key) == {}
    assert opp.deferred(world.store, project.key)["times"] == 2
    assert asked == [opp.PROPOSE[:40]] * 2  # nothing was judged
    # A readable answer that proposes nothing is a round, and ends the wait.
    proposes = Model(monkeypatch)
    clock["now"] = opp.deferred(world.store, project.key)["at_ms"]
    assert await run(world, project, threads)
    assert proposes.kinds() == ["propose"]
    assert opp.last_round(world.store, project.key)["written"] == 0
    assert opp.deferred(world.store, project.key) == {}


async def test_a_judgement_that_cannot_be_read_is_not_a_round_and_its_ideas_come_again(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    clock = {"now": 10**13}
    monkeypatch.setattr(opp, "now_ms", lambda: clock["now"])
    ideas = [
        cand("transfer", "transfer", "plan cards like a flight roster", field="aviation"),
        cand("need", "automate", "carry unfinished cards over", refs=["thread:1"]),
        cand("transfer", "serve", "hand a board over at shift change", field="nursing"),
    ]
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {"candidates": ideas}
    numbers_as_text = {
        "verdicts": [
            {"candidate": str(n), "limits": [{"limit": "1", "crosses": False}]} for n in (1, 2, 3)
        ]
    }
    unreadable = ["I checked them all; none crosses a limit.", json.dumps(numbers_as_text)]
    judge = brain._override
    assert judge is not None

    async def ask(system: str, prompt: str, max_tokens: int) -> str:
        if system.startswith(opp.CHECK) and unreadable:
            model.calls.append(("check", json.loads(prompt)))
            return unreadable.pop(0)
        return await judge(system, prompt, max_tokens)

    monkeypatch.setattr(brain, "_override", ask)
    assert await run(world, project, threads)  # a model was asked: research's slot is taken
    # Asked once more, then the round could not finish: nothing stored, nothing counted.
    assert model.kinds() == ["propose", "check", "check"]
    assert opp.candidates(world.store, project.key) == []
    assert opp.last_round(world.store, project.key) == {}
    assert opp.page(world.store, project.key)["round"] is None
    start = clock["now"]
    assert opp.deferred(world.store, project.key) == {"at_ms": start + opp.RETRY_MS, "times": 1}
    assert not opp.due(world.store, project.key, start + opp.RETRY_MS - 1)
    # An hour later, not a week, the judge reads; the same ideas are new, not duplicates.
    clock["now"] = start + opp.RETRY_MS
    assert await run(world, project, threads)
    assert sorted(p["job"] for p in opp.chosen(world.store, project.key)) == sorted(
        idea["job"] for idea in ideas
    )
    assert opp.last_round(world.store, project.key)["duplicate"] == 0
    assert opp.deferred(world.store, project.key) == {}


async def test_a_proposal_none_of_whose_entries_can_be_read_is_not_a_round(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    monkeypatch.setattr(opp, "now_ms", lambda: 10**13)
    model = Model(monkeypatch)
    # Every entry names a move there is not: as unreadable as prose.
    model.propose = lambda kind, data: {
        "candidates": [
            {"source": source, "move": "automation", "job": f"{source} job", "text": "It does."}
            for source in opp.SOURCES
        ]
    }
    assert await run(world, project, threads)
    assert model.kinds() == ["propose"]
    assert opp.last_round(world.store, project.key) == {}
    assert opp.candidates(world.store, project.key) == []
    assert opp.deferred(world.store, project.key) == {"at_ms": 10**13 + 3_600_000, "times": 1}


async def test_a_round_that_fails_while_it_is_written_leaves_nothing(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    conn, lock = world.store.database()
    with lock:  # the disk fills up as the round's summary is written, after its rows
        conn.execute(
            "CREATE TRIGGER full BEFORE INSERT ON meta WHEN NEW.key LIKE 'opportunities.round.%'"
            " BEGIN SELECT RAISE(ABORT, 'database or disk is full'); END"
        )
        conn.commit()
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", "plan cards like a flight roster", field="x")]
    }
    with pytest.raises(sqlite3.DatabaseError):
        await run(world, project, threads)
    # The loop's next write (research backs off) commits whatever was left open.
    world.store.set_meta(f"research.failures.{project.key}", "1")
    with lock:
        conn.execute("DROP TRIGGER full")
        conn.commit()
    on_disk = sqlite3.connect(str(world.store.path))
    try:
        (count,) = on_disk.execute("SELECT COUNT(*) FROM opportunities").fetchone()
    finally:
        on_disk.close()
    assert count == 0
    assert opp.last_round(world.store, project.key) == {}
    assert opp._earlier(world.store, project.key) == []


class OnTheLoop:
    """``folio.db``'s connection, noting every statement run on the event loop's thread."""

    def __init__(self, conn: sqlite3.Connection, seen: list[str]) -> None:
        self._conn, self._seen = conn, seen

    def _note(self, what: str) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # a worker thread: off the loop
        self._seen.append(f"{what} ({threading.current_thread().name})")

    def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
        self._note(sql[:60])
        return self._conn.execute(sql, *args)

    def executemany(self, sql: str, *args: Any) -> sqlite3.Cursor:
        self._note(sql[:60])
        return self._conn.executemany(sql, *args)

    def executescript(self, sql: str) -> sqlite3.Cursor:
        self._note(sql[:60])
        return self._conn.executescript(sql)

    def commit(self) -> None:
        self._note("commit")
        self._conn.commit()

    def __enter__(self) -> sqlite3.Connection:
        return self._conn.__enter__()

    def __exit__(self, *exc: Any) -> Any:
        return self._conn.__exit__(*exc)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


async def test_a_round_reads_writes_and_measures_off_the_event_loop(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, refs, _search, threads = await ready(world, tmp_path)
    seen: list[str] = []
    monkeypatch.setattr(world.store, "_conn", OnTheLoop(world.store._conn, seen))
    words = capabilities._words

    def counted(text: str) -> frozenset[str]:
        try:
            asyncio.get_running_loop()
            seen.append(f"words of {text!r}")
        except RuntimeError:
            pass  # a worker thread: off the loop
        return words(text)

    monkeypatch.setattr(capabilities, "_words", counted)
    model = Model(monkeypatch)
    relay = "sync boards through a hosted relay"
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", relay, field="aviation"),
            cand("transfer", "serve", "export boards to a file", field="print"),
            cand("need", "automate", "move finished cards to the archive", refs=["thread:1"]),
        ]
    }
    model.check = lambda kind, data: crossing(data, {relay: 1})
    model.reshape = lambda kind, data: {
        "candidates": [{"candidate": 1, "job": "sync boards between laptops", "text": "Direct."}]
    }
    assert await run(world, project, threads)
    # The database and the word measure were only ever used from worker threads.
    assert seen == []
    summary = opp.last_round(world.store, project.key)
    assert (summary["written"], summary["duplicate"], summary["reshaped"]) == (3, 1, 1)


def test_the_numbers_are_the_ones_docs_folio_md_states() -> None:
    day = 86_400_000
    assert (opp.PER_SOURCE, opp.ROUND_CANDIDATES, opp.PASS_ON) == (6, 24, 3)
    assert (opp.MAX_TEXT_CHARS, opp.MAX_JOB_CHARS, opp.MAX_FIELD_CHARS, opp.MAX_REFS) == (
        320, 160, 80, 8,
    )  # fmt: skip
    assert opp.MIN_DISTANCE == 0.4
    assert (opp.ROUND_EVERY_MS, opp.RETRY_MS, opp.RETRY_MAX_MS) == (7 * day, 3_600_000, day)
    assert (opp.NEED_ITEMS, opp.NOTICED_TIMES) == (20, 2)
    assert (opp.MAP_SHOWN, opp.EARLIER_SHOWN, opp.READING_CHARS) == (60, 40, 2_000)
    assert (opp.PAGE_ROWS, opp.WHY_CHARS, opp.CHECK_PAIRS) == (60, 240, 48)
    assert (opp.ANSWER_BASE_TOKENS, opp.PROPOSE_TOKENS_PER_CANDIDATE) == (600, 340)
    assert (opp.CHECK_TOKENS_PER_PAIR, opp.RESHAPE_TOKENS_PER_CANDIDATE) == (140, 200)
    assert opp.PROPOSE_MAX_TOKENS == 8_760


async def test_a_round_runs_once_a_week_never_with_a_full_queue_nor_an_unfinished_map(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    assert not await run(world, project, threads, room=0)
    # Nor for a project Folio cannot work on now (its folder or repository is gone).
    assert not await run(world, dataclasses.replace(project, blocked="folder missing"), threads)
    status = world.store.meta(f"capabilities.status.{project.key}")
    world.store.set_meta(
        f"capabilities.status.{project.key}", json.dumps({**json.loads(status), "sorted": 3})
    )
    assert not await run(world, project, threads)
    # Nor for a map never built: no revision surveyed, nothing sorted of nothing.
    for never_built in ("", json.dumps({"revision": "", "sorted": 0, "of": 0})):
        world.store.set_meta(f"capabilities.status.{project.key}", never_built)
        assert not await run(world, project, threads)
    world.store.set_meta(f"capabilities.status.{project.key}", status)
    assert model.calls == []
    assert await run(world, project, threads)
    assert model.kinds() == ["propose"]  # no candidate came back: nothing to judge
    first = opp.last_round(world.store, project.key)
    assert first["written"] == 0
    assert not await run(world, project, threads)  # within the week
    later = first["at_ms"] + 7 * 86_400_000
    monkeypatch.setattr(opp, "now_ms", lambda: later - 1)
    assert not await run(world, project, threads)
    monkeypatch.setattr(opp, "now_ms", lambda: later)
    assert await run(world, project, threads)
    assert model.kinds() == ["propose", "propose"]
    assert opp.page(world.store, project.key)["next_ms"] == later + 7 * 86_400_000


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
    # A subject research once noted that is no public subject name is never read.
    world.store.start_investigation(
        Investigation(new_id(), key, "How does Globex plan?", "", "closed", {"subject": "Globex"})
    )
    assert opp._subject(world.store, key) in sources.SUBJECTS
    world.store.start_investigation(
        Investigation(
            new_id(), key, "How do teams test?", "", "closed", {"subject": "software testing"}
        )
    )
    assert sources.SUBJECTS.index("software testing") > 0  # not the one chosen anyway
    assert opp._subject(world.store, key) == "software testing"
    # Only this project's research counts: the first project reads on down the list.
    assert search.asked == list(sources.SUBJECTS[:3])
    assert opp._subject(world.store, project.key) == sources.SUBJECTS[3]


async def test_week_by_week_the_subject_read_longest_ago_comes_next_by_its_last_reading(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With two subjects research chose, the rounds take turns: a subject read twice
    counts from its last reading, not its first."""
    project, _refs, search, threads = await ready(world, tmp_path)
    first, second = "accessibility", "software testing"
    for subject in (first, second):
        asked = f"About {subject}?"
        question = Investigation(new_id(), project.key, asked, "", "closed", {"subject": subject})
        world.store.start_investigation(question)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {"candidates": []}
    read: list[str] = []
    for week in range(4):
        monkeypatch.setattr(opp, "now_ms", lambda week=week: 10**13 + week * opp.ROUND_EVERY_MS)
        assert await run(world, project, threads)
        read.append(opp.last_round(world.store, project.key)["subject"])
    assert search.asked == read
    # Each once (research chose them in the same moment: either may come first), then
    # the same turns again.
    assert sorted(read[:2]) == [first, second] and read[2:] == read[:2]


# ------------------------------------------------------------------ in research and on the page


async def test_the_round_is_researchs_second_kind_of_investigation_and_the_page_counts_it(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", "export boards to a file", field="print"),
            cand("transfer", "transfer", "hand a board over at shift change", field="nursing"),
            cand("transfer", "serve", "plan cards like a flight roster", field="aviation"),
        ]
    }
    engine = world.folio._research
    await engine.step(project, threads, room=8, team=no_team)
    assert model.kinds() == ["propose", "check"]
    # The next pass, with the round done for the week, is an ordinary discovery.
    await engine.step(project, threads, room=8, team=no_team)
    assert model.kinds()[2:] == ["other"]
    assert model.calls[2][1]["system"] == inv.QUESTION[:80]
    # A project that is switched off is not on the page.
    other = sandbox(tmp_path / "other", name="other")
    off = world.add(other, threads=1)
    await world.folio.sync()
    world.store.set_project(off, choice="off")
    overview = await world.folio.overview()
    assert [p["project"] for p in overview["opportunities"]] == [project.key]
    (shown,) = overview["opportunities"]
    assert shown["round"]["written"] == 3
    assert (shown["round"]["chosen"], shown["round"]["duplicate"]) == (2, 1)
    # The chosen first, best first; then the rest in the order written.
    assert [row["state"] for row in shown["candidates"]] == ["chosen", "chosen", "duplicate"]
    assert [row["rank"] for row in shown["candidates"]] == [1, 2, 0]
    assert shown["candidates"][2]["title"] == "export boards to a file"
    first = shown["round"]["id"]
    # A week later the page carries the newest round only.
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    model.propose = lambda kind, data: {
        "candidates": [cand("need", "remove", "stop copying the weekly report", refs=["thread:1"])]
    }
    assert await run(world, project, threads)
    page = opp.page(world.store, project.key)
    assert page["round"]["id"] != first
    assert [row["title"] for row in page["candidates"]] == ["stop copying the weekly report"]


async def no_team() -> list[str]:
    return []


async def test_the_round_waits_while_research_has_a_step_or_an_idea_to_take(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    engine = world.folio._research
    # An idea that still waits is adopted into research first: that is the pass.
    world.store.add_proposal(
        Proposal(
            id=new_id(),
            project=project.key,
            source="model",
            kind="feature",
            title="Print a board",
            prompt="Print a board on paper.",
            dedupe="idea:print",
        )
    )
    await engine.step(project, threads, room=8, team=no_team)
    assert model.calls == []
    (adopted,) = world.store.investigations(project.key, active=True)
    # An investigation with a step to take takes it.
    await engine.step(project, threads, room=8, team=no_team)
    assert "propose" not in model.kinds() and model.kinds()
    assert opp.last_round(world.store, project.key) == {}
    # Once research has nothing else to take, the round takes the pass.
    world.store.advance_investigation(adopted, "closed")
    await engine.step(project, threads, room=8, team=no_team)
    assert model.kinds()[-1] == "propose"


async def test_a_reshaping_none_of_whose_entries_can_be_read_is_not_a_round(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    clock = {"now": 10**13}
    monkeypatch.setattr(opp, "now_ms", lambda: clock["now"])
    relay, cloud = "sync boards through a hosted relay", "keep every board in our cloud"
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", relay, field="aviation"),
            cand("transfer", "serve", cloud, field="banking"),
        ]
    }
    model.check = lambda kind, data: crossing(data, {relay: 1, cloud: 1})

    def as_text(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "candidates": [
                {"candidate": str(c["candidate"]), "job": "sync boards between laptops",
                 "text": "The board travels over the site's own network."}
                for c in data["candidates"]
            ]
        }  # fmt: skip

    model.reshape = as_text
    assert await run(world, project, threads)
    assert model.kinds() == ["propose", "check", "reshape"]
    # Every entry is there and none can be read: no answer that left them all out.
    assert opp.candidates(world.store, project.key) == []
    assert opp.last_round(world.store, project.key) == {}
    assert opp.deferred(world.store, project.key) == {"at_ms": 10**13 + 3_600_000, "times": 1}
    # One entry that can be read: that one is reshaped, the other refusal is final.
    clock["now"] += 3_600_000

    def one_of_two(kind: str, data: dict[str, Any]) -> dict[str, Any]:
        answer = as_text(kind, data)
        answer["candidates"][1]["candidate"] = 2
        return answer

    model.reshape = one_of_two
    assert await run(world, project, threads)
    found = rows(world, project)
    assert found[relay].reason["final"] is True and "reshaped_into" not in found[relay].reason
    assert found[cloud].reason["reshaped_into"] == found["sync boards between laptops"].id


@pytest.mark.parametrize(
    "declined",
    [
        {"candidate": 1, "job": "", "text": ""},
        {"candidate": 1, "job": None, "text": None, "why": "It needs a server."},
        {"candidate": 1},
        {"candidate": 1, "job": "  ", "text": "\n"},
    ],
    ids=["empty", "null", "out", "blank"],
)
async def test_a_reshaping_declined_by_its_number_leaves_the_refusal_final_and_is_a_round(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, declined: dict[str, Any]
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    relay, roster = "sync boards through a hosted relay", "plan cards like a flight roster"
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", relay, field="aviation"),
            cand("transfer", "combine", roster, field="aviation"),
        ]
    }
    model.check = lambda kind, data: crossing(data, {relay: 1})
    model.reshape = lambda kind, data: {"candidates": [declined]}
    assert await run(world, project, threads)
    assert model.kinds() == ["propose", "check", "reshape"]
    # Declined as if left out: the refusal is final with its limit named, the
    # candidate that passed is kept, and the round is stored with no wait.
    found = rows(world, project)
    assert found[relay].state == "refused" and "reshaped_into" not in found[relay].reason
    assert found[relay].reason["code"] == "limit" and found[relay].reason["limit"] == LIMITS[0]
    assert found[relay].reason["final"] is True
    assert found[roster].state == "chosen"
    assert set(found) == {relay, roster}
    summary = opp.last_round(world.store, project.key)
    assert (summary["written"], summary["refused"], summary["chosen"]) == (2, 1, 1)
    assert (summary["reshaped"], summary["unreadable"]) == (0, 0)
    assert opp.deferred(world.store, project.key) == {}


async def test_a_reshaping_entry_neither_a_reshaping_nor_a_decline_is_counted_and_final(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    jobs = [
        "sync boards through a hosted relay",
        "keep every board in our cloud",
        "store boards on our own server",
    ]
    local = "sync boards between laptops"
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", job, field="aviation") for job in jobs]
    }
    model.check = lambda kind, data: crossing(data, dict.fromkeys(jobs, 1))
    model.reshape = lambda kind, data: {
        "candidates": [
            {"candidate": 1, "job": "sync boards over the office network", "text": ""},
            {"candidate": 2, "job": 5, "text": None},
            {"candidate": 3, "job": local, "text": "Over the site's own network."},
            # Placed by no number: counted, and no refusal is reshaped by them.
            {"candidate": "1", "job": local, "text": "Again."},
            {"candidate": 4, "job": local, "text": "Again."},
            "a reshaping in prose",
        ]
    }
    assert await run(world, project, threads)
    found = rows(world, project)
    for job in jobs[:2]:
        assert found[job].reason["code"] == "limit" and found[job].reason["limit"] == LIMITS[0]
        assert found[job].reason["final"] is True and "reshaped_into" not in found[job].reason
    assert found[jobs[2]].reason["reshaped_into"] == found[local].id
    assert set(found) == {*jobs, local}
    summary = opp.last_round(world.store, project.key)
    assert (summary["written"], summary["reshaped"], summary["unreadable"]) == (3, 1, 5)
    assert opp.deferred(world.store, project.key) == {}


@pytest.mark.parametrize(
    "entry",
    [
        {"candidate": "1", "job": "", "text": ""},
        {"candidate": True, "job": "sync boards between laptops", "text": "Peer to peer."},
        {"candidate": 1.0, "job": "sync boards between laptops", "text": "Peer to peer."},
        {"candidate": 0, "job": "sync boards between laptops", "text": "Peer to peer."},
        {"candidate": 2, "job": "sync boards between laptops", "text": "Peer to peer."},
        "sync boards between laptops",
    ],
    ids=["text", "bool", "float", "zero", "unknown", "prose"],
)
async def test_a_reshaping_whose_entries_name_no_refused_candidate_is_not_a_round(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: Any
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    monkeypatch.setattr(opp, "now_ms", lambda: 10**13)
    relay = "sync boards through a hosted relay"
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", relay, field="aviation")]
    }
    model.check = lambda kind, data: crossing(data, {relay: 1})
    model.reshape = lambda kind, data: {"candidates": [entry, entry]}
    assert await run(world, project, threads)
    assert model.kinds() == ["propose", "check", "reshape"]
    assert opp.candidates(world.store, project.key) == []
    assert opp.last_round(world.store, project.key) == {}
    assert opp.deferred(world.store, project.key) == {"at_ms": 10**13 + 3_600_000, "times": 1}


async def test_each_project_has_its_own_week_its_own_wait_and_its_own_subjects(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one, _refs, _search, threads = await ready(world, tmp_path, name="one")
    two, _refs, search, _threads = await ready(world, tmp_path, name="two")
    harvest = "weigh the cards of a board like a harvest"
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", harvest, field="farming")]
    }
    assert await run(world, one, threads)
    stamp = opp.now_ms()
    assert not opp.due(world.store, one.key, stamp) and opp.due(world.store, two.key, stamp)
    assert await run(world, two, threads)
    # Each reads the subject it read longest ago, and an idea of another project is
    # no duplicate here.
    assert search.asked == [sources.SUBJECTS[0], sources.SUBJECTS[0]]
    assert [row.state for row in opp.candidates(world.store, two.key)] == ["chosen"]
    # A week later the second project's round cannot be read: it waits, the first not.
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    model.propose = lambda kind, data: {"candidates": "a list, in prose"}
    assert await run(world, two, threads)
    assert opp.deferred(world.store, two.key)["times"] == 1
    assert opp.deferred(world.store, one.key) == {}
    model.propose = lambda kind, data: {"candidates": []}
    assert await run(world, one, threads)
    assert opp.last_round(world.store, one.key)["at_ms"] == 10**15
    assert search.asked[-1] == sources.SUBJECTS[1]


def free_local_seat(monkeypatch: pytest.MonkeyPatch) -> None:
    """One local seat, answered by the scripted model, whoever asks it."""
    monkeypatch.setattr(brain, "seats", lambda config: [brain.Seat("local", None, "local")])
    monkeypatch.setattr(brain, "available", lambda config: True)
    answer = brain._override
    assert answer is not None

    async def ask_seat(seat: brain.Seat, system: str, prompt: str, **kwargs: Any) -> str:
        return await answer(system, prompt, int(kwargs["max_tokens"]))

    monkeypatch.setattr(brain, "ask_seat", ask_seat)


async def test_the_loop_hands_the_round_the_persons_seats_the_room_in_the_queue_and_threads(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the loop's own research pass, as the app wires it: the seats the person's
    sessions hold, the room of the build queue and the person's coding threads."""
    from dodaios.folio.loop import Folio

    project, _refs, search, _threads = await ready(world, tmp_path)
    busy: set[str] = {"*"}
    folio = Folio(
        world.deps,
        library_projects=world.folio._library_projects,
        library_threads=world.folio._library_threads,
        team_talk=world.folio._team_talk,
        occupied_seats=lambda: busy,
    )
    await folio.sync()
    folio._research.read = search
    folio._research.opportunities.noticed = lambda: []
    model = Model(monkeypatch)
    free_local_seat(monkeypatch)
    # Every seat is the person's: no round asks a model.
    await folio._research_step(project)
    assert "propose" not in model.kinds()
    assert folio._research_wait == "capacity"
    # A free seat, but eight proposals wait in the build queue: no round either.
    busy.clear()
    waiting = [
        world.store.add_proposal(
            Proposal(
                id=new_id(), project=project.key, source="scout", kind="fix",
                title=f"Fix number {n}", prompt="Fix it.", dedupe=f"scout:{n}",
            )
        )
        for n in range(8)
    ]  # fmt: skip
    await folio._research_step(project)
    assert "propose" not in model.kinds()
    assert opp.last_round(world.store, project.key) == {}
    # With room in the queue the round runs, shown the person's own coding threads.
    for proposal in waiting:
        assert proposal is not None
        world.store.update_proposal(proposal.id, state="declined")
    await folio._research_step(project)
    asked = folio._asked[project.key]
    assert asked and "propose" in model.kinds()
    need = model.data("propose")["need"]
    assert [row["text"] for row in need if row["ref"].startswith("thread:")] == asked


class OffTheLoop:
    """Wraps blocking calls and notes each one made on the event loop's thread."""

    def __init__(self) -> None:
        self.on_loop: list[str] = []
        self.called: Counter[str] = Counter()

    def wrap(self, name: str, call: Callable[..., Any]) -> Callable[..., Any]:
        def noted(*args: Any, **kwargs: Any) -> Any:
            self.called[name] += 1
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return call(*args, **kwargs)  # a worker thread: off the loop
            self.on_loop.append(name)
            return call(*args, **kwargs)

        return noted


async def test_the_charter_the_seats_the_wait_the_counted_requests_and_github_are_read_off_the_loop(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    engine = world.folio._research.opportunities
    calls = OffTheLoop()
    monkeypatch.setattr(charter, "in_force", calls.wrap("in_force", charter.in_force))
    monkeypatch.setattr(engine, "seat_free", calls.wrap("seat_free", engine.seat_free))
    monkeypatch.setattr(engine, "noticed", calls.wrap("noticed", engine.noticed))
    monkeypatch.setattr(opp, "defer", calls.wrap("defer", opp.defer))
    for name in ("snapshot", "login"):
        monkeypatch.setattr(world.host, name, calls.wrap(name, getattr(world.host, name)))
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {"candidates": "a list, in prose"}  # waits: defer
    assert await run(world, project, threads)
    model.propose = lambda kind, data: {"candidates": []}
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    assert await run(world, project, threads)
    assert set(calls.called) == {"in_force", "seat_free", "noticed", "defer", "snapshot", "login"}
    assert calls.on_loop == []


class SlowSeat:
    """A local model on a CPU alone: it answers what the scripted model would, after
    reading its prompt and writing its answer at the slowest rates research waits for,
    or, when ``stopped``, never."""

    def __init__(self, answer: Callable[[str, str, int], Any], stopped: bool = False) -> None:
        self.answer, self.stopped = answer, stopped

    async def complete(self, request: Any) -> Any:
        from dodaios.core.protocols import BrainDelta
        from dodaios.folio import capacity

        system, prompt = request.system, str(request.messages[0].content)
        text = await self.answer(system, prompt, request.max_tokens)
        if self.stopped:
            await asyncio.Event().wait()
        read = (len(system) + len(prompt)) / capacity.PROMPT_CHARS_PER_TOKEN
        await asyncio.sleep(
            read / capacity.SLOW_READ_TOKENS_PER_S
            + len(text) / 3 / capacity.SLOW_WRITE_TOKENS_PER_S
        )
        yield BrainDelta(content=text)
        yield BrainDelta(finish_reason="stop")


async def test_a_round_finishes_on_a_slow_local_model_and_waits_when_it_stops(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every call may take what the slowest seat needs for its prompt and its whole
    budget, beyond the self-build loop's own limit: a CPU-only local model writes
    the proposal; one that stopped is given up after that time."""
    from dodaios.folio import capacity

    project, refs, _search, threads = await ready(world, tmp_path)
    # Time runs a thousand times faster: two minutes are 120 ms.
    monkeypatch.setattr(brain, "TIMEOUT_S", brain.TIMEOUT_S / 1_000)
    monkeypatch.setattr(capacity, "SLOW_READ_TOKENS_PER_S", capacity.SLOW_READ_TOKENS_PER_S * 1_000)
    monkeypatch.setattr(
        capacity, "SLOW_WRITE_TOKENS_PER_S", capacity.SLOW_WRITE_TOKENS_PER_S * 1_000
    )
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": twenty_four([refs[job] for job, _area in MAP[:2]])
    }
    seat = SlowSeat(brain._override)  # type: ignore[arg-type]
    monkeypatch.setattr(brain, "seats", lambda config: [brain.Seat("local", None, "local")])
    monkeypatch.setattr(brain, "available", lambda config: True)
    monkeypatch.setattr(brain, "_instantiate", lambda chosen: seat)
    world.folio._research.opportunities.occupied_seats = lambda: set()
    assert capacity.seconds_for("s", "p" * 3_000, 8_760) == pytest.approx(
        (120 + 3_001 / 3 / 20 + 8_760 / 5) / 1_000
    )
    assert await run(world, project, threads)
    assert model.kinds() == ["propose", "check"]
    assert opp.last_round(world.store, project.key)["written"] == 24
    # A seat that stopped answering is given up: the round waits.
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    seat.stopped = True
    with pytest.raises(CapacityDeferred):
        await run(world, project, threads)
    assert opp.deferred(world.store, project.key)["times"] == 1


async def test_each_call_may_take_the_time_its_own_prompt_and_budget_need(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The time a seat is given follows the call: its prompt and its own budget, the
    proposal's, each judgement's and the reshaping's, never one budget for all."""
    from dodaios.folio import capacity

    project, _refs, _search, threads = await ready(world, tmp_path)
    model = Model(monkeypatch)
    relay = "sync boards through a hosted relay"
    model.propose = lambda kind, data: {
        "candidates": [
            cand("transfer", "transfer", relay, field="aviation"),
            cand("need", "automate", "move finished cards to the archive", refs=["thread:1"]),
        ]
    }
    model.check = lambda kind, data: crossing(data, {relay: 1})
    model.reshape = lambda kind, data: {
        "candidates": [{"candidate": 1, "job": "sync boards between two laptops", "text": "P2P."}]
    }
    answer = brain._override
    assert answer is not None
    given: list[tuple[str, str, int, float | None]] = []

    async def ask_seat(
        seat: brain.Seat,
        system: str,
        prompt: str,
        *,
        max_tokens: int = 1_500,
        timeout_s: float | None = None,
    ) -> str:
        given.append((system, prompt, max_tokens, timeout_s))
        return await answer(system, prompt, max_tokens)

    monkeypatch.setattr(brain, "seats", lambda config: [brain.Seat("local", None, "local")])
    monkeypatch.setattr(brain, "available", lambda config: True)
    monkeypatch.setattr(brain, "ask_seat", ask_seat)
    world.folio._research.opportunities.occupied_seats = lambda: set()
    assert await run(world, project, threads)
    assert model.kinds() == ["propose", "check", "reshape", "check"]
    assert [tokens for _s, _p, tokens, _t in given] == [b for _kind, b in model.budgets]
    assert len({b for _kind, b in model.budgets}) == 4
    for system, prompt, tokens, seconds in given:
        assert seconds == capacity.seconds_for(system, prompt, tokens)


#: The table as the build before words and unmeasured distances wrote it.
OLD_TABLE = """
CREATE TABLE opportunities (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, round TEXT NOT NULL, n INTEGER NOT NULL,
    source TEXT NOT NULL, move TEXT NOT NULL, job TEXT NOT NULL, text TEXT NOT NULL,
    evidence TEXT NOT NULL DEFAULT '[]', detail TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '{}',
    reshaped_from TEXT NOT NULL DEFAULT '', distance REAL NOT NULL DEFAULT 1.0,
    rank INTEGER NOT NULL DEFAULT 0, created_ms INTEGER NOT NULL
);
CREATE INDEX opportunities_project ON opportunities(project, created_ms);
"""


async def test_a_table_an_earlier_build_wrote_keeps_its_rows_with_their_words(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    conn, lock = world.store.database()
    with lock:
        conn.executescript("DROP TABLE IF EXISTS opportunities;" + OLD_TABLE)
        conn.executemany(
            "INSERT INTO opportunities (id, project, round, n, source, move, job, text, state,"
            " reason, distance, created_ms) VALUES (?, ?, 'r1', ?, 'transfer', 'serve', ?, 't',"
            " ?, ?, ?, 1)",
            [
                ("a", project.key, 1, "plan cards like a flight roster", "passed", "{}", 0.7),
                ("b", project.key, 2, "drop the login", "refused", '{"code": "limit"}', 1.0),
            ],
        )
        conn.commit()
    assert [(row.id, row.distance) for row in opp.candidates(world.store, project.key)] == [
        ("a", 0.7), ("b", None),
    ]  # fmt: skip
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", "plan cards like a ship roster", field="x")]
    }
    assert await run(world, project, threads)
    newest = opp.last_round(world.store, project.key)["id"]
    (row,) = opp.candidates(world.store, project.key, round_id=newest)
    assert (row.state, row.reason["id"]) == ("duplicate", "a")


def test_a_rebuild_that_fails_half_way_leaves_the_earlier_table_whole_and_runs_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rebuild is one transaction: one that fails after the table was renamed and
    created again leaves the earlier table as it was, every row in it, and the next
    open rebuilds it."""
    conn, lock = world.store.database()
    job = "plan cards like a flight roster"
    with lock:
        conn.executescript("DROP TABLE IF EXISTS opportunities;" + OLD_TABLE)
        conn.execute(
            "INSERT INTO opportunities (id, project, round, n, source, move, job, text, state,"
            " distance, created_ms) VALUES ('a', 'p', 'r1', 1, 'transfer', 'serve', ?, 't',"
            " 'passed', 0.7, 1)",
            (job,),
        )
        conn.commit()
    split = capabilities._words

    def failing(text: str) -> frozenset[str]:
        raise OSError("the disk is full half way through the rebuild")

    monkeypatch.setattr(capabilities, "_words", failing)
    with pytest.raises(OSError, match="half way"):
        opp.candidates(world.store, "p")
    with lock:
        tables = [
            name
            for (name,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
                " AND name LIKE 'opportunities%' ORDER BY name"
            )
        ]
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(opportunities)")}
        kept = conn.execute("SELECT id, job, distance FROM opportunities").fetchall()
    assert tables == ["opportunities"] and "words" not in columns
    assert kept == [("a", job, 0.7)]
    monkeypatch.setattr(capabilities, "_words", split)
    assert [(row.id, row.distance) for row in opp.candidates(world.store, "p")] == [("a", 0.7)]
    assert opp._earlier(world.store, "p") == [("a", job, split(job))]


async def test_earlier_candidates_are_read_with_their_words_and_never_split_again(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _refs, _search, threads = await ready(world, tmp_path)
    jobs = natural_jobs(300, seed=3)
    opp._save(
        world.store,
        [
            opp.Candidate(
                id=f"e{n}", project=project.key, round="r1", n=n, source="transfer",
                move="transfer", job=job, text="t", state="passed", distance=0.5, created_ms=1,
            )
            for n, job in enumerate(jobs, 1)
        ],
        {"id": "r1", "project": project.key, "at_ms": 1},
    )  # fmt: skip
    split = capabilities._words
    asked: list[str] = []

    def counted(text: str) -> frozenset[str]:
        asked.append(text)
        return split(text)

    monkeypatch.setattr(capabilities, "_words", counted)
    earlier = opp._earlier(world.store, project.key)
    assert asked == []
    assert {key: words for key, _job, words in earlier} == {
        f"e{n}": split(job) for n, job in enumerate(jobs, 1)
    }
    model = Model(monkeypatch)
    model.propose = lambda kind, data: {
        "candidates": [cand("transfer", "transfer", "weigh cards like a harvest", field="x")]
    }
    asked.clear()
    monkeypatch.setattr(opp, "now_ms", lambda: 10**15)
    assert await run(world, project, threads)
    # The round's candidate and the map's three entries, not the 300 earlier jobs.
    assert len(asked) <= 3 + 4
