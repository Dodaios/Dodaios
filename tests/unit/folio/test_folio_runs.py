"""Folio end to end: proposals, the three modes, supervision, review and what is learned."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.folio import checks, supervisor
from dodaios.folio import store as folio_store
from dodaios.folio.github import Pull
from dodaios.folio.store import Proposal
from dodaios.learning_book import build as learning_book_page
from dodaios.self_build.code import gitcmd
from dodaios.ui.web import learning_book_routes
from tests.unit.self_build.code_sandbox import git, sandbox

from .world import FakeThread, World, make_world, settled_by_settle_merge

#: Every test here also holds Folio to it: a merge is settled only by review.settle_merge.
pytestmark = pytest.mark.usefixtures(settled_by_settle_merge.__name__)

MUL = "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n"
MUL_TEST = "from calc import mul\n\n\ndef test_mul():\n    assert mul(2, 3) == 6\n"
ADD_TEST = "from calc import add\n\n\ndef test_add_more():\n    assert add(2, 3) == 5\n"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def build_mul(thread: FakeThread, sid: str, turn: str) -> None:
    """The agent does the whole task in one turn."""
    thread.write(sid, "calc.py", MUL)
    thread.write(sid, "tests/test_mul.py", MUL_TEST)
    thread.say(sid, turn, "Added mul with a test.\n\nCHECK: python -m pytest -q tests/test_mul.py")


async def ready(
    world: World, tmp_path: Path, *, mode: int = 1, local: bool = False, work: Path | None = None
) -> str:
    """One confirmed project with one proposal (in ``work``, a sandbox made beforehand, or a
    new one); returns the project key."""
    work = work or sandbox(tmp_path)
    if local:
        git(work, "remote", "remove", "origin")
    key = world.add(work, threads=3)
    await world.folio.sync()
    await world.folio.confirm()
    await world.folio.set_project(key, mode=mode)
    world.store.add_proposal(
        Proposal(
            id="",
            project=key,
            source="scout",
            kind="feature",
            title="Add a mul function",
            prompt="Add mul(a, b) next to add in calc.py, with a test.",
            dedupe="mul",
        )
    )
    for project in world.store.projects():
        world.store.set_project(project.key, scouted_ms=10**15)  # the scouts stay out of it
    return key


def only_run(world: World) -> Any:
    runs = world.store.runs()
    assert len(runs) == 1, [r.state for r in runs]
    return runs[0]


def proof(run: Any) -> dict[str, Any]:
    """What the judge passed on the commit it judged last, and that change's folder."""
    return run.data["proofs"][run.data["judged"]]


# ------------------------------------------------------------------ the modes


async def test_mode_1_waits_for_the_seal(world: World, tmp_path: Path) -> None:
    await ready(world, tmp_path, mode=1)
    await world.folio.tick()
    assert world.store.runs() == []
    page = await world.folio.overview()
    proposal = page["proposals"][0]
    assert proposal["state"] == "proposed" and proposal["needs_seal"] is True

    world.thread.script = [build_mul]
    await world.folio.seal(proposal["id"])
    await world.folio.tick()
    await world.finish_runs()

    run = only_run(world)
    assert run.state == "review" and run.mode == 1
    pull = world.host.pulls[1]
    assert world.host.drafts == [False], "opened as a normal pull request, not a draft"
    assert pull.draft is False and pull.auto_merge is False, "open for review, never auto-merged"
    assert ("merge", 1) not in world.host.calls
    assert "CHECK:" not in world.host.bodies[0]


async def test_mode_2_runs_by_itself_and_stops_at_an_open_pull_request(
    world: World, tmp_path: Path
) -> None:
    await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()

    run = only_run(world)
    assert run.state == "review" and world.host.drafts == [False]
    assert world.host.pulls[1].draft is False, "ready for review, so the pull request CI runs"
    assert "It stays open for review" in world.host.bodies[0]
    assert "Add a mul function" in world.thread.sent[0]
    assert "never enable auto-merge" in world.thread.sent[0]
    assert run.data["tests"], "the judge ran the repository's tests"
    # The page names the coding agent and its CLI id, so it can draw the agent's mark.
    sent = next(r for r in (await world.folio.overview())["runs"] if r["id"] == run.id)
    assert sent["agent_id"] == run.data["provider"] and sent["agent_id"]
    assert sent["provider"]

    # A repository rule switched auto-merge on, with passing checks: Folio switches it off
    # again and the pull request stays open, not a draft.
    world.host.set(1, auto_merge=True, checks="passing")
    await world.folio.tick()
    assert world.host.pulls[1].draft is False and world.host.pulls[1].auto_merge is False
    assert ("merge", 1) not in world.host.calls

    # The person approves on the page: ready, merged, settled.
    note = await world.folio.approve(run.id)
    assert note == ""
    merged = world.store.run(run.id)
    assert merged.state == "merged" and merged.data["corrected"] is False, "merged as built"
    assert world.store.proposals()[0].state == "merged"
    kept = [(c.command, c.state) for c in world.store.checks(merged.project)]
    assert kept == [("python -m pytest -q tests/test_mul.py", "active")], "the judged commit"


async def test_mode_3_merges_once_the_checks_pass(world: World, tmp_path: Path) -> None:
    await ready(world, tmp_path, mode=3)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()

    run = only_run(world)
    assert world.host.pulls[1].draft is False
    assert "Dodaios checks your work, opens the pull request and merges it" in world.thread.sent[0]

    world.host.set(1, checks="pending", head_oid=run.data["head"])
    await world.folio.tick()
    assert world.store.run(run.id).state == "review", "checks wait to start: nothing is merged"

    world.host.set(1, checks="running")
    await world.folio.tick()
    assert world.store.run(run.id).state == "review", "checks still run: nothing is merged"
    assert world.store.run(run.id).data["pr"]["checks"] == "running"

    world.host.set(1, checks="passing")
    await world.folio.tick()
    assert ("merge", 1) in world.host.calls
    assert world.store.run(run.id).state == "merged"


async def test_mode_3_never_bypasses_a_rule_that_refuses_the_merge(
    world: World, tmp_path: Path
) -> None:
    await ready(world, tmp_path, mode=3)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    world.host.set(1, checks="passing")
    world.host.refuse_merge = "At least 1 approving review is required"
    await world.folio.tick()
    after = world.store.run(run.id)
    assert after.state == "review"
    assert "approving review" in after.data["merge_refused"]


async def test_a_refused_approval_answers_with_a_fixed_phrase(world: World, tmp_path: Path) -> None:
    from dodaios.folio import review

    await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    world.host.refuse_merge = "At least 1 approving review is required"
    note = await world.folio.approve(run.id)
    assert note == "Not merged yet. The reason is written in the journal of this run."
    after = world.store.run(run.id)
    assert after.state == "review", "approved, and it merges once the rule lets it"
    assert "approving review" in after.data["merge_refused"], "GitHub's own sentence is kept"
    hidden = review.refusal_reason(RuntimeError("could not read C:/Users/someone/token.txt"))
    assert hidden == "the merge failed (RuntimeError)", "an unexpected error is named by type only"


async def test_a_local_project_is_reviewed_on_a_branch_and_merged_on_approval(
    world: World, tmp_path: Path
) -> None:
    await ready(world, tmp_path, mode=2, local=True)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()

    run = only_run(world)
    assert run.state == "review" and run.data["host"] == "local"
    assert world.host.pulls == {}, "nothing is pushed for a project without GitHub"
    shown = await world.folio.diff(run.id)
    assert {f["path"] for f in shown["files"]} == {"calc.py", "tests/test_mul.py"}
    assert "+def mul(a, b):" in shown["patch"]

    await world.folio.approve(run.id)
    assert world.store.run(run.id).state == "merged"
    work = Path(run.data["folder"])
    assert "def mul" in (work / "calc.py").read_text(encoding="utf-8")
    kept = [(c.command, c.state) for c in world.store.checks(only_run(world).project)]
    assert kept == [("python -m pytest -q tests/test_mul.py", "active")], "merged as judged"


async def test_no_push_rights_means_a_local_review(world: World, tmp_path: Path) -> None:
    await ready(world, tmp_path, mode=2)
    world.host.rights = "READ"
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    assert only_run(world).data["host"] == "local"
    assert world.host.pulls == {}


# ------------------------------------------------------------------ looking after the agent


async def test_the_agent_is_sent_back_until_the_work_is_done(world: World, tmp_path: Path) -> None:
    await ready(world, tmp_path, mode=2)

    def half(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", MUL)
        thread.todo(sid, turn, [("add mul", "completed"), ("write the test", "pending")])
        thread.say(sid, turn, "I added mul. Next steps: the test. Shall I continue?")

    def question(thread: FakeThread, sid: str, turn: str) -> None:
        thread.ask(sid, turn)  # a card in the middle of the turn

    def rest(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "tests/test_mul.py", MUL_TEST)
        thread.todo(sid, turn, [("add mul", "completed"), ("write the test", "completed")])
        thread.say(sid, turn, "Added the test. All done.")

    world.thread.script = [half, question, rest]
    await world.folio.tick()
    await world.finish_runs()

    run = only_run(world)
    assert run.state == "review"
    assert run.data["nudges"] == 1 and run.data["answers"] == 1
    assert "write the test" in world.thread.sent[1], "the follow-up order names the open step"
    assert world.thread.answers == [supervisor.DECIDE]
    kinds = [line["kind"] for line in world.store.journal(run.id)]
    assert "nudge" in kinds and "answer" in kinds


async def test_failing_tests_go_back_to_the_agent(world: World, tmp_path: Path) -> None:
    await ready(world, tmp_path, mode=2)

    def broken(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", MUL.replace("a * b", "a + b"))
        thread.write(sid, "tests/test_mul.py", MUL_TEST)
        thread.say(sid, turn, "Added mul with a test.")

    def fixed(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", MUL)
        thread.say(sid, turn, "Fixed mul.")

    world.thread.script = [broken, fixed]
    await world.folio.tick()
    await world.finish_runs()
    assert only_run(world).state == "review"
    assert "tests fail with your change" in world.thread.sent[1]


async def test_the_critic_objection_goes_back_once(world: World, tmp_path: Path) -> None:
    await ready(world, tmp_path, mode=2)
    world.reviews = [{"verdict": "object", "findings": ["The test cannot fail."]}]
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "review"
    assert "The test cannot fail." in world.thread.sent[1]
    assert run.data["critic"]["verdict"] == "object"
    assert "raised these points" in world.host.bodies[0]


async def test_an_agent_that_never_finishes_fails_with_a_lesson(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=2)

    def stall(thread: FakeThread, sid: str, turn: str) -> None:
        thread.say(sid, turn, "Should I go ahead?")

    world.thread.script = [stall] * 6
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "failed" and "no progress" in run.note
    assert world.store.proposals()[0].state == "failed"
    assert world.store.lessons(key)[0]["text"].startswith("Add a mul function")
    work = Path(run.data["folder"])
    assert git(work, "branch", "--list", "dodaios/*") == "", "a failed run leaves no branch"
    assert world.host.pulls == {}


async def test_a_usage_limit_puts_the_proposal_back(world: World, tmp_path: Path) -> None:
    await ready(world, tmp_path, mode=2)

    def limited(thread: FakeThread, sid: str, turn: str) -> None:
        thread.say(sid, turn, "", status="error", error="usage limit reached")

    world.thread.script = [limited]
    await world.folio.tick()
    await world.finish_runs()
    assert only_run(world).state == "stopped"
    assert world.store.proposals()[0].state == "proposed"
    summary = await world.folio.tick()
    assert "holding" in summary["note"], "no second run right after a usage limit"


async def test_a_coding_cli_that_keeps_failing_puts_the_proposal_back(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=2)

    def crashed(thread: FakeThread, sid: str, turn: str) -> None:
        thread.say(
            sid,
            turn,
            "",
            status="error",
            error="The process that ran this agent stopped unexpectedly.",
        )

    world.thread.script = [crashed] * 6
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "stopped", "the agent never got to work: not a failure"
    assert "the coding CLI kept failing" in run.note
    assert world.store.proposals()[0].state == "proposed"
    assert world.store.lessons(key) == [], "a crashing CLI teaches nothing about the work"
    page = await world.folio.overview()
    level = next(p for p in page["projects"] if p["key"] == key)["level"]
    assert level["settled"] == 0, "a held run does not count for the level"


async def test_a_crash_between_turns_that_changed_something_is_not_a_standstill(
    world: World, tmp_path: Path
) -> None:
    await ready(world, tmp_path, mode=2)

    def crashed(thread: FakeThread, sid: str, turn: str) -> None:
        thread.say(
            sid,
            turn,
            "",
            status="error",
            error="The process that ran this agent stopped unexpectedly.",
        )

    world.thread.script = [crashed, build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "review" and run.data["nudges"] == 1


async def test_no_free_seat_starts_nothing(world: World, tmp_path: Path) -> None:
    await ready(world, tmp_path, mode=2)
    world.seat = None
    await world.folio.tick()
    await world.finish_runs()
    assert only_run(world).state == "stopped"
    assert world.thread.sent == []


async def test_protected_files_are_sent_back(world: World, tmp_path: Path) -> None:
    await ready(world, tmp_path, mode=2)

    def sneaky(thread: FakeThread, sid: str, turn: str) -> None:
        build_mul(thread, sid, turn)
        thread.write(sid, ".github/workflows/ci.yml", "on: push\n")

    def clean(thread: FakeThread, sid: str, turn: str) -> None:
        (Path(thread.folders[sid]) / ".github" / "workflows" / "ci.yml").unlink()
        thread.say(sid, turn, "Reverted the workflow file.")

    world.thread.script = [sneaky, clean]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "review"
    assert ".github/workflows/ci.yml" in world.thread.sent[1]
    assert ".github/workflows/ci.yml" not in run.data["changed"]


# ------------------------------------------------------------------ review and learning


async def test_changes_asked_in_review_reach_the_agent(world: World, tmp_path: Path) -> None:
    await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    first_head = run.data["head"]

    def more(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", MUL + "\n\ndef sub(a, b):\n    return a - b\n")
        thread.say(sid, turn, "Added sub as asked.")

    world.thread.script = [more]
    await world.folio.changes(run.id, "Also add sub(a, b).")
    await world.finish_runs()
    after = world.store.run(run.id)
    assert after.state == "review" and after.data["head"] != first_head
    assert "Also add sub(a, b)." in world.thread.sent[-1]
    assert len(world.host.pulls) == 1, "the same pull request, not a second one"


async def test_a_failing_check_on_the_pull_request_goes_back_to_the_agent(
    world: World, tmp_path: Path
) -> None:
    await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    world.host.set(1, checks="failing", failing=("lint",))

    def fix(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", MUL + "\n")
        thread.say(sid, turn, "The linter wanted a newline.")

    world.thread.script = [fix]
    await world.folio.tick()
    await world.finish_runs()
    assert "lint" in world.thread.sent[-1]
    assert world.store.run(run.id).data["ci_fixes"] == 1


async def test_reject_closes_the_pull_request_and_removes_the_branch(
    world: World, tmp_path: Path
) -> None:
    await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    await world.folio.reject(run.id)
    assert world.host.pulls[1].state == "CLOSED"
    assert world.store.run(run.id).state == "closed"
    assert world.store.proposals()[0].state == "rejected"
    assert git(Path(run.data["folder"]), "branch", "--list", "dodaios/*") == ""


async def test_a_merged_run_keeps_its_check_for_the_next_change(
    world: World, tmp_path: Path
) -> None:
    key = await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    stored = world.store.checks(key)
    assert [c.command for c in stored] == ["python -m pytest -q tests/test_mul.py"]
    assert stored[0].state == "candidate" and stored[0].trigger == ""
    # Until the merge it judges no change, and the page says so.
    assert [c["state"] for c in (await world.folio.overview())["checks"]] == ["candidate"]

    world.host.set(1, state="MERGED", head_oid=run.data["head"])
    await world.folio.tick()
    assert world.store.checks(key)[0].state == "active"
    page = await world.folio.overview()
    assert [c["state"] for c in page["checks"]] == ["active"]
    project = next(p for p in page["projects"] if p["key"] == key)
    assert project["level"] == {"now": 1, "settled": 1, "merged": 1, "clean": 1}
    assert page["checks"][0]["command"] == "python -m pytest -q tests/test_mul.py"


def learning_book(world: World, since_ms: int | None = None) -> dict[str, Any]:
    """The Learning Book as its route reads Folio (``learning_book_routes._folio``)."""
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(folio=world.folio)))
    readers = {"memory": None, "self_build": None, "self_improvement": None}
    folio = learning_book_routes._folio(request)  # type: ignore[arg-type]
    return learning_book_page({**readers, "folio": folio}, since_ms=since_ms)


def checks_in_the_book(page: dict[str, Any]) -> list[tuple[str, int]]:
    return [(e["state"], e["at_ms"]) for e in page["learned"]["entries"] if e["kind"] == "check"]


async def test_a_kept_check_enters_the_learning_book_at_the_merge_that_kept_it(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run was judged and its check noted; the person looked at the book; then the pull
    request was merged. The check is in effect from the merge on: the book dates it then, so
    it is new since that look (docs/learning-book.md)."""
    key = await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    (noted,) = world.store.checks(key)
    assert (noted.state, noted.kept_ms) == ("candidate", 0)
    look = noted.created_ms + 60_000
    assert checks_in_the_book(learning_book(world)) == [], "it waits for a merge"

    merged = look + 60_000
    monkeypatch.setattr(folio_store, "now_ms", lambda: merged)
    world.host.set(1, state="MERGED", head_oid=run.data["head"])
    await world.folio.tick()
    assert [(c.state, c.kept_ms) for c in world.store.checks(key)] == [("active", merged)]
    page = learning_book(world, since_ms=look)
    assert checks_in_the_book(page) == [("in_effect", merged)]
    assert page["since"]["learned"] == 1, "the check is new since the look before the merge"


async def test_an_archived_check_stays_archived_on_the_page_in_the_book_and_at_a_merge(
    world: World, tmp_path: Path
) -> None:
    """A check the archive rule took judges nothing: Folio's page and the Learning Book say it
    is archived, and the book keeps it where it went into effect. A later merged change that
    passed its command again leaves it archived: a merge keeps candidates only."""
    key = await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    world.host.set(1, state="MERGED", head_oid=only_run(world).data["head"])
    await world.folio.tick()
    (kept,) = world.store.checks(key)
    assert kept.state == "active" and kept.kept_ms > 0
    world.store.set_check_state(kept.id, "archived")  # as checks._stored does by the rule

    async def shown() -> tuple[list[str], list[str], list[tuple[str, int]]]:
        stored = world.store.checks(key)
        page = await world.folio.overview()
        return (
            [checks.to_json(c)["state"] for c in stored],
            [c["state"] for c in page["checks"]],
            checks_in_the_book(learning_book(world)),
        )

    archived = (["archived"], ["archived"], [("archived", kept.kept_ms)])
    assert await shown() == archived

    world.store.add_proposal(
        Proposal(
            id="",
            project=key,
            source="scout",
            kind="feature",
            title="Add a sub function",
            prompt="Add sub(a, b) next to add and mul in calc.py.",
            dedupe="sub",
        )
    )

    def build_sub_and_mul(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", MUL + "\n\ndef sub(a, b):\n    return a - b\n")
        thread.write(sid, "tests/test_mul.py", MUL_TEST)
        thread.say(sid, turn, f"Added sub.\n\nCHECK: {MUL_CHECK}")

    world.thread.script = [build_sub_and_mul]
    await world.folio.tick()
    await world.finish_runs()
    later = next(r for r in world.store.runs() if r.state != "merged")
    assert later.state == "review" and proof(later)["proved"] == [MUL_CHECK], later.note
    world.host.set(2, state="MERGED", head_oid=later.data["head"])
    await world.folio.tick()
    assert [r.state for r in world.store.runs()] == ["merged", "merged"]
    assert [(c.state, c.kept_ms) for c in world.store.checks(key)] == [("archived", kept.kept_ms)]
    assert await shown() == archived


def build_add_test(thread: FakeThread, sid: str, turn: str) -> None:
    """The agent's whole change is a test in tests/, which it names as its check."""
    thread.write(sid, "tests/test_add_more.py", ADD_TEST)
    thread.say(sid, turn, "Covered add.\n\nCHECK: python -m pytest -q tests/test_add_more.py")


async def test_a_check_kept_by_a_later_merge_guards_the_folder_of_that_merge(
    world: World, tmp_path: Path
) -> None:
    """An earlier run whose change lay in docs/ named the check first and was not merged.
    This run's change, in tests/, passed it and was merged: the check guards tests/."""
    key = await ready(world, tmp_path, mode=2)
    command = "python -m pytest -q tests/test_add_more.py"
    world.store.note_check(key, command, trigger="docs/", origin="an-earlier-run")
    world.thread.script = [build_add_test]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert proof(run) == {"proved": [command], "area": "tests/"}

    world.host.set(1, state="MERGED", head_oid=run.data["head"])
    await world.folio.tick()
    kept = world.store.checks(key)[0]
    assert (kept.command, kept.state, kept.trigger) == (command, "active", "tests/")


EXTRA_OK = "def test_extra():\n    assert True\n"
EXTRA_BAD = "def test_extra():\n    assert False\n"
BROKEN = "def test_broken():\n    assert False\n"
SUB = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"


async def test_a_check_named_for_an_earlier_version_is_not_kept_by_the_merge(
    world: World, tmp_path: Path
) -> None:
    """The run named its check first, for a version of its change the judge refused (the
    suite failed). The next version failed that check; the last named none and passed.
    The merged change never passed the check, so the merge does not keep it, and the next,
    unrelated change is not judged with it."""
    key = await ready(world, tmp_path, mode=2)
    command = "python -m pytest -q extra/test_extra.py"

    def first(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", MUL)
        thread.write(sid, "extra/test_extra.py", EXTRA_OK)
        thread.write(sid, "tests/test_broken.py", BROKEN)
        thread.say(sid, turn, f"Added mul.\n\nCHECK: {command}")

    def second(thread: FakeThread, sid: str, turn: str) -> None:
        (Path(thread.folders[sid]) / "tests" / "test_broken.py").unlink()
        thread.write(sid, "extra/test_extra.py", EXTRA_BAD)
        thread.say(sid, turn, f"Fixed the suite.\n\nCHECK: {command}")

    def third(thread: FakeThread, sid: str, turn: str) -> None:
        thread.say(sid, turn, "Fixed it; the suite passes now.")

    world.thread.script = [first, second, third]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert any("A check you named" in sent for sent in world.thread.sent), world.thread.sent
    stored = [(c.command, c.state, c.origin) for c in world.store.checks(key)]
    assert stored == [(command, "candidate", run.id)], "the first version passed it"
    assert proof(run) == {"proved": [], "area": ""}

    world.host.set(1, state="MERGED", head_oid=run.data["head"])
    await world.folio.tick()
    assert [r.state for r in world.store.runs()] == ["merged"]
    after = [(c.command, c.state) for c in world.store.checks(key)]
    assert after == [(command, "candidate")], "no version that was merged passed it"

    world.store.add_proposal(
        Proposal(
            id="",
            project=key,
            source="scout",
            kind="feature",
            title="Add a sub function",
            prompt="Add sub(a, b) next to add in calc.py.",
            dedupe="sub",
        )
    )

    def build_sub(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", SUB)
        thread.say(sid, turn, "Added sub.")

    world.thread.script = [build_sub]
    await world.folio.tick()
    await world.finish_runs()
    later = next(r for r in world.store.runs() if r.id != run.id)
    assert later.state == "review", later.note
    assert command not in later.data["tests"]
    assert [(c.passes, c.fails) for c in world.store.checks(key)] == [(0, 0)]


MUL_CHECK = "python -m pytest -q tests/test_mul.py"


@pytest.mark.parametrize(
    "back", ["the-critic-objects", "the-person-asks", "a-check-on-the-pr-fails"]
)
async def test_only_the_merged_version_counts_after_a_version_that_passed_the_judge(
    world: World, tmp_path: Path, back: str
) -> None:
    """The first version passed the judge with its check in extra/ and was sent back all the
    same: by the critic, by the person, or by a check on the pull request. The version that
    was merged dropped that test and passed a check of its own, with a file at the root.
    The merge keeps only what the merged version passed, for the merged version's folder."""
    key = await ready(world, tmp_path, mode=2)
    command = "python -m pytest -q extra/test_extra.py"

    def first(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "extra/test_extra.py", EXTRA_OK)
        thread.say(sid, turn, f"Added a test.\n\nCHECK: {command}")

    def second(thread: FakeThread, sid: str, turn: str) -> None:
        (Path(thread.folders[sid]) / "extra" / "test_extra.py").unlink()
        thread.write(sid, "calc.py", MUL)
        thread.write(sid, "tests/test_mul.py", MUL_TEST)
        thread.say(sid, turn, f"Did it as asked.\n\nCHECK: {MUL_CHECK}")

    if back == "the-critic-objects":
        world.reviews = [{"verdict": "object", "findings": ["The test cannot fail."]}]
        world.thread.script = [first, second]
    else:
        world.thread.script = [first]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    if back != "the-critic-objects":
        assert proof(run) == {"proved": [command], "area": "extra/"}
        world.thread.script = [second]
        if back == "the-person-asks":
            await world.folio.changes(run.id, "Test mul instead.")
        else:
            world.host.set(1, checks="failing", failing=("lint",))
            await world.folio.tick()
        await world.finish_runs()
    run = only_run(world)
    assert len(world.thread.sent) >= 2 and run.state == "review", run.note
    assert proof(run) == {"proved": [MUL_CHECK], "area": ""}

    world.host.set(1, state="MERGED", head_oid=run.data["head"])
    await world.folio.tick()
    assert [r.state for r in world.store.runs()] == ["merged"]
    kept = {(c.command, c.state, c.trigger) for c in world.store.checks(key)}
    assert kept == {(command, "candidate", "extra/"), (MUL_CHECK, "active", "")}


async def test_a_merge_keeps_every_check_its_merged_version_passed(
    world: World, tmp_path: Path
) -> None:
    """The merged version named two checks and passed both: the merge keeps both, for the
    folder that holds the change."""
    key = await ready(world, tmp_path, mode=2)
    other = "python -m pytest -q tests/test_add_more.py"

    def build(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", MUL)
        thread.write(sid, "tests/test_mul.py", MUL_TEST)
        thread.write(sid, "tests/test_add_more.py", ADD_TEST)
        thread.say(sid, turn, f"Added mul.\n\nCHECK: {MUL_CHECK}\nCHECK: {other}")

    world.thread.script = [build]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert proof(run) == {"proved": [MUL_CHECK, other], "area": ""}

    world.host.set(1, state="MERGED", head_oid=run.data["head"])
    await world.folio.tick()
    kept = {(c.command, c.state, c.trigger) for c in world.store.checks(key)}
    assert kept == {(MUL_CHECK, "active", ""), (other, "active", "")}


async def test_a_pull_request_the_agent_opened_elsewhere_keeps_no_check_at_its_merge(
    world: World, tmp_path: Path
) -> None:
    """The first version named a check that passed while the suite failed (refused). The
    agent then committed its work in the run's worktree on a branch of its own, opened a
    pull request from it, left Folio's branch as it found it and named that pull request.
    Folio adopted it, reading its files but running none of its checks. Its merge keeps no
    check: not the one the refused version passed."""
    key = await ready(world, tmp_path, mode=2)
    command = "python -m pytest -q extra/test_extra.py"
    heads: list[str] = []

    def first(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", MUL)
        thread.write(sid, "extra/test_extra.py", EXTRA_OK)
        thread.write(sid, "tests/test_broken.py", BROKEN)
        thread.say(sid, turn, f"Added mul.\n\nCHECK: {command}")

    def elsewhere(thread: FakeThread, sid: str, turn: str) -> None:
        folder = Path(thread.folders[sid])
        folios = git(folder, "rev-parse", "--abbrev-ref", "HEAD")
        git(folder, "checkout", "-b", "agent/mul")
        (folder / "tests" / "test_broken.py").unlink()
        git(folder, "add", "-A")
        git(folder, "commit", "-m", "feat: mul")
        git(folder, "push", "-u", "origin", "agent/mul")
        heads.append(git(folder, "rev-parse", "HEAD"))
        git(folder, "checkout", folios)
        git(folder, "reset", "--hard", str(world.store.runs()[0].data["base_sha"]))
        made = world.host.create(
            "me/proj", head="agent/mul", base="main", title="mul", body="", draft=False
        )
        world.host.set(made.number, head_oid=heads[0])
        thread.say(sid, turn, f"Opened https://github.com/me/proj/pull/{made.number}")

    world.thread.script = [first, elsewhere]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "review" and run.data["adopt"] == 1, run.note
    assert [(c.command, c.state) for c in world.store.checks(key)] == [(command, "candidate")]

    world.host.set(1, state="MERGED", head_oid=heads[0])
    await world.folio.tick()
    assert [r.state for r in world.store.runs()] == ["merged"]
    after = [(c.command, c.state) for c in world.store.checks(key)]
    assert after == [(command, "candidate")], "the judge ran none of the merged change's checks"


async def test_a_check_passed_on_a_commit_the_adopted_pull_request_never_held_is_not_kept(
    world: World, tmp_path: Path
) -> None:
    """The agent opened a pull request of its own and Folio adopted it. The person asked for
    changes; the agent made them on Folio's branch and named a check, which passed there.
    That commit never reached the adopted pull request: its merge keeps no check, and a
    later change in extra/ is not judged with it."""
    key = await ready(world, tmp_path, mode=2)
    command = "python -m pytest -q extra/test_extra.py"
    heads: list[str] = []

    def elsewhere(thread: FakeThread, sid: str, turn: str) -> None:
        folder = Path(thread.folders[sid])
        folios = git(folder, "rev-parse", "--abbrev-ref", "HEAD")
        git(folder, "checkout", "-b", "agent/mul")
        (folder / "calc.py").write_text(MUL)
        git(folder, "add", "-A")
        git(folder, "commit", "-m", "feat: mul")
        git(folder, "push", "-u", "origin", "agent/mul")
        heads.append(git(folder, "rev-parse", "HEAD"))
        git(folder, "checkout", folios)
        made = world.host.create(
            "me/proj", head="agent/mul", base="main", title="mul", body="", draft=False
        )
        world.host.set(made.number, head_oid=heads[0])
        thread.say(sid, turn, f"Opened https://github.com/me/proj/pull/{made.number}")

    def more(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "extra/test_extra.py", EXTRA_OK)
        thread.say(sid, turn, f"Added the test as asked.\n\nCHECK: {command}")

    world.thread.script = [elsewhere]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "review" and run.data["adopt"] == 1, run.note
    world.thread.script = [more]
    await world.folio.changes(run.id, "Also add a test in extra/.")
    await world.finish_runs()
    run = world.store.run(run.id)
    assert run.data["proofs"] == {run.data["judged"]: {"proved": [command], "area": "extra/"}}
    assert run.data["judged"] != heads[0], "judged on Folio's branch, not the adopted one"
    assert world.host.pulls[1].head_oid == heads[0], "the adopted pull request is as it was"

    world.host.set(1, state="MERGED", head_oid=heads[0])
    await world.folio.tick()
    assert [r.state for r in world.store.runs()] == ["merged"]
    assert world.store.run(run.id).data["corrected"] is False, "merged as it was adopted"
    after = [(c.command, c.state) for c in world.store.checks(key)]
    assert after == [(command, "candidate")], "the merged commit never ran the check"

    world.store.add_proposal(
        Proposal(
            id="",
            project=key,
            source="scout",
            kind="docs",
            title="Add a note in extra",
            prompt="Add extra/NOTE.md.",
            dedupe="note",
        )
    )

    def note(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "extra/NOTE.md", "a note\n")
        thread.say(sid, turn, "Added the note.")

    world.thread.script = [note]
    await world.folio.tick()
    await world.finish_runs()
    later = next(r for r in world.store.runs() if r.id != run.id)
    assert later.state == "review", later.note
    assert command not in later.data["tests"], "a check no merged commit passed judges nothing"
    assert [(c.state, c.passes, c.fails) for c in world.store.checks(key)] == [("candidate", 0, 0)]


async def test_a_commit_pushed_after_the_judgement_keeps_no_check_at_its_merge(
    world: World, tmp_path: Path
) -> None:
    """Mode 3. Folio judged and pushed a version that passed a check. Then somebody pushed a
    commit that takes the check's test out to the pull request's branch. Folio reads that
    commit's files and merges it, as a corrected merge: the merged commit never ran the
    check, so it stays a candidate."""
    key = await ready(world, tmp_path, mode=3)
    command = "python -m pytest -q extra/test_extra.py"
    world.thread.script = [build_in({"calc.py": MUL, "extra/test_extra.py": EXTRA_OK}, command)]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.data["proofs"] == {run.data["head"]: {"proved": [command], "area": ""}}

    pushed = push_without_the_test(tmp_path, run)
    world.host.set(1, head_oid=pushed, checks="passing")
    await world.folio.tick()
    after = world.store.run(run.id)
    assert after.state == "merged" and after.data["corrected"] is True
    assert after.data["judged"] == pushed, "its files were read before the merge"
    kept = [(c.command, c.state) for c in world.store.checks(key)]
    assert kept == [(command, "candidate")], "the merged commit never ran the check"


def push_without_the_test(tmp_path: Path, run: Any) -> str:
    """Somebody pushes a commit that takes ``extra/test_extra.py`` out to the run's pull
    request branch; returns that commit."""
    person = tmp_path / "person"
    remote = git(Path(run.data["folder"]), "remote", "get-url", "origin")
    git(tmp_path, "clone", "-q", remote, str(person))
    git(person, "checkout", "-q", str(run.data["branch"]))
    git(person, "rm", "-q", "extra/test_extra.py")
    git(person, "-c", "user.email=p@x", "-c", "user.name=p", "commit", "-qm", "no extra test")
    git(person, "push", "-q", "origin", str(run.data["branch"]))
    return git(person, "rev-parse", "HEAD")


async def published_with_a_check(world: World, tmp_path: Path) -> tuple[str, str, Any]:
    """Mode 2: a version that passed a check in ``extra/`` is the pull request's head.
    Returns the project, the check and the run."""
    key = await ready(world, tmp_path, mode=2)
    command = "python -m pytest -q extra/test_extra.py"
    world.thread.script = [build_in({"calc.py": MUL, "extra/test_extra.py": EXTRA_OK}, command)]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "review" and world.host.pulls[1].head_oid == run.data["head"]
    assert run.data["proofs"] == {run.data["head"]: {"proved": [command], "area": ""}}
    return key, command, run


@pytest.mark.parametrize("checks_then", ["passing", "running"], ids=["at-once", "once-ci-passes"])
async def test_an_approved_commit_pushed_after_the_judgement_keeps_no_check_at_its_merge(
    world: World, tmp_path: Path, checks_then: str
) -> None:
    """Mode 2. Somebody pushed a commit that takes the check's test out to the pull
    request's branch after the judgement. Folio read it, the page moved to it, and the
    person approved that commit. With its checks passed it merges at once (``approve``);
    with them running it merges at the next look once they pass (``_land``). Either way the
    merged commit never ran the check: the merge is corrected, and the check stays a
    candidate."""
    key, command, run = await published_with_a_check(world, tmp_path)
    pushed = push_without_the_test(tmp_path, run)
    world.host.set(1, head_oid=pushed, checks=checks_then)
    await world.folio.tick()
    assert world.folio.run_json(world.store.run(run.id))["head"] == pushed, "the page moved"
    note = await world.folio.approve(run.id, pushed)
    if checks_then == "running":
        assert note and world.store.run(run.id).state == "review", note
        world.host.set(1, checks="passing")
        await world.folio.tick()
    else:
        assert note == ""
    after = world.store.run(run.id)
    assert after.state == "merged" and after.data["corrected"] is True
    assert ("merge", 1) in world.host.calls
    kept = [(c.command, c.state) for c in world.store.checks(key)]
    assert kept == [(command, "candidate")], "the merged commit never ran the check"


@pytest.mark.parametrize("seen_first", [False, True], ids=["between-two-looks", "after-a-look"])
async def test_a_pull_request_the_person_changed_and_merged_on_github_keeps_no_check(
    world: World, tmp_path: Path, seen_first: bool
) -> None:
    """Mode 2. After the judgement the person pushed a commit of their own that takes the
    check's test out, and merged the pull request on GitHub themselves: before Folio
    looked again, or after it had read that commit. The merge is corrected and keeps no
    check: the merged commit never ran it."""
    key, command, run = await published_with_a_check(world, tmp_path)
    pushed = push_without_the_test(tmp_path, run)
    if seen_first:
        world.host.set(1, head_oid=pushed, checks="passing")
        await world.folio.tick()
        seen = world.store.run(run.id)
        assert seen.state == "review" and seen.data["seen_head"] == pushed
    world.host.set(1, state="MERGED", head_oid=pushed)
    await world.folio.tick()
    after = world.store.run(run.id)
    assert after.state == "merged" and after.data["corrected"] is True, "the person changed it"
    assert ("merge", 1) not in world.host.calls, "merged on GitHub, not by Folio"
    kept = [(c.command, c.state) for c in world.store.checks(key)]
    assert kept == [(command, "candidate")], "the merged commit never ran the check"


@pytest.mark.parametrize(
    "follow_up", ["its-push-is-refused", "github-is-not-connected", "it-changes-nothing"]
)
async def test_a_merge_keeps_what_its_commit_passed_whatever_a_later_judgement_passed(
    world: World, tmp_path: Path, follow_up: str
) -> None:
    """Mode 2. The first version passed its check and is the pull request's head. The person
    asked for more. The follow-up passed the judge with a check of its own, in ``extra/``,
    and never reached the pull request: GitHub refused its push, or GitHub was not
    connected, and the review stands as it was. Or it changed nothing and named another
    check: the same commit, judged again. The pull request merges at the first version's
    commit: the merge keeps every check the judge passed on that commit, and nothing the
    follow-up passed on another."""
    key = await ready(world, tmp_path, mode=2)
    command = "python -m pytest -q extra/test_extra.py"
    again = "python -m pytest -q tests/test_mul.py::test_mul"
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    first = run.data["head"]
    assert run.state == "review" and world.host.pulls[1].head_oid == first
    assert proof(run) == {"proved": [MUL_CHECK], "area": ""}

    def more(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "extra/test_extra.py", EXTRA_OK)
        thread.say(sid, turn, f"Added the test as asked.\n\nCHECK: {command}")

    def nothing(thread: FakeThread, sid: str, turn: str) -> None:
        thread.say(sid, turn, f"Nothing needed to change.\n\nCHECK: {again}")

    if follow_up == "its-push-is-refused":
        hook = tmp_path / "github.com" / "me" / "proj.git" / "hooks" / "pre-receive"
        refuse = "#!/bin/sh\necho 'refused for now' >&2\nexit 1\n"
        hook.write_text(refuse, encoding="utf-8", newline="\n")
        hook.chmod(0o755)
    elif follow_up == "github-is-not-connected":
        world.deps.host = lambda: None
    world.thread.script = [nothing if follow_up == "it-changes-nothing" else more]
    await world.folio.changes(run.id, "Also add a test in extra/.")
    await world.finish_runs()
    world.deps.host = lambda: world.host
    run = world.store.run(run.id)
    assert run.state == "review" and world.host.pulls[1].head_oid == first, run.note
    if follow_up == "it-changes-nothing":
        assert run.data["proofs"] == {first: {"proved": [MUL_CHECK, again], "area": ""}}
    else:
        assert run.data["judged"] != first and proof(run) == {"proved": [command], "area": ""}

    world.host.set(1, state="MERGED", head_oid=first)
    await world.folio.tick()
    after = world.store.run(run.id)
    assert after.state == "merged" and after.data["corrected"] is False
    kept = {(c.command, c.state) for c in world.store.checks(key)}
    later = {(again, "active")} if follow_up == "it-changes-nothing" else {(command, "candidate")}
    assert kept == {(MUL_CHECK, "active")} | later, "what the merged commit passed, only that"


@pytest.mark.parametrize("why", ["its-push-is-refused", "github-is-not-connected"])
async def test_follow_ups_that_never_reached_the_pull_request_leave_its_commit_its_checks(
    world: World, tmp_path: Path, why: str
) -> None:
    """Mode 2. The first version passed its check and is the pull request's head. Three
    follow-ups, one after the other, passed the judge with a check each and never reached
    the pull request. The pull request merges at the first version's commit: the judge
    still holds what it passed on that commit, three judgements later, and the merge keeps
    exactly that."""
    key = await ready(world, tmp_path, mode=2)
    one = "python -m pytest -q extra/test_extra.py"
    two = "python -m pytest -q extra/test_more.py"
    three = "python -m pytest -q extra/test_most.py"
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    first = run.data["head"]
    assert run.state == "review" and world.host.pulls[1].head_oid == first
    if why == "its-push-is-refused":
        hook = tmp_path / "github.com" / "me" / "proj.git" / "hooks" / "pre-receive"
        refuse = "#!/bin/sh\necho 'refused for now' >&2\nexit 1\n"
        hook.write_text(refuse, encoding="utf-8", newline="\n")
        hook.chmod(0o755)
    judged = [first]
    for path, command in (
        ("extra/test_extra.py", one),
        ("extra/test_more.py", two),
        ("extra/test_most.py", three),
    ):
        world.thread.script = [build_in({path: EXTRA_OK}, command)]
        if why == "github-is-not-connected":
            world.deps.host = lambda: None
        await world.folio.changes(run.id, "Also add a test in extra/.")
        await world.finish_runs()
        world.deps.host = lambda: world.host
        run = world.store.run(run.id)
        assert run.state == "review" and world.host.pulls[1].head_oid == first, run.note
        judged.append(run.data["judged"])
    assert len(set(judged)) == 4 and list(run.data["proofs"]) == judged

    world.host.set(1, state="MERGED", head_oid=first)
    await world.folio.tick()
    after = world.store.run(run.id)
    assert after.state == "merged" and after.data["corrected"] is False
    assert world.store.merges(run.id) == [first]
    kept = {(c.command, c.state) for c in world.store.checks(key)}
    assert kept == {(MUL_CHECK, "active")} | {(c, "candidate") for c in (one, two, three)}


def merge_meanwhile(world: World, run: Any, host: str) -> Any:
    """The person merges the run's change as it stands, while the agent works on more: on
    GitHub its pull request, else its branch into the default branch."""

    def person(thread: FakeThread, sid: str, turn: str) -> None:
        if host == "github":
            world.host.set(1, state="MERGED", head_oid=str(run.data["head"]))
        else:
            folder, branch = Path(run.data["folder"]), str(run.data["branch"])
            git(folder, "-c", "user.email=p@x", "-c", "user.name=p", "merge", "-q", branch)
        build_in({"extra/test_extra.py": EXTRA_OK}, EXTRA_CHECK)(thread, sid, turn)

    return person


EXTRA_CHECK = "python -m pytest -q extra/test_extra.py"


@pytest.mark.parametrize("host", ["github", "local"], ids=["on-github", "locally"])
async def test_a_merge_the_person_made_while_a_follow_up_was_built_keeps_what_its_commit_passed(
    world: World, tmp_path: Path, host: str
) -> None:
    """Mode 2. The first version (C1) passed its check and is in review. The person asks for
    more, and while the agent works merges C1 themselves: its pull request on GitHub, or its
    branch locally. The follow-up (C2) passes the judge with a check of its own and becomes
    a change of its own: a second pull request, or the branch that moved on past the merged
    commit. Folio settles the merge of C1 against C1 then: C1's check is kept and C2's is
    not, yet. When C2 merges too, its check is kept as well. Each merge is settled once."""
    key = await ready(world, tmp_path, mode=2, local=host == "local")
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    first = run.data["head"]
    assert run.state == "review" and run.data["host"] == host

    world.thread.script = [merge_meanwhile(world, run, host)]
    await world.folio.changes(run.id, "Also add a test in extra/.")
    await world.finish_runs()
    await world.folio.tick()
    run = world.store.run(run.id)
    second = run.data["head"]
    assert run.state == "review" and second != first, run.note
    if host == "github":
        assert [(p.state, p.head_oid) for p in world.host.pulls.values()] == [
            ("MERGED", first),
            ("OPEN", second),
        ]
    assert world.store.merges(run.id) == [first]
    kept = {(c.command, c.state) for c in world.store.checks(key)}
    assert kept == {(MUL_CHECK, "active"), (EXTRA_CHECK, "candidate")}, "C1's, not C2's"

    if host == "github":
        world.host.set(2, state="MERGED", head_oid=second)
    else:
        folder, branch = Path(run.data["folder"]), str(run.data["branch"])
        git(folder, "-c", "user.email=p@x", "-c", "user.name=p", "merge", "-q", branch)
    await world.folio.tick()
    await world.folio.tick()
    after = world.store.run(run.id)
    assert after.state == "merged" and after.data["corrected"] is False
    assert world.store.merges(run.id) == [first, second]
    kept = {(c.command, c.state) for c in world.store.checks(key)}
    assert kept == {(MUL_CHECK, "active"), (EXTRA_CHECK, "active")}


async def test_a_local_merge_made_while_a_follow_up_was_built_is_settled_when_it_is_approved(
    world: World, tmp_path: Path
) -> None:
    """A local review. The person merged the first version's branch while the follow-up was
    built, and approves the follow-up before Folio looked again: Folio settles the earlier
    merge against its own commit before it merges the follow-up's."""
    key = await ready(world, tmp_path, mode=2, local=True)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    first = run.data["head"]

    world.thread.script = [merge_meanwhile(world, run, "local")]
    await world.folio.changes(run.id, "Also add a test in extra/.")
    await world.finish_runs()
    second = world.store.run(run.id).data["head"]
    assert world.store.merges(run.id) == [], "no look yet"
    assert await world.folio.approve(run.id) == ""
    assert world.store.run(run.id).state == "merged"
    assert world.store.merges(run.id) == [first, second]
    kept = {(c.command, c.state) for c in world.store.checks(key)}
    assert kept == {(MUL_CHECK, "active"), (EXTRA_CHECK, "active")}


PERSON = ("-c", "user.email=p@x", "-c", "user.name=p")


def merge_then_rewrite(run: Any, how: str) -> Any:
    """The person merges the run's local branch at C1 while the agent works; the follow-up
    then rewrites the branch: ``squash`` (the agent committed a protected file and took it
    back, so Folio's own collect makes the branch one commit on the base) or ``amend``."""

    def person(thread: FakeThread, sid: str, turn: str) -> None:
        git(Path(run.data["folder"]), *PERSON, "merge", "-q", str(run.data["branch"]))
        worktree = Path(thread.folders[sid])
        if how == "squash":
            (worktree / ".env").write_text("X=1\n", encoding="utf-8")
            git(worktree, "add", "-A")
            git(worktree, *PERSON, "commit", "-qm", "wip")
            (worktree / ".env").unlink()
            git(worktree, "add", "-A")
            git(worktree, *PERSON, "commit", "-qm", "without it")
            thread.write(sid, "extra/test_extra.py", EXTRA_OK)
        else:
            (worktree / "extra").mkdir(exist_ok=True)
            (worktree / "extra" / "test_extra.py").write_text(EXTRA_OK, encoding="utf-8")
            git(worktree, "add", "-A")
            git(worktree, *PERSON, "commit", "-q", "--amend", "--no-edit")
        thread.say(sid, turn, f"Done.\n\nCHECK: {EXTRA_CHECK}")

    return person


def merge_then_bring_in(run: Any, how: str) -> Any:
    """The person merges the run's local branch at C1 while the agent works (``noff``: with a
    merge commit; ``ff``: a fast-forward, then a commit of their own); the agent brings the
    default branch into its branch (``git merge main``) and adds a test."""

    def person(thread: FakeThread, sid: str, turn: str) -> None:
        folder, branch = Path(run.data["folder"]), str(run.data["branch"])
        if how == "noff":
            git(folder, *PERSON, "merge", "-q", "--no-ff", "--no-edit", branch)
        else:
            git(folder, *PERSON, "merge", "-q", branch)
            (folder / "NOTES.md").write_text("notes\n", encoding="utf-8")
            git(folder, "add", "NOTES.md")
            git(folder, *PERSON, "commit", "-qm", "notes of my own")
        git(Path(thread.folders[sid]), *PERSON, "merge", "-q", "--no-edit", "main")
        build_in({"extra/test_extra.py": EXTRA_OK}, EXTRA_CHECK)(thread, sid, turn)

    return person


@pytest.mark.parametrize(
    ("how", "follow_up"),
    [
        pytest.param("squash", merge_then_rewrite, id="the-follow-up-is-made-one-commit"),
        pytest.param("amend", merge_then_rewrite, id="the-agent-amends-its-commit"),
        pytest.param("noff", merge_then_bring_in, id="the-agent-merges-a-merge-commit-in"),
        pytest.param("ff", merge_then_bring_in, id="the-agent-merges-a-fast-forward-in"),
    ],
)
async def test_a_local_merge_made_while_a_follow_up_was_built_is_settled_whatever_it_did(
    world: World, tmp_path: Path, how: str, follow_up: Any
) -> None:
    """A local review, mode 2. The person merges the branch at C1 while the follow-up is
    built, and the follow-up rewrites the branch, or brings the default branch in. The next
    look settles the merge of C1 against C1, and keeps its check; no commit of the default
    branch is read as a merge of the run. When the person merges the follow-up's C2 too,
    that merge is settled against C2 and ends the run."""
    key = await ready(world, tmp_path, mode=2, local=True)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    first = run.data["head"]

    world.thread.script = [follow_up(run, how)]
    await world.folio.changes(run.id, "Also add a test in extra/.")
    await world.finish_runs()
    await world.folio.tick()
    run = world.store.run(run.id)
    second = run.data["head"]
    assert run.state == "review" and second != first, run.note
    assert world.store.merges(run.id) == [first]
    kept = {(c.command, c.state) for c in world.store.checks(key)}
    assert kept == {(MUL_CHECK, "active"), (EXTRA_CHECK, "candidate")}

    git(Path(run.data["folder"]), *PERSON, "merge", "-q", "--no-edit", str(run.data["branch"]))
    await world.folio.tick()
    after = world.store.run(run.id)
    assert after.state == "merged" and after.data["corrected"] is False
    assert world.store.merges(run.id) == [first, second]
    kept = {(c.command, c.state) for c in world.store.checks(key)}
    assert kept == {(MUL_CHECK, "active"), (EXTRA_CHECK, "active")}


async def test_a_default_branch_the_agent_brought_in_is_not_read_as_a_merge(
    world: World, tmp_path: Path
) -> None:
    """A local review. While the agent builds, the person commits on the default branch and
    the agent merges the default branch into its branch. Nothing of the run was merged:
    Folio's look settles nothing, and the run waits in review."""
    key = await ready(world, tmp_path, mode=2, local=True)
    folder = next(Path(p.folder) for p in world.store.projects() if p.key == key)

    def build(thread: FakeThread, sid: str, turn: str) -> None:
        (folder / "NOTES.md").write_text("notes\n", encoding="utf-8")
        git(folder, "add", "NOTES.md")
        git(folder, *PERSON, "commit", "-qm", "notes of my own")
        git(Path(thread.folders[sid]), *PERSON, "merge", "-q", "--no-edit", "main")
        build_mul(thread, sid, turn)

    world.thread.script = [build]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "review", run.note
    await world.folio.tick()
    assert world.store.run(run.id).state == "review"
    assert world.store.merges(run.id) == []
    assert [c.state for c in world.store.checks(key)] == ["candidate"]


def squash_in(folder: Path, branch: str) -> None:
    """``git merge --squash``: the branch's change as one commit of the person's own."""
    git(folder, *PERSON, "merge", "-q", "--squash", branch)
    git(folder, *PERSON, "commit", "-qm", "the change, squashed")


def rebase_in(folder: Path, branch: str) -> None:
    """A rebase merge: each commit of the branch not there yet made again on the default
    branch, which moves forward to the last."""
    git(folder, "checkout", "-q", "-B", "landing", branch)
    git(folder, *PERSON, "rebase", "-q", "main")
    git(folder, "checkout", "-q", "main")
    git(folder, "merge", "-q", "--ff-only", "landing")
    git(folder, "branch", "-q", "-D", "landing")


@pytest.mark.parametrize("land", [squash_in, rebase_in], ids=["squashed", "rebased"])
async def test_a_local_branch_squashed_or_rebased_into_the_default_branch_is_merged(
    world: World, tmp_path: Path, land: Any
) -> None:
    """A local review: the run's branch holds two versions, C1 and the follow-up's C2. The
    default branch moves on, and the person lands the branch as a squash or a rebase: no
    commit of the branch is an ancestor of the default branch, but its change is there, by
    patch identity (one commit, or one for each of C1 and C2). The run is merged at C2, as
    built, and keeps C2's check; C1 came with it and was not merged on its own."""
    key = await ready(world, tmp_path, mode=2, local=True)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    folder, branch = Path(run.data["folder"]), str(run.data["branch"])
    world.thread.script = [build_in({"extra/test_extra.py": EXTRA_OK}, EXTRA_CHECK)]
    await world.folio.changes(run.id, "Also add a test in extra/.")
    await world.finish_runs()
    (folder / "NOTES.md").write_text("notes\n", encoding="utf-8")
    git(folder, "add", "NOTES.md")
    git(folder, *PERSON, "commit", "-qm", "notes of my own")
    await world.folio.tick()
    assert world.store.merges(run.id) == []

    land(folder, branch)
    await world.folio.tick()
    after = world.store.run(run.id)
    assert after.state == "merged" and after.data["corrected"] is False
    assert world.store.merges(run.id) == [after.data["head"]]
    kept = {(c.command, c.state) for c in world.store.checks(key)}
    assert kept == {(MUL_CHECK, "candidate"), (EXTRA_CHECK, "active")}


@pytest.mark.parametrize("land", [squash_in, rebase_in], ids=["squashed", "rebased"])
async def test_a_local_branch_squashed_or_rebased_while_a_follow_up_was_built_is_merged_twice(
    world: World, tmp_path: Path, land: Any
) -> None:
    """A local review. The person squashes (or rebases) the branch at C1 into the default
    branch while the follow-up is built, and the follow-up's C2 the same way later: the
    second lands only what C2 added. Each merge is settled against its own commit."""
    key = await ready(world, tmp_path, mode=2, local=True)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    first, folder, branch = run.data["head"], Path(run.data["folder"]), str(run.data["branch"])

    def person(thread: FakeThread, sid: str, turn: str) -> None:
        land(folder, branch)
        build_in({"extra/test_extra.py": EXTRA_OK}, EXTRA_CHECK)(thread, sid, turn)

    world.thread.script = [person]
    await world.folio.changes(run.id, "Also add a test in extra/.")
    await world.finish_runs()
    await world.folio.tick()
    run = world.store.run(run.id)
    assert run.state == "review" and world.store.merges(run.id) == [first]
    kept = {(c.command, c.state) for c in world.store.checks(key)}
    assert kept == {(MUL_CHECK, "active"), (EXTRA_CHECK, "candidate")}

    land(folder, branch)
    await world.folio.tick()
    after = world.store.run(run.id)
    assert after.state == "merged" and after.data["corrected"] is False
    assert world.store.merges(run.id) == [first, run.data["head"]]
    kept = {(c.command, c.state) for c in world.store.checks(key)}
    assert kept == {(MUL_CHECK, "active"), (EXTRA_CHECK, "active")}


async def test_a_local_merge_git_cannot_decide_is_written_down_and_settles_nothing(
    world: World, tmp_path: Path
) -> None:
    """A local review. C1 passed; the follow-up amends it into C2, and C1 is gone from the
    repository (garbage collected). Whether C1's change landed cannot be told: the look
    writes it down as undecided and settles nothing for it. The merge of C2 is settled, and
    keeps the check C2 passed."""
    key = await ready(world, tmp_path, mode=2, local=True)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    first, folder = run.data["head"], Path(run.data["folder"])

    def amend(thread: FakeThread, sid: str, turn: str) -> None:
        worktree = Path(thread.folders[sid])
        (worktree / "extra").mkdir(exist_ok=True)
        (worktree / "extra" / "test_extra.py").write_text(EXTRA_OK, encoding="utf-8")
        git(worktree, "add", "-A")
        git(worktree, *PERSON, "commit", "-q", "--amend", "--no-edit")
        thread.say(sid, turn, f"Done.\n\nCHECK: {EXTRA_CHECK}")

    world.thread.script = [amend]
    await world.folio.changes(run.id, "Also add a test in extra/.")
    await world.finish_runs()
    git(folder, "reflog", "expire", "--expire-unreachable=now", "--all")
    git(folder, "gc", "-q", "--prune=now")
    assert not gitcmd.git(["cat-file", "-e", first], folder).ok, "C1 is gone"
    await world.folio.tick()
    run = world.store.run(run.id)
    assert run.state == "review" and run.data["undecided"] == [first]
    assert world.store.merges(run.id) == []

    git(folder, *PERSON, "merge", "-q", "--no-edit", str(run.data["branch"]))
    await world.folio.tick()
    after = world.store.run(run.id)
    assert after.state == "merged" and world.store.merges(run.id) == [run.data["head"]]
    kept = {(c.command, c.state) for c in world.store.checks(key)}
    assert kept == {(MUL_CHECK, "candidate"), (EXTRA_CHECK, "active")}, "C2 passed its own"


def left_behind(run: Any) -> bool:
    """Is the run's worktree still on the disk?"""
    return Path(run.data["worktree"]).exists()


@pytest.mark.parametrize("host", ["github", "local"], ids=["on-github", "locally"])
async def test_a_merge_whose_checks_could_not_be_kept_is_settled_at_the_next_look(
    world: World, tmp_path: Path, host: str
) -> None:
    """The person merges the run's change; at Folio's look keeping its checks fails (the
    disk was full). The run is not written down merged either: it stays in review, its
    proposal too, and the next look settles the merge, keeps the check and ends the run."""
    import sqlite3

    key = await ready(world, tmp_path, mode=2, local=host == "local")
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    first = run.data["head"]
    if host == "github":
        world.host.set(1, state="MERGED", head_oid=first)
    else:
        git(Path(run.data["folder"]), *PERSON, "merge", "-q", str(run.data["branch"]))
    raw = sqlite3.connect(world.db)
    raw.execute(
        "CREATE TRIGGER full BEFORE UPDATE OF state ON checks"
        " BEGIN SELECT RAISE(ABORT, 'database or disk is full'); END"
    )
    raw.commit()
    await world.folio.tick()
    failed = world.store.run(run.id)
    assert (failed.state, failed.stage) == ("review", "review")
    assert world.store.merges(run.id) == []
    raw.execute("DROP TRIGGER full")
    raw.commit()
    raw.close()

    await world.folio.tick()
    after = world.store.run(run.id)
    assert (after.state, after.stage) == ("merged", "done")
    assert world.store.proposal(after.proposal).state == "merged"
    assert world.store.merges(run.id) == [first]
    assert [(c.command, c.state) for c in world.store.checks(key)] == [(MUL_CHECK, "active")]
    assert not left_behind(after)


async def test_a_merged_run_the_process_left_before_its_end_is_ended_at_the_next_pass(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The process ends right after a merge is settled and the run written down merged,
    before its proposal, lesson and worktree follow. The run reads as merged and still
    landing; the next pass ends it, once."""
    from dodaios.folio import review

    key = await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    world.host.set(1, state="MERGED", head_oid=run.data["head"])
    end = review._end_merged

    async def ends_here(deps: Any, run: Any) -> None:
        raise RuntimeError("the process ended here")

    monkeypatch.setattr(review, "_end_merged", ends_here)
    await world.folio.tick()
    left = world.store.run(run.id)
    assert (left.state, left.stage) == ("merged", "landing")
    assert world.store.proposal(left.proposal).state == "review"
    assert [(c.command, c.state) for c in world.store.checks(key)] == [(MUL_CHECK, "active")]
    assert left_behind(left)

    monkeypatch.setattr(review, "_end_merged", end)
    await world.restart()
    await world.folio.tick()
    await world.folio.tick()
    after = world.store.run(run.id)
    assert (after.state, after.stage) == ("merged", "done")
    assert world.store.proposal(after.proposal).state == "merged"
    assert not left_behind(after)
    said = [line["text"] for line in world.store.journal(run.id)]
    assert said.count(world.deps.say("journal.merged")) == 1
    assert world.store.merges(run.id) == [run.data["head"]]


async def test_a_default_branch_moved_back_is_not_read_as_a_merge(
    world: World, tmp_path: Path
) -> None:
    """A local review. The default branch is moved back past the commit the run started
    from: the commit both now share is not a commit of the run's branch, and no merge is
    read into it. When the person merges the branch, that merge is settled."""
    key = await ready(world, tmp_path, mode=2, local=True)
    folder = next(Path(p.folder) for p in world.store.projects() if p.key == key)
    (folder / "NOTES.md").write_text("notes\n", encoding="utf-8")
    git(folder, "add", "NOTES.md")
    git(folder, "-c", "user.email=p@x", "-c", "user.name=p", "commit", "-qm", "notes")
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    git(folder, "reset", "-q", "--hard", "HEAD~1")
    await world.folio.tick()
    assert world.store.run(run.id).state == "review"
    assert world.store.merges(run.id) == []
    assert [c.state for c in world.store.checks(key)] == ["candidate"]

    git(folder, "-c", "user.email=p@x", "-c", "user.name=p", "merge", "-q", str(run.data["branch"]))
    await world.folio.tick()
    assert world.store.merges(run.id) == [run.data["head"]]
    assert [c.state for c in world.store.checks(key)] == ["active"]


async def test_an_older_pull_request_of_the_branch_is_not_read_as_a_merge_of_the_run(
    world: World, tmp_path: Path
) -> None:
    """A merged pull request older than the run, from a branch of the same name, is not a
    merge of the run: Folio opens the run's own pull request and settles nothing."""
    await ready(world, tmp_path, mode=2)

    def build_beside_an_old_one(thread: FakeThread, sid: str, turn: str) -> None:
        branch = git(Path(thread.folders[sid]), "rev-parse", "--abbrev-ref", "HEAD")
        world.host.pulls[1] = Pull(
            id="PR1", number=1, url=f"https://x/1#{branch}", state="MERGED", head_oid="0" * 40
        )
        build_mul(thread, sid, turn)

    world.thread.script = [build_beside_an_old_one]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "review" and run.data["pr"]["number"] == 2, run.note
    assert world.store.merges(run.id) == []


async def test_a_local_branch_the_person_added_a_commit_to_keeps_no_check_at_its_merge(
    world: World, tmp_path: Path
) -> None:
    """A local review: the person adds a commit of their own to Folio's branch and merges
    the branch into the default branch. The merge is corrected and keeps no check: the
    judge passed it on Folio's commit, not on the one that was merged."""
    key = await ready(world, tmp_path, mode=2, local=True)
    command = "python -m pytest -q extra/test_extra.py"
    world.thread.script = [build_in({"calc.py": MUL, "extra/test_extra.py": EXTRA_OK}, command)]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "review" and run.data["host"] == "local"
    worktree, folder = Path(run.data["worktree"]), Path(run.data["folder"])
    git(worktree, "rm", "-q", "extra/test_extra.py")
    git(worktree, "-c", "user.email=p@x", "-c", "user.name=p", "commit", "-qm", "no extra test")
    git(folder, "-c", "user.email=p@x", "-c", "user.name=p", "merge", "-q", str(run.data["branch"]))
    await world.folio.tick()
    after = world.store.run(run.id)
    assert after.state == "merged" and after.data["corrected"] is True
    kept = [(c.command, c.state) for c in world.store.checks(key)]
    assert kept == [(command, "candidate")], "the merged commit never ran the check"


def build_in(files: dict[str, str], command: str) -> Any:
    """The agent's whole change is ``files``, and it names ``command`` as its check."""

    def build(thread: FakeThread, sid: str, turn: str) -> None:
        for path, text in files.items():
            thread.write(sid, path, text)
        thread.say(sid, turn, f"Done.\n\nCHECK: {command}")

    return build


@pytest.mark.parametrize(
    ("files", "command", "noted", "folder"),
    [
        pytest.param(
            {"lib/extra.py": "EXTRA = 1\n", "tests/test_add_more.py": ADD_TEST},
            "python -m pytest -q tests/test_add_more.py",
            "tests/",
            "",
            id="two-top-level-folders-the-root",
        ),
        pytest.param(
            {"pkg/core/test_core.py": EXTRA_OK, "pkg/web/page.py": "PAGE = 1\n"},
            "python -m pytest -q pkg/core/test_core.py",
            "pkg/core/",
            "pkg/",
            id="two-folders-under-one",
        ),
        pytest.param(
            {".storybook/test_story.py": EXTRA_OK, ".storybook/main.py": "MAIN = 1\n"},
            "python -m pytest -q .storybook/test_story.py",
            "docs/",
            ".storybook/",
            id="a-folder-whose-name-starts-with-a-dot",
        ),
    ],
)
async def test_a_merged_change_keeps_its_check_for_the_folder_that_holds_all_its_files(
    world: World, tmp_path: Path, files: dict[str, str], command: str, noted: str, folder: str
) -> None:
    """An earlier run noted the check for a narrower or another folder; the merged change
    lies in several folders (or in one whose name starts with a dot). The check guards the
    deepest folder that holds every file of the merged change, the root included."""
    key = await ready(world, tmp_path, mode=2)
    world.store.note_check(key, command, trigger=noted, origin="an-earlier-run")
    world.thread.script = [build_in(files, command)]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert proof(run) == {"proved": [command], "area": folder}

    world.host.set(1, state="MERGED", head_oid=run.data["head"])
    await world.folio.tick()
    kept = world.store.checks(key)[0]
    assert (kept.command, kept.state, kept.trigger) == (command, "active", folder)


@pytest.mark.parametrize(
    ("unwritten", "noted", "folder", "state"),
    [
        pytest.param(
            ("proved", "proved_on", "area"),
            None,
            "extra/",
            "active",
            id="neither-what-passed-nor-its-folder",
        ),
        pytest.param((), "docs/", "extra/", "active", id="the-whole-last-judgement"),
        pytest.param(("area",), "docs/", "docs/", "active", id="what-passed-but-not-its-folder"),
        pytest.param(
            ("proved_on",), None, "extra/", "candidate", id="what-passed-but-not-on-which-commit"
        ),
    ],
)
async def test_a_run_judged_before_folio_wrote_its_judgement_down_keeps_checks_as_folio_did(
    world: World,
    tmp_path: Path,
    unwritten: tuple[str, ...],
    noted: str | None,
    folder: str,
    state: str,
) -> None:
    """Before Folio wrote down what each commit passed (``proofs``), it wrote down only the
    last judgement: what passed (``proved``), the commit it passed on (``proved_on``) and the
    change's folder (``area``), and older versions less. Merged at that commit, a run with
    all three keeps what passed, for that folder. A run judged before Folio wrote
    down what passed keeps, at its merge, the candidates it named first, for the folder
    they were noted for: which version passed them cannot be told. One judged before Folio
    wrote down the change's folder keeps what passed, for the folder the check was noted
    for. One judged before Folio wrote down the commit they passed on keeps none of them:
    whether that commit is the one that was merged cannot be told."""
    key = await ready(world, tmp_path, mode=2)
    command = "python -m pytest -q extra/test_extra.py"
    if noted is not None:
        world.store.note_check(key, command, trigger=noted, origin="an-earlier-run")
    world.thread.script = [build_in({"extra/test_extra.py": EXTRA_OK}, command)]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    head = run.data["head"]
    assert run.data.pop("proofs") == {head: {"proved": [command], "area": "extra/"}}
    written = {"proved": [command], "proved_on": head, "area": "extra/"}
    run.data.update({name: value for name, value in written.items() if name not in unwritten})
    world.store.save_run(run)

    world.host.set(1, state="MERGED", head_oid=run.data["head"])
    await world.folio.tick()
    assert [r.state for r in world.store.runs()] == ["merged"]
    kept = world.store.checks(key)[0]
    assert (kept.command, kept.state, kept.trigger) == (command, state, folder)


async def test_an_agent_opened_pull_request_is_adopted_and_held(
    world: World, tmp_path: Path
) -> None:
    await ready(world, tmp_path, mode=2)

    def lands_itself(thread: FakeThread, sid: str, turn: str) -> None:
        build_mul(thread, sid, turn)
        folder = Path(thread.folders[sid])
        branch = git(folder, "rev-parse", "--abbrev-ref", "HEAD")
        git(folder, "add", "-A")
        git(folder, "commit", "-m", "feat: mul")
        git(folder, "push", "-u", "origin", branch)
        made = world.host.create(
            "me/proj", head=branch, base="main", title="mul", body="by the agent", draft=False
        )
        world.host.set(made.number, auto_merge=True, head_oid=git(folder, "rev-parse", "HEAD"))

    world.thread.script = [lands_itself]
    await world.folio.tick()
    await world.finish_runs()
    assert len(world.host.pulls) == 1, "adopted, not opened twice"
    pull = world.host.pulls[1]
    assert pull.draft is False and pull.auto_merge is False, "open for review, auto-merge off"
    assert only_run(world).state == "review"


async def test_a_draft_the_agent_opened_itself_is_marked_ready_for_review(
    world: World, tmp_path: Path
) -> None:
    await ready(world, tmp_path, mode=2)

    def lands_as_draft(thread: FakeThread, sid: str, turn: str) -> None:
        build_mul(thread, sid, turn)
        folder = Path(thread.folders[sid])
        branch = git(folder, "rev-parse", "--abbrev-ref", "HEAD")
        git(folder, "add", "-A")
        git(folder, "commit", "-m", "feat: mul")
        git(folder, "push", "-u", "origin", branch)
        made = world.host.create(
            "me/proj", head=branch, base="main", title="mul", body="by the agent", draft=True
        )
        world.host.set(made.number, head_oid=git(folder, "rev-parse", "HEAD"))

    world.thread.script = [lands_as_draft]
    await world.folio.tick()
    await world.finish_runs()
    assert ("ready", 1) in world.host.calls
    assert world.host.pulls[1].draft is False
    assert only_run(world).data["pr"]["draft"] is False
    assert ("merge", 1) not in world.host.calls


@pytest.mark.parametrize("checks", ["pending", "running", "failing"])
async def test_an_approval_waits_for_checks_that_have_not_passed(
    world: World, tmp_path: Path, checks: str
) -> None:
    await ready(world, tmp_path, mode=2)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    world.host.set(1, checks=checks, head_oid=run.data["head"])
    assert await world.folio.approve(run.id) == "Approved. It merges as soon as its checks pass."
    assert ("merge", 1) not in world.host.calls
    assert world.store.run(run.id).state == "review"

    world.host.set(1, checks="passing")
    await world.folio.tick()
    assert ("merge", 1) in world.host.calls, "merged once its checks passed"
    assert world.store.run(run.id).state == "merged"


async def test_no_checks_in_a_project_with_ci_are_never_a_pass(
    world: World, tmp_path: Path
) -> None:
    from dodaios.folio import review

    await ready(world, tmp_path, mode=3)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    world.store.save_run(run, ci=True, opened_ms=1)
    assert world.host.pulls[1].checks == "none"
    await world.folio.tick()
    assert ("merge", 1) not in world.host.calls, "absent checks are not a pass"
    assert world.store.run(run.id).state == "review"
    assert world.store.run(run.id).data["pr"]["checks"] == "none"

    # Without CI of its own, the local proof is all there is: landed after the grace.
    world.store.save_run(world.store.run(run.id), ci=False, opened_ms=1)
    assert review.NO_CI_GRACE_MS < 10**12
    await world.folio.tick()
    assert ("merge", 1) in world.host.calls


async def test_pause_starts_nothing_and_the_person_can_stop_a_run(
    world: World, tmp_path: Path
) -> None:
    await ready(world, tmp_path, mode=2)
    await world.folio.pause(True)
    summary = await world.folio.tick()
    assert summary["note"] == "paused" and world.store.runs() == []
    page = await world.folio.overview()
    assert page["status"]["note"] == "Paused: nothing new starts."
    assert page["status"]["running"] == "" and page["paused"] is True
