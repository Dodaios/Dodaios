"""Every merge of a run's commit is settled once, against that commit: a model-based test.

Hypothesis writes the life of one run in review. The person asks for changes, and the
follow-up passes the judge, fails it once first, passes naming no check, changes nothing,
or fails for good; on GitHub its push may be refused, or GitHub not connected; locally the
agent may amend the branch's commit, or bring the default branch in after the person
committed there. The person merges the change, on GitHub or locally (locally as a
fast-forward, with a merge commit, squashed or rebased), at whatever commit it stands,
also while a follow-up is being built, or adds a commit of their own first; or approves
it, with CI that is still running and passes later. The app restarts, and a second process looks at
a merge at the same moment as the first. Folio's own builder, judge and review run each
step on real git repositories, with the fake coding thread and a fake GitHub. A step is
one thing the person does and Folio's pass after it: the end of a run wakes Folio's loop
at once, and the person acts between passes.

After every step a model holds Folio to the rule (``docs/folio.md``, "Reusable checks").
The model knows which checks each version named and whether it passed, and which commits
were merged; it does not know how Folio settles merges:

- the checks Folio keeps (active or archived) are exactly those the judge passed on the
  merged commits, the model's own book of what passed on which commit, and nothing else;
- every merge Folio has seen by then is settled exactly once, in the order seen.

Derandomized, no example database, no deadline: the same lives every run.
"""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, Phase, example, find, given, settings
from hypothesis import strategies as st

from dodaios.agentic_ide.github_link import GitHubError
from dodaios.folio.github import Pull
from dodaios.folio.store import FolioStore
from dodaios.self_build.code import gitcmd
from tests.unit.self_build.code_sandbox import git, sandbox

from .test_folio_runs import only_run, ready
from .world import FakeHost, FakeThread, World, make_world, settled_by_settle_merge

pytestmark = pytest.mark.usefixtures(settled_by_settle_merge.__name__)

#: What a version adds, and the check it names for it: a file that compiles, or one that
#: does not. ``py_compile`` is a check, and a quick one; the project has no test suite of
#: its own, so a judgement runs only the checks: a life judges many versions.
OK, BAD = "V = 1\n", "V = (\n"
#: The first version's check.
FIRST = "python -m py_compile extra/v0.py"
#: What a follow-up that changes nothing names: a check that passes on the commit as it is.
AGAIN = "python -m py_compile calc.py"
PERSON = ("-c", "user.email=p@x", "-c", "user.name=p")


class GitHub(FakeHost):
    """The fake GitHub, as GitHub answers where a run's life needs it: an open pull
    request's head follows its branch (and its checks start again), a merged one stays at
    the commit it merged, a pull request is opened only with commits that are not merged
    yet, and only an open one merges."""

    def _remote(self) -> Path:
        return self.root / "github.com" / "me" / "proj.git"

    def tip(self, branch: str) -> str:
        return gitcmd.out(
            ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], self._remote()
        )

    def _fresh(self, number: int) -> Pull:
        pull = self.pulls[number]
        head = self.tip(pull.url.partition("#")[2]) if pull.state == "OPEN" else ""
        if head and head != pull.head_oid:
            self.set(number, head_oid=head, checks="none")
        return self.pulls[number]

    def get(self, repo: str, number: int) -> Pull:
        return self._fresh(number)

    def find(self, repo: str, branch: str) -> Pull | None:
        for number in list(self.pulls):
            self._fresh(number)
        return super().find(repo, branch)

    def create(
        self, repo: str, *, head: str, base: str, title: str, body: str, draft: bool
    ) -> Pull:
        tip = self.tip(head)
        for pull in self.pulls.values():
            merged = pull.state == "MERGED" and pull.url.endswith(head)
            ancestor = ["merge-base", "--is-ancestor", tip, pull.head_oid]
            if merged and gitcmd.git(ancestor, self._remote()).ok:
                raise GitHubError(f"No commits between {base} and {head}")
        return super().create(repo, head=head, base=base, title=title, body=body, draft=draft)

    def merge(self, pull: Pull) -> None:
        if self.pulls[pull.number].state != "OPEN":
            raise GitHubError("Pull request is not open")
        super().merge(pull)


# ------------------------------------------------------------------ the person's steps


@dataclass(frozen=True)
class FollowUp:
    """The person asks for changes. ``kind``: the version passes the judge with its check
    (``new``); the check fails once and passes the next time (``fix``); the check fails
    and the agent names none the next time, which passes then (``quiet``); the agent
    changes nothing and names one more check (``nothing``); or the check keeps failing and
    the follow-up fails (``broken``). ``earlier``: the version names the first version's
    check too. ``meanwhile``: the person merges the change as it stands while the agent
    works. ``reach`` (GitHub): its push goes through, is refused, or GitHub is not
    connected. ``branch`` (locally): the agent amends the branch's commit (``amend``), or
    the person commits on the default branch and the agent merges it in (``sync``)."""

    kind: str
    earlier: bool
    meanwhile: bool
    reach: str
    branch: str = ""


@dataclass(frozen=True)
class Merge:
    """The person merges the change as it stands; ``own``: after a commit of their own.
    ``two``: a second process over the same files looks at the same moment as the first.
    ``how`` (locally): ``merge`` (a fast-forward where it can), ``noff`` (a merge commit),
    ``squash`` or ``rebase``."""

    own: bool
    two: bool
    how: str = "merge"


@dataclass(frozen=True)
class Approve:
    """The person approves the change on the page; on GitHub its CI shows ``ci`` then."""

    ci: str


@dataclass(frozen=True)
class Passes:
    """The pull request's CI passes."""


@dataclass(frozen=True)
class Restart:
    """The app restarts: a new store and a new Folio over the same files."""


@st.composite
def lives(draw: st.DrawFn) -> tuple[str, int, list[Any]]:
    """Where the run lives (GitHub in mode 2 or 3, or a local branch), up to four steps
    that leave it in review or end it on the way, and a last one that may end it. A
    follow-up is the step drawn most; one in three happens while the person merges. A
    follow-up that brings the default branch in changes something: one that changed
    nothing would hand over a commit of the default branch (``docs/folio.md`` says how
    Folio reads that)."""
    host, mode = draw(st.sampled_from([("github", 2), ("github", 3), ("local", 2)]))
    local = host == "local"
    reach = [""] if local else ["pushed", "pushed", "refused", "offline"]
    follow_up = st.builds(
        FollowUp,
        kind=st.sampled_from(["new", "new", "fix", "quiet", "nothing", "broken"]),
        earlier=st.booleans(),
        meanwhile=st.sampled_from([False, False, True]),
        reach=st.sampled_from(reach),
        branch=st.sampled_from(["", "", "amend", "sync"] if local else [""]),
    ).filter(lambda step: not (step.branch == "sync" and step.kind == "nothing"))
    hows = ["merge", "noff", "squash", "rebase"] if local else ["merge"]
    merge = st.builds(Merge, own=st.booleans(), two=st.booleans(), how=st.sampled_from(hows))
    on_the_way = [follow_up, follow_up, follow_up, st.just(Restart())]
    if host == "github":
        on_the_way += [st.just(Approve("pending")), st.just(Passes())]
    steps = draw(st.lists(st.one_of(on_the_way), min_size=1, max_size=4))
    last = [merge, st.just(Approve("none"))] + [st.just(Passes())] * (host == "github")
    return host, mode, [*steps, draw(st.one_of(last))]


def land(folder: Path, branch: str, how: str) -> None:
    """The person lands the run's local branch on the default branch, ``how`` as :class:`Merge`
    says."""
    if how in ("merge", "noff"):
        git(folder, *PERSON, "merge", "-q", "--no-edit", *["--no-ff"] * (how == "noff"), branch)
    elif how == "squash":
        git(folder, *PERSON, "merge", "-q", "--squash", branch)
        git(folder, *PERSON, "commit", "-qm", "the change, squashed")
    else:
        git(folder, "checkout", "-q", "-B", "landing", branch)
        git(folder, *PERSON, "rebase", "-q", "main")
        git(folder, "checkout", "-q", "main")
        git(folder, "merge", "-q", "--ff-only", "landing")
        git(folder, "branch", "-q", "-D", "landing")


# ------------------------------------------------------------------ the model


@dataclass
class Model:
    """What must hold, from what the person did and what each version passed."""

    #: Per commit, the checks the judge passed on it.
    proofs: dict[str, set[str]] = field(default_factory=dict)
    #: The merges Folio has seen, each once, in order.
    seen: list[str] = field(default_factory=list)
    over: bool = False
    #: GitHub: the run's pull request, the commit it merged at ("" while open), the commit
    #: the person approved, what its CI shows, and whether Folio saw CI on it since the
    #: last judgement (then no check at all is no longer a pass, ``review._no_ci``).
    pull: int = 1
    merged_at: str = ""
    released: str = ""
    ci: str = "none"
    ci_known: bool = False
    #: Locally: the commit the person merged last, and the one Folio shows on the page.
    merged_last: str = ""
    shown: str = ""

    def see(self, head: str) -> None:
        if head not in self.seen:
            self.seen.append(head)

    def kept(self) -> set[str]:
        return set().union(*(self.proofs.get(head, set()) for head in self.seen))


class Life:
    """One run's life: the person's steps, Folio's passes, and the model beside them."""

    def __init__(self, world: World, tmp: Path, host: str, mode: int) -> None:
        self.world, self.tmp, self.host, self.mode = world, tmp, host, mode
        self.model = Model()
        self.key = self.run_id = ""
        self.version = 0

    # ---- what the model reads off git: the names of commits, never what Folio decided

    def tip(self) -> str:
        """The commit the run's branch stands at in its worktree."""
        return git(Path(self.run.data["worktree"]), "rev-parse", "HEAD")

    def head(self) -> str:
        """The change as it stands: the pull request's head, or the local branch's tip."""
        if self.host == "github":
            assert isinstance(self.world.host, GitHub)
            return self.world.host.tip(str(self.run.data["branch"]))
        return git(Path(self.run.data["folder"]), "rev-parse", str(self.run.data["branch"]))

    @property
    def run(self) -> Any:
        return self.world.store.run(self.run_id)

    # ---- the life

    async def begin(self) -> None:
        work = sandbox(self.tmp)
        git(work, "rm", "-q", "-r", "tests")
        (work / "pyproject.toml").write_text('[project]\nname = "proj"\n', encoding="utf-8")
        # py_compile writes bytecode beside the file: a version that changes nothing commits none.
        (work / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        git(work, "add", ".gitignore")
        git(work, "commit", "-qam", "no suite of its own")
        git(work, "push", "-q", "origin", "main")
        local = self.host == "local"
        self.key = await ready(self.world, self.tmp, mode=self.mode, local=local, work=work)
        # A project with no tests of its own starts nothing unsealed.
        await self.world.folio.seal(self.world.store.proposals()[0].id)

        def build(thread: FakeThread, sid: str, turn: str) -> None:
            thread.write(sid, "extra/v0.py", OK)
            thread.say(sid, turn, f"Added it.\n\nCHECK: {FIRST}")

        self.world.thread.script = [build]
        await self.world.folio.tick()
        await self.world.finish_runs()
        self.run_id = only_run(self.world).id
        first = self.tip()
        assert self.run.state == "review", self.run.note
        self.model.proofs[first] = {FIRST}
        self.model.shown = first
        self.check()

    async def look(self) -> None:
        """Folio's pass, and what it must have seen."""
        head = "" if self.model.over else self.head()
        await self.world.folio.tick()
        self.saw(head)

    def saw(self, head: str) -> None:
        """What Folio's pass sees, the change standing at ``head`` as it began."""
        model = self.model
        if model.over:
            return
        if self.host == "local":
            if model.merged_last:
                model.see(model.merged_last)
                model.over = model.merged_last == head
            return
        if model.merged_at:
            model.see(model.merged_at)
            model.over = True
            return
        model.ci_known = model.ci_known or model.ci != "none"
        approved = model.released == head
        passing = model.ci == "passing" and (self.mode >= 3 or approved)
        if passing or approved and model.ci == "none" and not model.ci_known:
            model.see(head)
            model.over = True

    async def step(self, step: Any) -> None:
        if self.model.over:
            return
        if isinstance(step, FollowUp):
            await self.follow_up(step)
        elif isinstance(step, Merge):
            await self.merge(step)
        elif isinstance(step, Approve):
            await self.approve(step)
        elif isinstance(step, Passes):
            if self.host == "github":
                self.world.host.set(self.model.pull, checks="passing")
                self.model.ci = "passing"
            await self.look()
        else:
            await self.world.restart()
            await self.look()
        self.check()

    async def two_look(self) -> None:
        """Folio's pass, and a second process's over the same files at the same moment."""
        world, head = self.world, self.head()
        store = FolioStore(world.db)
        assert world.make_folio is not None
        other = world.make_folio(replace(world.deps, store=store, stopping=set()))
        await asyncio.gather(world.folio.tick(), other.tick())
        await other.close()
        store.close()
        self.saw(head)

    async def follow_up(self, step: FollowUp) -> None:
        world, model = self.world, self.model
        self.version += 1
        path = f"extra/v{self.version}.py"
        command = f"python -m py_compile {path}"
        named = {AGAIN if step.kind == "nothing" else command} | (
            {FIRST} if step.earlier else set()
        )
        said = "\n".join(f"CHECK: {line}" for line in sorted(named))
        github = self.host == "github"
        before = self.head()

        def person() -> None:
            if not step.meanwhile:
                return
            head = self.head()
            if github and not model.merged_at:
                world.host.set(model.pull, state="MERGED", head_oid=head)
                model.merged_at = head
            elif not github:
                folder = Path(self.run.data["folder"])
                git(folder, *PERSON, "merge", "-q", "--no-edit", self.run.data["branch"])
                model.merged_last = head

        def first(thread: FakeThread, sid: str, turn: str) -> None:
            person()
            worktree = Path(thread.folders[sid])
            if step.branch == "sync":  # nothing of the run is merged by it
                folder = Path(self.run.data["folder"])
                (folder / f"MAIN_{self.version}.md").write_text("mine\n", encoding="utf-8")
                git(folder, "add", "-A")
                git(folder, *PERSON, "commit", "-qm", "a commit of my own")
                git(worktree, *PERSON, "merge", "-q", "--no-edit", "main")
            if step.kind == "nothing":
                thread.say(sid, turn, f"Nothing needed to change.\n\n{said}")
                return
            thread.write(sid, path, OK if step.kind == "new" else BAD)
            if step.branch == "amend":
                git(worktree, "add", "-A")
                git(worktree, *PERSON, "commit", "-q", "--amend", "--no-edit")
            thread.say(sid, turn, f"Done as asked.\n\n{said}")

        def fixed(thread: FakeThread, sid: str, turn: str) -> None:
            thread.write(sid, path, OK)
            thread.say(sid, turn, f"Fixed it.\n\n{said}")

        def again(thread: FakeThread, sid: str, turn: str) -> None:
            thread.say(sid, turn, f"It is right as it is.\n\n{said}")

        # The default answer of the fake thread names no check: "quiet" passes on it.
        then = {"fix": [fixed], "broken": [again] * 6}.get(step.kind, [])

        assert isinstance(world.host, GitHub)
        hook = world.host._remote() / "hooks" / "pre-receive"
        if github and step.reach == "refused":
            hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
            hook.chmod(0o755)
        if github and step.reach == "offline":
            world.deps.host = lambda: None
        world.thread.script = [first, *then]
        await world.folio.changes(self.run_id, "Do a little more.")
        await world.finish_runs()
        world.deps.host = lambda: world.host
        hook.unlink(missing_ok=True)
        model.ci_known = False  # the judge read the project's CI again

        if step.kind != "broken":
            tip = self.tip()
            model.proofs.setdefault(tip, set()).update(set() if step.kind == "quiet" else named)
            if github and step.reach != "offline":
                self.published(tip, before, pushed=step.reach == "pushed")
            elif not github:
                model.shown = tip
        await self.look()

    def published(self, tip: str, before: str, *, pushed: bool) -> None:
        """The follow-up passed, and Folio hands it over on GitHub (``builder._pull_for``):
        a pull request merged meanwhile is seen then; the push may be refused; a new
        commit gets a pull request of its own, or moves the open one (an approval and
        what CI showed were for the commit before)."""
        model = self.model
        if model.merged_at:
            model.see(model.merged_at)
            if pushed and tip != model.merged_at:
                model.pull, model.merged_at = len(self.world.host.pulls), ""
                model.released, model.ci = "", "none"
        elif pushed and tip != before:
            model.released, model.ci = "", "none"

    async def merge(self, step: Merge) -> None:
        world, model = self.world, self.model
        run = self.run
        if self.host == "github":
            if step.own:
                self.push_own(str(run.data["branch"]))
            head = self.head()
            world.host.set(model.pull, state="MERGED", head_oid=head)
            model.merged_at = head
        else:
            if step.own:
                worktree = Path(run.data["worktree"])
                (worktree / f"NOTE_{self.version}.md").write_text("mine\n", encoding="utf-8")
                git(worktree, "add", "-A")
                git(worktree, *PERSON, "commit", "-qm", "a note of my own")
            land(Path(run.data["folder"]), str(run.data["branch"]), step.how)
            model.merged_last = self.head()
        await (self.two_look() if step.two else self.look())

    def push_own(self, branch: str) -> None:
        person = self.tmp / f"person{self.version}"
        if not person.exists():
            assert isinstance(self.world.host, GitHub)
            git(self.tmp, "clone", "-q", str(self.world.host._remote()), str(person))
        git(person, "fetch", "-q", "origin")
        git(person, "checkout", "-q", "-B", branch, f"origin/{branch}")
        (person / "NOTE.md").write_text(f"mine {self.version}\n", encoding="utf-8")
        git(person, "add", "-A")
        git(person, *PERSON, "commit", "-qm", "a note of my own")
        git(person, "push", "-q", "origin", branch)

    async def approve(self, step: Approve) -> None:
        world, model = self.world, self.model
        if self.host == "local":
            tip = self.tip()
            await world.folio.approve(self.run_id)
            if tip == model.shown:  # Folio merges the commit its page shows, and no other
                model.see(model.shown)
                model.over = True
            await self.look()
            return
        world.host.set(model.pull, checks=step.ci)
        model.ci = step.ci
        await world.folio.approve(self.run_id)
        head = self.head()
        if step.ci == "none" and not model.ci_known:
            model.see(head)
            model.over = True
        else:
            model.released = head
        await self.look()

    def check(self) -> None:
        """What must hold after every step."""
        run, model = self.run, self.model
        assert (run.state == "merged") == model.over, (run.state, run.note, model)
        assert self.world.store.merges(self.run_id) == model.seen, "each merge settled once"
        kept = {c.command for c in self.world.store.checks(self.key) if c.state != "candidate"}
        assert kept == model.kept(), "exactly what the merged commits passed"


async def live(tmp: Path, host: str, mode: int, steps: list[Any]) -> None:
    with pytest.MonkeyPatch.context() as patch:
        world = make_world(tmp, patch)
        world.host = GitHub(tmp)
        world.deps.host = lambda: world.host
        life = Life(world, tmp, host, mode)
        await life.begin()
        for step in steps:
            await life.step(step)
        await world.folio.close()
        world.store.close()


#: The lives Hypothesis writes, beside the explicit ones above each: few, for the time a
#: life takes (about 0.8 s on real git repositories), and the same ones on every run.
LIVES = 20
_LIFE = itertools.count()


@settings(
    max_examples=LIVES,
    derandomize=True,
    database=None,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture],
)
@given(life=lives())
@example(life=("github", 2, [FollowUp("new", False, True, "pushed"), Merge(False, False)]))
@example(life=("local", 2, [FollowUp("new", False, True, ""), Merge(False, True)]))
@example(life=("local", 2, [FollowUp("new", False, True, "", "amend"), Merge(False, False)]))
@example(life=("local", 2, [FollowUp("new", False, True, "", "sync"), Merge(False, False, "noff")]))
@example(
    life=(
        "local",
        2,
        [FollowUp("new", True, False, "", "sync"), Merge(False, False, "squash")],
    )
)
@example(
    life=(
        "local",
        2,
        [
            FollowUp("broken", False, False, "", "amend"),
            FollowUp("new", False, True, ""),
            Merge(True, False, "rebase"),
        ],
    )
)
@example(
    life=(
        "github",
        2,
        [
            FollowUp("new", False, False, "refused"),
            FollowUp("new", True, False, "offline"),
            Merge(False, True),
        ],
    )
)
@example(
    life=(
        "github",
        2,
        [
            FollowUp("new", False, True, "pushed"),
            FollowUp("fix", True, True, "pushed"),
            Restart(),
            Merge(False, False),
        ],
    )
)
@example(
    life=(
        "local",
        2,
        [
            FollowUp("broken", False, False, ""),
            FollowUp("new", True, True, ""),
            FollowUp("nothing", False, True, ""),
            Approve("none"),
        ],
    )
)
@example(
    life=(
        "github",
        3,
        [
            Approve("pending"),
            FollowUp("nothing", True, False, "pushed"),
            Passes(),
            Merge(True, True),
        ],
    )
)
@example(
    life=(
        "local",
        2,
        [
            FollowUp("new", False, True, ""),
            Restart(),
            FollowUp("fix", True, False, ""),
            Merge(True, True),
        ],
    )
)
@example(life=("github", 2, [FollowUp("nothing", True, True, "pushed"), Merge(False, False)]))
@example(
    life=(
        "github",
        2,
        [
            Approve("pending"),
            FollowUp("new", False, False, "pushed"),
            Passes(),
            Approve("none"),
        ],
    )
)
@example(
    life=(
        "github",
        3,
        [
            FollowUp("new", False, False, "refused"),
            FollowUp("quiet", False, False, "offline"),
            FollowUp("new", True, False, "refused"),
            FollowUp("nothing", False, True, "offline"),
            Merge(False, True),
        ],
    )
)
def test_every_merge_is_settled_once_against_its_own_commit(
    tmp_path: Path, life: tuple[str, int, list[Any]]
) -> None:
    host, mode, steps = life
    folder = tmp_path / f"life{next(_LIFE)}"  # left to pytest: git marks its objects read-only
    folder.mkdir()
    asyncio.run(live(folder, host, mode, steps))


Life_ = tuple[str, int, list[Any]]


def _follow_ups(life: Life_) -> list[FollowUp]:
    return [step for step in life[2] if isinstance(step, FollowUp)]


def _published_meanwhile(life: Life_) -> int:
    """Follow-ups on GitHub that passed and pushed while the person merged."""
    return sum(
        f.meanwhile and f.reach == "pushed" and f.kind != "broken" for f in _follow_ups(life)
    )


def _refused_then_merged_meanwhile(life: Life_) -> bool:
    steps = _follow_ups(life)
    return any(a.kind == "broken" and b.meanwhile for a, b in zip(steps, steps[1:], strict=False))


def _approved_then_passing(life: Life_) -> bool:
    steps = life[2]
    return Approve("pending") in steps and Passes() in steps[steps.index(Approve("pending")) :]


#: What the lives must be able to hold, or the rule goes unexercised where it is easy to
#: break: each is a kind of life :func:`lives` must write.
KINDS_OF_LIFE: dict[str, Callable[[Life_], bool]] = {
    "merged on GitHub while a follow-up was built": lambda life: (
        life[0] == "github" and _published_meanwhile(life) >= 1
    ),
    "merged twice on GitHub while follow-ups were built": lambda life: (
        life[0] == "github" and _published_meanwhile(life) >= 2
    ),
    "merged locally while a follow-up was built": lambda life: (
        life[0] == "local" and any(f.meanwhile for f in _follow_ups(life))
    ),
    "merged locally at a commit the judge refused": lambda life: (
        life[0] == "local" and _refused_then_merged_meanwhile(life)
    ),
    "follow-ups that never reached the pull request": lambda life: (
        life[0] == "github" and {"refused", "offline"} <= {f.reach for f in _follow_ups(life)}
    ),
    **{
        f"a follow-up of the kind {kind}": lambda life, kind=kind: any(
            f.kind == kind for f in _follow_ups(life)
        )
        for kind in ("new", "fix", "quiet", "nothing", "broken")
    },
    "a restart": lambda life: Restart() in life[2],
    "two processes that see one merge": lambda life: any(
        isinstance(step, Merge) and step.two for step in life[2]
    ),
    "a commit of the person's own, merged": lambda life: any(
        isinstance(step, Merge) and step.own for step in life[2]
    ),
    "an approval while CI runs, which passes later": lambda life: (
        life[0] == "github" and _approved_then_passing(life)
    ),
    "mode 3": lambda life: life[1] == 3,
    **{
        f"a local branch landed {how}": lambda life, how=how: (
            life[0] == "local"
            and any(isinstance(step, Merge) and step.how == how for step in life[2])
        )
        for how in ("noff", "squash", "rebase")
    },
    "a follow-up that amends the commit the person merged while it was built": lambda life: any(
        f.meanwhile and f.branch == "amend" and f.kind != "nothing" for f in _follow_ups(life)
    ),
    "a follow-up that brings the default branch in after a merge while it was built": lambda life: (
        any(f.meanwhile and f.branch == "sync" for f in _follow_ups(life))
    ),
    "the default branch brought in with nothing of the run merged": lambda life: any(
        f.branch == "sync" and not f.meanwhile for f in _follow_ups(life)
    ),
}


@pytest.mark.parametrize("kind", list(KINDS_OF_LIFE))
def test_the_lives_hold_every_kind_the_rule_is_about(kind: str) -> None:
    """The generator itself is held to it: a :func:`lives` that can no longer write one of
    these leaves the rule unexercised there, and fails here (drawing only, no life is
    lived)."""
    drawn = settings(max_examples=1_000, derandomize=True, database=None, phases=[Phase.generate])
    assert KINDS_OF_LIFE[kind](find(lives(), KINDS_OF_LIFE[kind], settings=drawn))
