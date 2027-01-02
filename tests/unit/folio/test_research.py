"""Research can build a missing capability, abandon a duplicate, and measure its outcome."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from dodaios.core.protocols import BrainDelta, BrainRequest
from dodaios.core.trigger_context import CapacityDeferred
from dodaios.folio import capacity, sources
from dodaios.folio import investigate as inv
from dodaios.folio.research import Research
from dodaios.folio.store import FolioStore, Investigation, Proposal
from dodaios.self_build import brain
from tests.fakes.slow_model_server import SlowModelServer
from tests.unit.self_build.code_sandbox import git, sandbox

from .world import FakeThread, make_world


async def no_team() -> list[str]:
    return []


@pytest.mark.parametrize("exists", [True, False])
async def test_export_question_survives_restart_and_leads_to_one_or_zero_builds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exists: bool,
) -> None:
    world = make_world(tmp_path, monkeypatch)
    work = sandbox(tmp_path)
    git(work, "remote", "remove", "origin")
    base = "def export_chat(): return 'markdown'\n"
    export = "def export_thread(): return export_chat()\n"
    path = work / "actions.py"
    path.write_text(base + (export if exists else ""), encoding="utf-8")
    git(work, "add", ".")
    git(work, "commit", "-m", "Describe the available actions")
    key = world.add(work, threads=4)
    await world.folio.sync()
    await world.folio.confirm()
    await world.folio.set_project(key, mode=3)
    project = world.store.set_project(key, scouted_ms=10**15)
    assert project
    engine = world.folio._research
    question = "Can people export a coding thread?"
    seen: list[str] = []

    async def decide(instruction: str, data: Any) -> dict[str, Any]:
        seen.append(instruction)
        if instruction == inv.SELECT_SUBJECT or data.get("earlier"):
            return {}
        if instruction == inv.QUESTION:
            return {
                "question": question,
                "reason": "People export conversations.",
                "terms": ["export_chat", "export_thread"],
            }
        if instruction == inv.VERIFY:
            return {"supported": True, "reason": "Only ordinary chat is exported."}
        assert instruction == inv.DECIDE
        rows = [r for r in data["evidence"] if r["ref"].startswith("actions.py:")]
        assert rows
        present = next((r for r in rows if "def export_thread" in r["text"]), None)
        citation = present or rows[0]
        return {
            "decision": "close" if present else "build",
            "references": [{"ref": citation["ref"], "quote": citation["text"]}],
            "reason": "The thread action exists." if present else "Only chat has an export.",
            "proposal": {
                "title": "Export a thread",
                "prompt": "Make the thread exportable.",
                "kind": "feature",
                "level": 2,
                "size": "small",
                "objection": "The actions may already overlap.",
                "measure": "Count thread actions.",
            },
            "options": ["Share the chat exporter", "Add a dedicated exporter"],
            "overall_level": 3,
            "benefit": "Threads can be saved.",
            "stop": "Already possible.",
            "metric": {"path": "actions.py", "literal": "def export_thread", "direction": "more"},
        }

    monkeypatch.setattr(engine, "ask", decide)
    await engine.step(project, [], room=0, team=no_team)
    await engine.step(project, [], room=0, team=no_team)
    # A new service and database connection resume the recorded phase.
    reopened = FolioStore(world.store.path)
    world.deps.store = reopened
    engine = Research(world.deps)
    monkeypatch.setattr(engine, "ask", decide)
    try:
        await engine.step(project, [], room=0, team=no_team)
        item = reopened.investigations(key)[0]
        assert item.question == question
        if exists:
            assert item.state == "closed" and not reopened.proposals()
            assert inv.VERIFY not in seen
            return
        assert item.state == "verify"
        await engine.step(project, [], room=0, team=no_team)
        assert reopened.investigations(key)[0].state == "ready" and not reopened.proposals()
        await asyncio.gather(*(engine.step(project, [], room=1, team=no_team) for _ in range(2)))
        proposals = reopened.proposals()
        assert len(proposals) == 1
        proposal = proposals[0]
        assert proposal.level == 3 and world.folio.needs_seal(proposal, project, 1)

        def implement(thread: FakeThread, sid: str, turn: str) -> None:
            thread.write(sid, "actions.py", base + export)
            thread.say(sid, turn, "Implemented thread export.\nCHECK: python -m pytest -q")

        world.thread.script = [implement]
        await world.folio.seal(proposal.id)
        await world.folio.tick()
        await world.finish_runs()
        await world.folio.tick()
        await world.folio.close()
        await engine.step(project, [], room=0, team=no_team)
        result = reopened.investigations(key)[0]
        assert result.state == "measured"
        assert result.data["result"]["before"] == 0 and result.data["result"]["after"] == 1
    finally:
        reopened.close()


def test_stale_order_is_withdrawn_without_a_second_build(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "folio.db")
    item = Investigation("one", "project", "What helps?", "old", "ready", {"checked": "old"})
    assert store.start_investigation(item)
    order = Proposal("proposal", "project", "idea", "fix", "Repair it", "Make it work")
    assert store.advance_investigation(item, "building", order)
    assert not store.advance_investigation(item, "building", order)
    assert not store.revisit_if_stale(order, "old")
    assert store.revisit_if_stale(order, "updated")
    assert store.investigations("project")[0].state == "inspect"
    assert store.proposals()[0].state == "superseded"


async def test_source_passages_are_read_before_they_can_be_cited() -> None:
    url = sources.source_url("https://github.com/example/library/blob/main/README.md")
    assert url == "https://raw.githubusercontent.com/example/library/main/README.md"
    assert not sources.source_url("https://127.0.0.1/private")

    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="The reference implementation streams documents.",
            headers={"content-type": "text/plain"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        passage = await sources.read_source(client, url)
    records = [{"ref": url, "text": passage}]
    assert not inv.verified_refs([{"ref": url, "quote": "It is twice as fast."}], records)
    assert inv.verified_refs([{"ref": url, "quote": "streams documents"}], records)


async def test_busy_seat_yields_to_the_person_and_another_seat_can_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seats = [brain.Seat("first", None, "subscription"), brain.Seat("second", None, "local")]
    monkeypatch.setattr(brain, "seats", lambda config: seats)
    occupied: set[str] = set()
    cancelled = asyncio.Event()

    async def ask(seat: brain.Seat, *args: Any, **kwargs: Any) -> str:
        if seat.provider == "second":
            return "answer"
        occupied.add("first")
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
        return ""

    monkeypatch.setattr(brain, "ask_seat", ask)
    assert (
        await capacity.complete(None, "s", "p", occupied_seats=lambda: occupied, max_tokens=50)
        == "answer"
    )
    assert cancelled.is_set()
    with pytest.raises(capacity.ForegroundActive):
        await capacity.complete(None, "s", "p", occupied_seats=lambda: {"*"}, max_tokens=50)


async def test_a_free_seat_that_gives_nothing_fails_even_while_another_is_the_persons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seats = [brain.Seat("first", None, "subscription"), brain.Seat("second", None, "local")]
    monkeypatch.setattr(brain, "seats", lambda config: seats)
    asked: list[str] = []
    occupied: set[str] = set()
    taken: set[str] = set()

    async def ask(seat: brain.Seat, *args: Any, **kwargs: Any) -> str | None:
        asked.append(seat.provider)
        if seat.provider in taken:
            occupied.add(seat.provider)  # the person takes it while it thinks
            await asyncio.Event().wait()
        return None  # ran past its time, or answered nothing

    monkeypatch.setattr(brain, "ask_seat", ask)
    for busy, free in (("first", "second"), ("second", "first")):
        # One seat is the person's; the other was free and gave nothing. Waiting for the
        # person would only repeat the call the free seat could not answer.
        occupied.clear()
        occupied.add(busy)
        asked.clear()
        with pytest.raises(CapacityDeferred) as raised:
            await capacity.complete(None, "s", "p", occupied_seats=lambda: occupied, max_tokens=50)
        assert not isinstance(raised.value, capacity.ForegroundActive)
        assert asked == [free]
    # One seat is the person's and they take the other half way: only they stopped it.
    occupied.clear()
    occupied.add("first")
    taken.add("second")
    with pytest.raises(capacity.ForegroundActive):
        await capacity.complete(None, "s", "p", occupied_seats=lambda: occupied, max_tokens=50)
    # The only seat was free, and the person takes it half way: only they stopped it.
    seats.remove(seats[0])
    occupied.clear()
    with pytest.raises(capacity.ForegroundActive):
        await capacity.complete(None, "s", "p", occupied_seats=lambda: occupied, max_tokens=50)
    assert occupied == {"second"}


async def test_the_time_a_call_may_take_travels_with_it_to_the_seat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not only research's own wait: the request carries the time (``BrainRequest.
    timeout_s``), so the seat's connection or CLI waits as long instead of its default."""
    sent: list[BrainRequest] = []

    class Seat:
        async def complete(self, request: BrainRequest) -> AsyncIterator[BrainDelta]:
            sent.append(request)
            yield BrainDelta(content="answer")

    monkeypatch.setattr(brain, "seats", lambda config: [brain.Seat("local", None, "local")])
    monkeypatch.setattr(brain, "_instantiate", lambda seat: Seat())
    prompt = "p" * 3_000
    assert await capacity.complete(None, "s", prompt, occupied_seats=set, max_tokens=50) == "answer"
    assert [request.timeout_s for request in sent] == [capacity.seconds_for("s", prompt, 50)]


@pytest.mark.parametrize("provider", ["local-openai", "ollama"])
async def test_a_slow_local_seat_gets_its_whole_time_on_its_own_connection(
    monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    """A model on a CPU alone sends nothing while it reads the prompt. The time a call
    may take (``capacity.seconds_for``) reaches the real provider's own connection, so
    the seat is not given up when the provider's read limit (120 s, here 0.3 s) passes
    in silence."""
    monkeypatch.setattr(brain, "seats", lambda config: [brain.Seat(provider, "m", "local")])
    with SlowModelServer(silence_s=1.0) as server:
        server.install(monkeypatch, read_s=0.3)
        reply = await capacity.complete(None, "s", "p", occupied_seats=set, max_tokens=50)
        assert server.chats == 1
    assert reply == "answer"


def test_workflow_scenario_measures_actions_on_both_revisions(tmp_path: Path) -> None:
    from dodaios.folio.impact import compare_scenario
    from dodaios.folio.store import Project

    work = sandbox(tmp_path)
    project = Project("p", str(work))
    workflow = work / "workflow.py"
    workflow.write_text("steps = ['open', 'select', 'export']\n", encoding="utf-8")
    (work / "tests/test_workflow.py").write_text(
        "from workflow import steps\n"
        "def test_save():\n    print(f'MEASURE clicks={len(steps)}')\n    assert steps\n",
        encoding="utf-8",
    )
    git(work, "add", ".")
    git(work, "commit", "-m", "Record the current workflow")
    before = inv.revision(project)
    workflow.write_text("steps = ['export']\n", encoding="utf-8")
    git(work, "commit", "-am", "Shorten the workflow")
    metric = {"scenario": "tests/test_workflow.py::test_save", "key": "clicks", "direction": "less"}
    assert compare_scenario(project, before, inv.revision(project), metric) == (3, 1)
    assert git(work, "status", "--porcelain") == ""
    assert len(git(work, "worktree", "list").splitlines()) == 1


async def test_irrelevant_public_paper_does_not_create_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world(tmp_path, monkeypatch)
    world.store.sync_project(
        "p",
        folder=str(sandbox(tmp_path)),
        name="Calc",
        repo="",
        active=True,
        activity={},
        blocked="",
        has_tests=True,
    )
    project = world.store.project("p")
    assert project
    item = Investigation(
        "paper",
        "p",
        "Would vector search help?",
        inv.revision(project),
        "inspect",
        {
            "terms": ["def add"],
            "reason": "Check for a retrieval need.",
            "subject": "information retrieval",
        },
    )
    assert world.store.start_investigation(item)
    url = "https://arxiv.org/pdf/example"

    async def read(subject: str) -> list[dict[str, Any]]:
        return [{"url": url, "text": "The method requires a vector index."}]

    engine = Research(world.deps, read=read)

    async def decide(instruction: str, data: Any) -> dict[str, Any]:
        return {
            "decision": "close",
            "reason": "The calculator has no retrieval workflow.",
            "references": [{"ref": url, "quote": "requires a vector index"}],
        }

    monkeypatch.setattr(engine, "ask", decide)
    for _ in range(3):
        await engine.step(project, [], room=0, team=no_team)
    final = world.store.investigations("p")[0]
    assert final.state == "closed" and final.data["references"][0]["ref"] == url
    assert not world.store.proposals()


def test_cleanup_reduces_the_recorded_duplication(tmp_path: Path) -> None:
    from dodaios.folio.store import Project

    work = sandbox(tmp_path)
    project = Project("p", str(work))
    file = work / "commands.py"
    file.write_text("first = 'repeat'\nsecond = 'repeat'\n", encoding="utf-8")
    git(work, "add", ".")
    git(work, "commit", "-m", "Capture duplication")
    baseline = inv.revision(project)
    file.write_text("first = second = 'repeat'\n", encoding="utf-8")
    git(work, "commit", "-am", "Consolidate definitions")
    metric = {"path": "commands.py", "literal": "'repeat'", "direction": "less"}
    assert inv.measure(project, baseline, metric) == 2
    assert inv.measure(project, inv.revision(project), metric) == 1


async def test_capacity_passes_rotate_projects_and_continue_on_the_same_day(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = make_world(tmp_path, monkeypatch)
    keys = [world.add(sandbox(tmp_path / name), name=name, threads=4) for name in ("A", "B")]
    await world.folio.sync()
    await world.folio.confirm()
    for key in keys:
        world.store.set_project(key, scouted_ms=10**15)
        for i in range(8):
            world.store.add_proposal(Proposal("", key, "scout", "test", str(i), "test"))
    order = []

    async def inspect(project: Any, threads: Any, *, room: int, team: Any) -> None:
        assert room == 0
        order.append(project.key)

    monkeypatch.setattr(world.folio._research, "step", inspect)
    for _ in range(3):
        await world.folio.tick()
        assert world.folio._research_task
        await world.folio._research_task
    assert order == [*keys, keys[0]]
    await world.folio.pause(True)
    await world.folio.tick()
    assert len(order) == 3


async def test_paper_is_read_before_an_outside_in_question_is_chosen(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = make_world(tmp_path, monkeypatch)
    work = sandbox(tmp_path)
    world.store.sync_project(
        "p",
        folder=str(work),
        name="Library",
        repo="",
        active=True,
        activity={},
        blocked="",
        has_tests=True,
    )
    project = world.store.project("p")
    assert project
    previous = Investigation(
        "prior", "p", "Prior local question", inv.revision(project), "closed", {"outside_in": False}
    )
    assert world.store.start_investigation(previous)

    async def read(subject: str) -> list[dict[str, Any]]:
        assert subject == "information retrieval"
        return [{"url": "https://arxiv.org/pdf/example", "text": "The index can be streamed."}]

    engine = Research(world.deps, read=read)

    async def ask(instruction: str, data: Any) -> dict[str, Any]:
        if instruction == inv.SELECT_SUBJECT:
            return {"subject": "information retrieval"}
        assert instruction == inv.QUESTION and "streamed" in data["public_readings"][0]["text"]
        return {
            "question": "Could streaming reduce peak memory?",
            "reason": "The index grows.",
            "terms": ["index", "stream"],
        }

    monkeypatch.setattr(engine, "ask", ask)
    await engine.step(project, [], room=0, team=no_team)
    assert world.store.investigations("p", active=True)[0].data["sources"][0]["text"]


def test_legacy_idea_is_adopted_once_and_an_approved_order_is_preserved(tmp_path: Path) -> None:
    store = FolioStore(tmp_path / "ledger.db")
    idea = Proposal(
        "idea", "proj", "idea", "prototype", "Export", "Save a file", dedupe="idea:export", level=3
    )
    approved = Proposal(
        "approved",
        "proj",
        "idea",
        "feature",
        "Build",
        "Build",
        dedupe="idea:build",
        sealed=True,
        state="queued",
    )
    store.add_proposal(idea)
    store.add_proposal(approved)
    assert store.adopt_idea(idea, "head")
    assert not store.adopt_idea(idea, "head") and not store.adopt_idea(approved, "head")
    (item,) = store.investigations("proj")
    assert item.question == "Export" and item.state == "scope" and item.data["level"] == 3
    assert store.proposal("approved").state == "queued"


async def _one_round(world: Any, work: Path, monkeypatch: pytest.MonkeyPatch, ask: Any, *said: str):
    """One look for a new question in a confirmed project; ``said`` is the team talk."""
    key = world.add(work, threads=4)
    await world.folio.sync()
    await world.folio.confirm()

    async def team() -> list[str]:
        return list(said)

    monkeypatch.setattr(world.folio._research, "ask", ask)
    await world.folio._research.step(world.store.project(key), [], room=3, team=team)
    return world.store.investigations(key)


async def test_a_round_without_team_talk_is_not_shown_what_came_from_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A follow-up question would lose the mark, and start in modes 2 and 3 by itself."""
    world = make_world(tmp_path, monkeypatch)
    work = sandbox(tmp_path)
    key = world.add(work, threads=4)
    await world.folio.sync()
    talk = "add a telemetry uploader"
    data = {"reason": "r", "terms": ["x"], "basis": "b", "subject": "", "from_team": True}
    world.store.start_investigation(
        Investigation("t1", key, f"Should we {talk}?", "a" * 40, "closed", data)
    )
    world.store.add_proposal(
        Proposal(id="", project=key, source="signal", kind="fix", title=talk, prompt="p")
    )
    shown: list[str] = []

    async def ask(instruction: str, payload: Any) -> dict[str, Any]:
        shown.append(str(payload))
        return {}

    monkeypatch.setattr(world.folio._research, "ask", ask)
    project = world.store.project(key)
    await world.folio._research.discover(project, "a" * 40, [], [])
    assert shown and not any(talk in text for text in shown)
    await world.folio._research.discover(project, "a" * 40, [], ["ana in #dev: hello"])
    assert talk in shown[-1], "with team talk of its own the next question is marked anyway"


async def test_a_question_that_quotes_a_team_message_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = "ana in #dev: proj fails since the sync job was moved to the other host"

    async def ask(instruction: str, data: Any) -> dict[str, Any]:
        if instruction != inv.QUESTION:
            return {}
        return {"question": "Why?", "reason": f"They say: {said}", "terms": ["def add"]}

    world = make_world(tmp_path, monkeypatch)
    assert await _one_round(world, sandbox(tmp_path), monkeypatch, ask, said) == []


async def test_research_never_shows_a_model_the_target_of_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world(tmp_path, monkeypatch)
    work = sandbox(tmp_path)
    (tmp_path / "private").write_text("CANARY-OUTSIDE", encoding="utf-8")
    (work / ".env").write_text("CANARY-IGNORED", encoding="utf-8")
    (work / "GEMINI.md").symlink_to(work / ".env")
    (work / "CONTRIBUTING.md").symlink_to(tmp_path / "private")
    (work / "CLAUDE.md").symlink_to("AGENTS.md")
    git(work, "add", "CLAUDE.md", "GEMINI.md", "CONTRIBUTING.md")
    git(work, "commit", "-m", "links")
    shown: list[str] = []

    async def ask(instruction: str, data: Any) -> dict[str, Any]:
        shown.append(str(data))
        return {}

    await _one_round(world, work, monkeypatch, ask)
    assert "CANARY" not in shown[0]
    assert shown[0].count("Use type hints in new code.") == 2, "AGENTS.md and the link to it"
