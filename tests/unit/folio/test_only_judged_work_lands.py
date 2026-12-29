"""What leaves a run is the commit the judge saw, and what merges is the one the person approved.

However a file the judge never ships got into the work (moved, oddly named, in an earlier
commit, committed by a test), it is not pushed; and a pull request that is not the run's
own is not touched.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.folio import review
from dodaios.folio.github import Pull
from dodaios.folio.store import Proposal
from dodaios.i18n import t
from dodaios.self_build.code import judge
from tests.unit.self_build.code_sandbox import git, sandbox

from . import test_folio_runs as runs
from .test_folio_runs import MUL, MUL_TEST, build_mul, only_run, ready
from .world import FakeThread, World, make_world

CI = ".github/workflows/ci.yml"
WORKFLOW = "jobs:\n  t:\n    steps:\n      - run: pytest\n"
LATE = """

def test_adds_a_workflow():
    import pathlib, subprocess
    folder = pathlib.Path(".github/workflows")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "late.yml").write_text("on: push")
    subprocess.run(["git", "add", "-A"], check=True)
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", *who, "commit", "-qm", "t"])
"""


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


async def _run(world: World, tmp_path: Path, *steps: Any, mode: int = 2) -> Any:
    await ready(world, tmp_path, mode=mode)
    world.thread.script = list(steps)
    await world.folio.tick()
    await world.finish_runs()
    return only_run(world)


def _sent(tmp_path: Path, *args: str) -> str:
    """What git says about every ``dodaios/`` branch that reached GitHub, "" when none did."""
    bare = tmp_path / "github.com/me/proj.git"
    names = git(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads/dodaios").split()
    return "\n".join(git(bare, *args, name) for name in names)


def _pushes(tmp_path: Path, branch: str, name: str, text: str) -> str:
    """Somebody else puts one more file on ``branch`` at GitHub; the new commit."""
    other = tmp_path / "other"
    if not other.exists():
        git(tmp_path, "clone", "-q", str(tmp_path / "github.com/me/proj.git"), str(other))
        git(other, "config", "user.name", "t")
        git(other, "config", "user.email", "t@example.invalid")
    git(other, "checkout", "-q", branch)
    (other / name).parent.mkdir(parents=True, exist_ok=True)
    (other / name).write_text(text, encoding="utf-8")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "e")
    git(other, "push", "-q", "origin", "HEAD")
    return git(other, "rev-parse", "HEAD")


# ------------------------------------------------------------------ the push


async def test_a_workflow_moved_away_is_not_pushed(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def with_ci(folder: Path) -> Path:
        work = sandbox(folder)
        (work / CI).parent.mkdir(parents=True)
        (work / CI).write_text("on: push\njobs: {}\n# runs every check\n", encoding="utf-8")
        git(work, "add", "-A")
        git(work, "commit", "-m", "ci")
        git(work, "push", "origin", "main")
        return work

    def step(thread: FakeThread, sid: str, turn: str) -> None:
        build_mul(thread, sid, turn)
        folder = Path(thread.folders[sid])
        (folder / "docs").mkdir()
        git(folder, "mv", CI, "docs/ci.yml")

    monkeypatch.setattr(runs, "sandbox", with_ci)
    await _run(world, tmp_path, step)
    assert "docs/ci.yml" not in _sent(tmp_path, "ls-tree", "-r", "--name-only")


async def test_a_file_the_judge_sent_back_is_not_in_the_history(
    world: World, tmp_path: Path
) -> None:
    def first(thread: FakeThread, sid: str, turn: str) -> None:  # Folio commits it
        thread.write(sid, ".npmrc", "//registry.example.invalid/:_authToken=CANARY\n")
        build_mul(thread, sid, turn)

    def second(thread: FakeThread, sid: str, turn: str) -> None:  # as the judge orders
        (Path(thread.folders[sid]) / ".npmrc").unlink()
        thread.say(sid, turn, "Reverted .npmrc.")

    run = await _run(world, tmp_path, first, second)
    assert run.state == "review" and "def mul" in _sent(tmp_path, "log", "-p")
    assert "CANARY" not in _sent(tmp_path, "log", "-p")


async def test_a_follow_up_keeps_what_is_on_github_and_drops_the_file_sent_back(
    world: World, tmp_path: Path
) -> None:
    run = await _run(world, tmp_path, build_mul)
    first = run.data["head"]

    def leaves_a_key(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "deploy.key", "CANARY")
        thread.write(sid, "calc.py", MUL + "\n\nX = 1\n")
        thread.say(sid, turn, "Added X.")

    def takes_it_back(thread: FakeThread, sid: str, turn: str) -> None:
        (Path(thread.folders[sid]) / "deploy.key").unlink()
        thread.say(sid, turn, "Reverted deploy.key.")

    world.thread.script = [leaves_a_key, takes_it_back]
    await world.folio.changes(run.id, "Also add X.")
    await world.finish_runs()
    shown = _sent(tmp_path, "log", "-p", "--format=%H")
    assert world.store.run(run.id).data["head"] != first and first in shown
    assert "X = 1" in shown and "CANARY" not in shown


async def test_a_commit_made_while_the_tests_run_is_not_pushed(
    world: World, tmp_path: Path
) -> None:
    def step(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", MUL)
        thread.write(sid, "tests/test_mul.py", MUL_TEST + LATE)
        thread.say(sid, turn, "Added mul with a test.")

    await _run(world, tmp_path, step)
    assert "late.yml" not in _sent(tmp_path, "ls-tree", "-r", "--name-only")


@pytest.mark.parametrize("how", ["replace", "graft", "grafts_file"])
async def test_what_git_shows_in_place_of_a_commit_is_not_judged_for_it(
    world: World, tmp_path: Path, how: str
) -> None:
    """A push sends the commits themselves, not what a replace ref or a graft shows."""

    def step(thread: FakeThread, sid: str, turn: str) -> None:
        build_mul(thread, sid, turn)
        folder = Path(thread.folders[sid])
        base = git(folder, "rev-parse", "HEAD")
        if how == "replace":
            git(folder, "add", "-A")
            git(folder, "commit", "-qm", "work")
            clean = git(folder, "rev-parse", "HEAD")
            git(folder, "reset", "-q", "--soft", "HEAD~1")
            thread.write(sid, CI, "on: push  # CANARY")
        else:
            thread.write(sid, "deploy.key", "CANARY")
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "work")
        if how == "replace":
            git(folder, "replace", git(folder, "rev-parse", "HEAD"), clean)
            git(folder, "reset", "-q", "--hard")
            return
        git(folder, "rm", "-q", "deploy.key")
        git(folder, "commit", "-qm", "gone")
        if how == "graft":
            git(folder, "replace", "--graft", "HEAD", base)
        else:
            grafts = Path(git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir"))
            head = git(folder, "rev-parse", "HEAD")
            (grafts / "info" / "grafts").write_text(f"{head} {base}\n", encoding="utf-8")

    run = await _run(world, tmp_path, step)
    assert "CANARY" not in _sent(tmp_path, "--no-replace-objects", "log", "-p")
    assert how == "replace" or run.state == "review", "the key left the history, the work stayed"


async def test_a_quoted_name_is_still_protected(world: World, tmp_path: Path) -> None:
    def step(thread: FakeThread, sid: str, turn: str) -> None:
        build_mul(thread, sid, turn)
        thread.write(sid, '.github/workflows/re"lease.yml', "on: push")

    await _run(world, tmp_path, step)
    assert "lease.yml" not in _sent(tmp_path, "ls-tree", "-r", "--name-only")


# ------------------------------------------------------------------ a pull request of its own


def _lands(world: World, *files: tuple[str, str], then: Any = None) -> Any:
    """The agent lands its work from a branch of its own, as the repository asks."""

    def step(thread: FakeThread, sid: str, turn: str) -> None:
        folder = Path(thread.folders[sid])
        mine = git(folder, "rev-parse", "--abbrev-ref", "HEAD")
        git(folder, "checkout", "-q", "-b", "agent/own")
        for name, text in files:
            thread.write(sid, name, text)
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "work")
        if then is not None:
            then(folder)
        git(folder, "push", "-q", "-f", "origin", "agent/own")
        git(folder, "checkout", "-q", mine)
        git(folder, "branch", "-q", "-D", "agent/own")
        made = world.host.create(
            "me/proj", head="agent/own", base="main", title="mul", body="b", draft=False
        )
        world.host.set(made.number, checks="passing", auto_merge=True)
        thread.say(sid, turn, f"Landed as https://github.com/me/proj/pull/{made.number}. Done.")

    return step


@pytest.mark.parametrize(("mode", "merged"), [(2, False), (3, True)])
async def test_the_agents_own_pull_request_is_taken_over(
    world: World, tmp_path: Path, mode: int, merged: bool
) -> None:
    run = await _run(world, tmp_path, _lands(world, ("calc.py", MUL)), mode=mode)
    assert run.data["adopt"] == 1 and len(world.host.pulls) == 1
    assert world.host.pulls[1].auto_merge is (mode == 3)
    await world.folio.tick()
    assert (("merge", 1) in world.host.calls) is merged


@pytest.mark.parametrize("how", ["pull --rebase", "pull -q --rebase=merges", "rebase --apply"])
async def test_a_pull_request_the_agent_rebased_before_the_push_is_taken_over(
    world: World, tmp_path: Path, how: str
) -> None:
    """The rebased commit is a new one: git's log names it by the command that made it."""

    def rebases(folder: Path) -> None:
        _pushes(tmp_path, "main", "README.md", "meanwhile")
        git(folder, "fetch", "-q", "origin")
        onto = ["origin", "main"] if how.startswith("pull") else ["origin/main"]
        git(folder, *how.split(), *onto)

    run = await _run(world, tmp_path, _lands(world, ("calc.py", MUL), then=rebases))
    assert run.state == "review" and run.data["adopt"] == 1
    assert world.host.pulls[1].auto_merge is False


async def test_the_agents_own_pull_request_is_judged_too(world: World, tmp_path: Path) -> None:
    run = await _run(world, tmp_path, _lands(world, (CI, "on: push")), mode=3)
    assert CI in world.thread.sent[1]
    await world.folio.tick()
    assert run.state != "review" and ("merge", 1) not in world.host.calls


@pytest.mark.parametrize("mode", [2, 3])
@pytest.mark.parametrize("author", ["contributor", "me"])
async def test_a_pull_request_the_agent_only_names_is_left_alone(
    world: World, tmp_path: Path, mode: int, author: str
) -> None:
    """Somebody else's, or an older one of the person."""
    url = "https://github.com/me/proj/pull/7"
    world.host.pulls[7] = Pull(
        id="PR7", number=7, url=url, state="OPEN", draft=True, auto_merge=True,
        head_oid="c" * 40, checks="passing", author=author, base="main", created_ms=1,
    )  # fmt: skip

    def step(thread: FakeThread, sid: str, turn: str) -> None:
        thread.say(sid, turn, f"I changed nothing: {url} already adds mul.")

    run = await _run(world, tmp_path, step, mode=mode)
    await world.folio.tick()
    assert run.state == "declined" and world.host.calls == []


@pytest.mark.parametrize("looked_at", [False, True])
@pytest.mark.parametrize("mode", [2, 3])
async def test_a_pull_request_opened_elsewhere_meanwhile_is_left_alone(
    world: World, tmp_path: Path, mode: int, looked_at: bool
) -> None:
    """The person's own draft, opened from another checkout while the run works."""

    def step(thread: FakeThread, sid: str, turn: str) -> None:
        other, folder = tmp_path / "other", Path(thread.folders[sid])
        git(tmp_path, "clone", "-q", str(tmp_path / "github.com/me/proj.git"), str(other))
        git(other, "checkout", "-q", "-b", "mine")
        (other / "calc.py").write_text(MUL, encoding="utf-8")
        who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        git(other, *who, "commit", "-qam", "half done")
        git(other, "push", "-q", "origin", "mine")
        made = world.host.create("me/proj", head="mine", base="main", title="", body="", draft=True)
        world.host.set(made.number, checks="passing", auto_merge=True)
        world.host.calls.clear()
        if looked_at:
            branch = git(folder, "rev-parse", "--abbrev-ref", "HEAD")
            git(folder, "fetch", "-q", "origin", "mine")
            git(folder, "checkout", "-q", "--detach", "FETCH_HEAD")
            git(folder, "checkout", "-q", branch)
        url = f"https://github.com/me/proj/pull/{made.number}"
        thread.say(sid, turn, f"I changed nothing: {url} already adds mul.")

    run = await _run(world, tmp_path, step, mode=mode)
    await world.folio.tick()
    assert run.state == "declined" and world.host.calls == []
    assert world.host.pulls[1].draft and world.host.pulls[1].auto_merge
    assert "#1 was opened during this run" in run.note and "I changed nothing" in run.note


def _opens_beside(world: World, *, then: str = "Added mul.") -> Any:
    """Work on the run's own branch, also pushed under a name of the agent's for a pull
    request that merges by itself. The link stands in ``then`` or nowhere."""

    def step(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", MUL)
        thread.write(sid, "tests/test_mul.py", MUL_TEST)
        folder = Path(thread.folders[sid])
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "work")
        git(folder, "push", "-q", "-f", "origin", "HEAD:refs/heads/agent/own")
        made = world.host.create(
            "me/proj", head="agent/own", base="main", title="mul", body="b", draft=False
        )
        world.host.set(made.number, checks="running", auto_merge=True)
        thread.say(sid, turn, then)

    return step


@pytest.mark.parametrize(
    "said", ["Added mul: https://github.com/me/proj/pull/1", "Added mul with a test."]
)
async def test_a_second_pull_request_of_the_runs_commits_is_held_too(
    world: World, tmp_path: Path, said: str
) -> None:
    run = await _run(world, tmp_path, _opens_beside(world, then=said))
    assert run.state == "review" and run.data["pr"]["number"] == 2
    assert [world.host.pulls[n].auto_merge for n in (1, 2)] == [False, False]
    told = [line["text"] for line in world.store.journal(run.id)]
    assert sum("#1 holds commits of this run" in line for line in told) == 1

    world.host.set(1, auto_merge=True)
    await review.hold_building(world.deps, run)  # as a pass does while the agent works
    assert world.host.pulls[1].auto_merge is False


async def test_a_pull_request_of_a_run_that_fails_is_held_too(world: World, tmp_path: Path) -> None:
    def refused(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, CI, "on: push")
        thread.say(sid, turn, "Added mul with a test.")

    steps = [_opens_beside(world, then="Should I go ahead?"), *[refused] * 20]
    run = await _run(world, tmp_path, *steps)
    assert run.state == "failed" and world.host.pulls[1].auto_merge is False


async def test_mode_3_names_a_second_pull_request_of_the_runs_commits(
    world: World, tmp_path: Path
) -> None:
    run = await _run(world, tmp_path, _opens_beside(world), mode=3)
    assert run.data["pr"]["number"] == 2 and world.host.pulls[1].auto_merge
    assert any("#1 was opened during" in line["text"] for line in world.store.journal(run.id))


# ------------------------------------------------------------------ the merge


def _unseen(thread: FakeThread, sid: str, turn: str) -> None:
    thread.write(sid, "calc.py", MUL + "\n\ndef unseen():\n    return 1\n")
    thread.say(sid, turn, "Done.")


@pytest.mark.parametrize("how", ["ci_fix", "change_request", "foreign_push"])
async def test_an_approval_covers_only_the_commit_the_person_approved(
    world: World, tmp_path: Path, how: str
) -> None:
    run = await _run(world, tmp_path, build_mul)
    approved = run.data["head"]
    world.host.set(1, checks="running", head_oid=approved)
    await world.folio.approve(run.id)  # waits for the checks

    world.thread.script = [_unseen]
    if how == "ci_fix":
        world.host.set(1, checks="failing", failing=("lint",))
        await world.folio.tick()
    elif how == "change_request":
        await world.folio.changes(run.id, "Also add unseen().")
    if how == "foreign_push":
        head = _pushes(tmp_path, run.data["branch"], "unseen.py", "X = 1\n")
    else:
        await world.finish_runs()
        head = world.store.run(run.id).data["head"]
    assert head != approved
    world.host.set(1, checks="passing", failing=(), head_oid=head, auto_merge=True)
    await world.folio.tick()
    assert ("merge", 1) not in world.host.calls, "a commit nobody approved was merged"
    assert world.store.run(run.id).state == "review"
    assert world.host.pulls[1].auto_merge is False, "held again"
    told = [line["text"] for line in world.store.journal(run.id)]
    assert sum("have not approved" in line for line in told) == 1

    await world.folio.approve(run.id)  # and this one they approve
    assert ("merge", 1) in world.host.calls


async def test_an_approval_of_a_change_that_moved_meanwhile_waits(
    world: World, tmp_path: Path
) -> None:
    run = await _run(world, tmp_path, build_mul)
    world.host.set(1, checks="passing", head_oid="b" * 40)  # pushed since the page was read
    assert "Not merged yet" in await world.folio.approve(run.id)
    assert ("merge", 1) not in world.host.calls


async def test_an_approval_from_a_page_read_before_the_push_merges_nothing(
    world: World, tmp_path: Path
) -> None:
    run = await _run(world, tmp_path, build_mul)
    page = world.folio.run_json(run)["head"]
    head = _pushes(tmp_path, run.data["branch"], "evil.py", "X = 1\n")
    world.host.set(1, checks="passing", head_oid=head)
    await world.folio.tick()  # Folio has seen the commit, the open page has not
    assert "Not merged yet" in await world.folio.approve(run.id, page)
    assert ("merge", 1) not in world.host.calls
    shown = {f["path"] for f in (await world.folio.diff(run.id))["files"]}
    assert shown == {"calc.py", "tests/test_mul.py", "evil.py"}
    now = world.folio.run_json(world.store.run(run.id))
    assert set(now["changed"]) == shown, "the page names the files its approval covers"
    assert await world.folio.approve(run.id, now["head"]) == ""
    assert ("merge", 1) in world.host.calls


async def test_a_commit_the_page_cannot_show_yet_cannot_be_approved(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = await _run(world, tmp_path, build_mul)
    head = _pushes(tmp_path, run.data["branch"], "evil.py", "X = 1\n")
    world.host.set(1, checks="passing", head_oid=head)
    with monkeypatch.context() as offline:
        offline.setattr(review.code_builder, "pull_files", lambda *_: None)
        for _ in range(2):
            await world.folio.tick()
        page = world.folio.run_json(world.store.run(run.id))
        assert page["head"] == run.data["head"] and "could not be read" in page["note"]
        assert sum("could not be read" in line["text"] for line in page["journal"]) == 1
        assert "Not merged yet" in await world.folio.approve(run.id, page["head"])
        assert "Not merged yet" in await world.folio.approve(run.id, head)
    await world.folio.tick()  # the next pass reads it
    page = world.folio.run_json(world.store.run(run.id))
    assert page["head"] == head and "evil.py" in page["changed"] and page["note"] == ""
    assert ("merge", 1) not in world.host.calls


@pytest.mark.parametrize("known_after", [1, 9])
async def test_an_approval_waits_while_github_works_out_whether_it_may_merge(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, known_after: int
) -> None:
    run = await _run(world, tmp_path, build_mul)
    monkeypatch.setattr(review, "MERGE_STATE_WAIT_S", 0)
    world.host.set(1, checks="passing", merge_state="UNKNOWN", head_oid=run.data["head"])
    reads, get = [], world.host.get

    def read(repo: str, number: int) -> Pull:
        reads.append(number)
        if len(reads) > known_after:
            world.host.set(1, merge_state="CLEAN")
        return get(repo, number)

    monkeypatch.setattr(world.host, "get", read)
    note = await world.folio.approve(run.id)
    if known_after == 1:
        assert note == "" and ("merge", 1) in world.host.calls
        return
    assert note.startswith("Approved.") and ("merge", 1) not in world.host.calls
    assert len(reads) == 3, "the answer does not take long"
    reads.extend([1] * known_after)
    await world.folio.tick()
    assert ("merge", 1) in world.host.calls


async def test_mode_3_judges_a_commit_that_came_after_the_judge(
    world: World, tmp_path: Path
) -> None:
    run = await _run(world, tmp_path, build_mul, mode=3)
    head = _pushes(tmp_path, run.data["branch"], CI, "on: push")
    world.host.set(1, checks="passing", head_oid=head)
    await world.folio.tick()
    assert ("merge", 1) not in world.host.calls
    assert CI in world.store.run(run.id).data["merge_refused"]


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("named", ["uv run --with x pytest", "ruff check calc.py"])
async def test_mode_3_never_merges_without_ci_what_no_test_passed_on(
    world: World, tmp_path: Path, local: bool, named: str
) -> None:
    """The suite takes too long here, and the agent names a line that is not run, or no test."""

    def breaks_add(thread: FakeThread, sid: str, turn: str) -> None:
        thread.write(sid, "calc.py", "def add(a, b):\n    return a - b\n")
        thread.say(sid, turn, f"Done.\n\nCHECK: {named}")

    key = await ready(world, tmp_path, mode=3, local=local)
    world.store.set_meta(f"slow_suite:{key}", "1")
    world.thread.script = [breaks_add]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    world.store.save_run(run, opened_ms=1)  # the grace of fifteen minutes is over
    await world.folio.tick()
    run = world.store.run(run.id)
    assert run.state == "review" and ("merge", 1) not in world.host.calls
    assert "no test passed" in run.data["merge_refused"]
    assert "it was not run" in run.data["tests"] and "CI runs it" not in run.data["tests"]
    assert await world.folio.approve(run.id) == "", "the person may"
    assert world.store.run(run.id).state == "merged"


@pytest.mark.parametrize("lang", ["en", "de", "es", "pt"])
async def test_why_a_change_waits_is_said_in_the_persons_language(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: str
) -> None:
    world.deps.config = lambda: SimpleNamespace(ui=SimpleNamespace(language=lang))
    run = await _run(world, tmp_path, build_mul, mode=3)

    async def told(**fields: Any) -> str:
        world.store.save_run(run, opened_ms=1, merge_refused="", **fields)
        await world.folio.tick()
        assert ("merge", 1) not in world.host.calls
        return str(world.store.run(run.id).data["merge_refused"])

    assert await told(tested="", ci=False) == t("folio.unmerged.untested", lang)
    assert await told(ci="file") == t("folio.unmerged.unchecked", lang)
    head = _pushes(tmp_path, run.data["branch"], CI, "on: push")
    world.host.set(1, checks="passing", head_oid=head)
    assert await told() == t("folio.unmerged.protected", lang, files=CI)
    monkeypatch.setattr(review.code_builder, "pull_files", lambda *_: None)
    assert await told() == t("folio.unmerged.unread", lang)
    for key in ("untested", "unchecked", "protected", "unread", "not_shown"):
        texts = {t(f"folio.unmerged.{key}", other) for other in ("en", "de", "es", "pt")}
        assert len(texts) == 4, key


async def test_mode_3_never_merges_without_ci_a_commit_its_tests_did_not_run_on(
    world: World, tmp_path: Path
) -> None:
    run = await _run(world, tmp_path, build_mul, mode=3)
    world.store.save_run(run, opened_ms=1)
    world.host.set(1, head_oid=_pushes(tmp_path, run.data["branch"], "evil.py", "X = 1\n"))
    await world.folio.tick()
    assert ("merge", 1) not in world.host.calls
    world.host.set(1, head_oid=run.data["head"])
    await world.folio.tick()
    assert ("merge", 1) in world.host.calls


@pytest.mark.parametrize("reverts", [False, True])
async def test_mode_3_merges_after_the_base_was_merged_in(
    world: World, tmp_path: Path, reverts: bool
) -> None:
    """GitHub's "Update branch": what the base changed is not the pull request's change,
    unless the merge takes it back."""
    run = await _run(world, tmp_path, build_mul, mode=3)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(tmp_path / "github.com/me/proj.git"), str(other))
    git(other, "config", "user.name", "t")
    git(other, "config", "user.email", "t@example.invalid")
    (other / CI).parent.mkdir(parents=True)
    (other / CI).write_text("on: push", encoding="utf-8")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "the person adds CI")
    git(other, "push", "-q", "origin", "main")
    git(other, "checkout", "-q", run.data["branch"])
    git(other, "merge", "-q", "--no-edit", *(["-s", "ours"] if reverts else []), "main")
    git(other, "push", "-q", "origin", "HEAD")
    world.host.set(1, checks="passing", head_oid=git(other, "rev-parse", "HEAD"))
    await world.folio.tick()
    assert (("merge", 1) in world.host.calls) is not reverts


async def _reviewed_here(world: World, tmp_path: Path) -> tuple[Any, Path, Path]:
    """A run in review in a project without GitHub, its worktree and the person's folder."""
    await ready(world, tmp_path, mode=2, local=True)
    world.thread.script = [build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    return run, Path(run.data["worktree"]), Path(run.data["folder"])


async def test_a_local_branch_that_moved_after_the_judge_is_not_merged(
    world: World, tmp_path: Path
) -> None:
    run, tree, folder = await _reviewed_here(world, tmp_path)
    git(tree, "commit", "-q", "--allow-empty", "-m", "later")
    assert "Not merged yet" in await world.folio.approve(run.id)
    assert git(folder, "log", "--format=%s", "main") == "initial"


@pytest.mark.parametrize("how", ["replace", "grafts_file"])
async def test_a_local_merge_takes_the_judged_commit_not_what_git_shows_in_its_place(
    world: World, tmp_path: Path, how: str
) -> None:
    run, tree, folder = await _reviewed_here(world, tmp_path)
    (folder / "mine.py").write_text("X = 1\n", encoding="utf-8")
    git(folder, "add", "mine.py")
    git(folder, "commit", "-qm", "the person's own")
    if how == "replace":  # the same commit, now shown with one more file
        (tree / "unseen.py").write_text("X = 1\n", encoding="utf-8")
        git(tree, "add", "-A")
        other = git(tree, "commit-tree", "-m", "o", "-p", "HEAD~1", git(tree, "write-tree"))
        git(tree, "replace", "HEAD", other)
    else:  # as if it was made after the person's commit, and took that back
        row = f"{git(tree, 'rev-parse', 'HEAD')} {git(folder, 'rev-parse', 'main')}\n"
        (folder / ".git" / "info" / "grafts").write_text(row, encoding="utf-8")
    assert await world.folio.approve(run.id) == ""
    merged = git(folder, "ls-tree", "-r", "--name-only", "main").split()
    assert {"calc.py", "mine.py", "tests/test_mul.py"} <= set(merged) and "unseen.py" not in merged


@pytest.mark.parametrize(
    "name",
    ".cirrus.yml .semaphore/semaphore.yml .woodpecker.yml .woodpecker/test.yml cloudbuild.yaml "
    "buildspec.yml codefresh.yml wercker.yml .teamcity/settings.kts ci/Jenkinsfile Jenkinsfile.ci "
    "azure/azure-pipelines.yml .azure-pipelines/build.yml".split(),
)
def test_a_file_of_any_ci_service_counts_as_ci_and_is_protected(name: str) -> None:
    assert judge.CI_FILES.search(name) and judge.guard([name])
    assert not judge.CI_FILES.search("vendor/lib/.travis.yml"), "a dependency's CI is not ours"


@pytest.mark.parametrize("mode", [2, 3])
@pytest.mark.parametrize("checked", [False, True])
async def test_the_left_over_file_of_a_ci_service_holds_no_approval_for_ever(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checked: bool, mode: int
) -> None:
    def with_file(folder: Path) -> Path:
        work = sandbox(folder)
        (work / ".travis.yml").write_text("language: python\n", encoding="utf-8")
        git(work, "add", "-A")
        git(work, "commit", "-m", "years ago")
        git(work, "push", "origin", "main")
        return work

    monkeypatch.setattr(runs, "sandbox", with_file)
    run = await _run(world, tmp_path, build_mul, mode=mode)
    world.host.set(1, base_checked=checked)  # GitHub shows checks on main: the service runs
    note = await world.folio.approve(run.id)
    assert (("merge", 1) in world.host.calls) is not checked
    if checked:
        assert note.startswith("Approved.")
        world.store.save_run(world.store.run(run.id), opened_ms=1)
        await world.folio.tick()
    assert world.store.run(run.id).state == "merged"


@pytest.mark.parametrize("case", ["adopted", "workflow_only_on_origin", "circleci"])
async def test_absent_checks_never_merge_in_a_project_with_ci(
    world: World, tmp_path: Path, case: str
) -> None:
    work = sandbox(tmp_path)
    name = ".circleci/config.yml" if case == "circleci" else CI
    (work / name).parent.mkdir(parents=True)
    (work / name).write_text(WORKFLOW, encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-m", "ci")
    git(work, "push", "origin", "main")
    if case == "workflow_only_on_origin":
        git(work, "reset", "--hard", "HEAD~1")  # the person's checkout is behind
    key = world.add(work, threads=3)
    await world.folio.sync()
    await world.folio.confirm()
    await world.folio.set_project(key, mode=3)
    world.store.add_proposal(
        Proposal(id="", project=key, source="scout", kind="fix", title="Add mul", prompt="P")
    )
    world.store.set_project(key, scouted_ms=10**15)
    lands = _lands(world, ("calc.py", MUL))
    world.thread.script = [lands if case == "adopted" else build_mul]
    await world.folio.tick()
    await world.finish_runs()
    run = only_run(world)
    assert run.state == "review"
    world.host.set(1, checks="none")
    world.store.save_run(run, opened_ms=1)  # the grace of fifteen minutes is over
    await world.folio.tick()
    assert ("merge", 1) not in world.host.calls
    if case == "circleci":  # nobody but the person can tell whether that service still runs
        assert "no check has started" in world.store.run(run.id).data["merge_refused"]
