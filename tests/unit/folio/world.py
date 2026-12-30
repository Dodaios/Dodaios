"""A small world for Folio's tests: a scripted coding agent, a fake GitHub, real git.

``FakeThread`` (``tests/fakes/fake_folio_thread.py``) plays the coding
thread: each message it is sent runs the next step of ``script``, which writes
files into the worktree and appends the events a real turn would leave.
``FakeHost`` is GitHub as Folio uses it. The repositories are real git
repositories in a temp folder; nothing reaches the network and no model is
asked.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dodaios.folio.context import Deps
from dodaios.folio.github import Pull
from dodaios.folio.loop import Folio
from dodaios.folio.store import FolioStore, now_ms
from dodaios.folio.supervisor import Verdict, carry_on, looks_unfinished
from dodaios.self_build.code import brief as brief_mod
from dodaios.self_build.code import gitcmd
from dodaios.self_build.code.github import Snapshot
from dodaios.self_build.code.store import CodeStore
from tests.fakes.fake_folio_thread import FakeThread


class FakeHost:
    """GitHub: pull requests by number, with what was asked of them."""

    def __init__(self, root: Path) -> None:
        #: Holds the bare remotes (``code_sandbox.sandbox``): a pull request's head is real.
        self.root = root
        self.pulls: dict[int, Pull] = {}
        self.calls: list[tuple[str, int]] = []
        self.rights = "ADMIN"
        self.refuse_merge = ""
        self.issues: tuple[Any, ...] = ()
        self.bodies: list[str] = []
        #: ``draft`` as each pull request was opened.
        self.drafts: list[bool] = []

    def login(self) -> str:
        return "me"

    def snapshot(self, repo: str) -> Snapshot:
        return Snapshot(
            repo=repo, permission=self.rights, default_branch="main", issues=self.issues
        )

    def permission(self, repo: str) -> str:
        return self.rights

    def find(self, repo: str, branch: str) -> Pull | None:
        return next((p for p in self.pulls.values() if p.url.endswith(branch)), None)

    def get(self, repo: str, number: int) -> Pull:
        return self.pulls[number]

    def mine(self, repo: str) -> list[Pull]:
        return [
            pull
            for pull in self.pulls.values()
            if pull.state == "OPEN" and pull.author == self.login() and not pull.fork
        ]

    def create(
        self, repo: str, *, head: str, base: str, title: str, body: str, draft: bool
    ) -> Pull:
        number = len(self.pulls) + 1
        pull = Pull(
            id=f"PR{number}",
            number=number,
            url=f"https://x/{number}#{head}",
            state="OPEN",
            draft=draft,
            head_oid=gitcmd.out(
                ["rev-parse", "--verify", "--quiet", f"refs/heads/{head}"],
                self.root / "github.com" / f"{repo}.git",
            ),
            base=base,
            author=self.login(),
            created_ms=now_ms(),
        )
        self.pulls[number] = pull
        self.calls.append(("create", number))
        self.bodies.append(body)
        self.drafts.append(draft)
        return pull

    def set(self, number: int, **changes: Any) -> None:
        self.pulls[number] = replace(self.pulls[number], **changes)

    def hold(self, pull: Pull) -> Pull:
        self.calls.append(("hold", pull.number))
        self.set(pull.number, auto_merge=False)
        return self.pulls[pull.number]

    def dequeue(self, pull: Pull) -> Pull:
        if pull.queued:
            self.calls.append(("dequeue", pull.number))
            self.set(pull.number, queued=False)
        return self.pulls[pull.number]

    def ready(self, pull: Pull) -> Pull:
        if pull.draft:
            self.calls.append(("ready", pull.number))
            self.set(pull.number, draft=False)
        return self.pulls[pull.number]

    def release(self, pull: Pull) -> None:
        self.calls.append(("release", pull.number))
        self.set(pull.number, draft=False)

    def merge(self, pull: Pull) -> None:
        if self.refuse_merge:
            from dodaios.agentic_ide.github_link import GitHubError

            raise GitHubError(self.refuse_merge)
        self.calls.append(("merge", pull.number))
        self.set(pull.number, state="MERGED")

    def close(self, pull: Pull) -> None:
        self.calls.append(("close", pull.number))
        self.set(pull.number, state="CLOSED")


async def plain_assess(goal: str, text: str, steps: list[str]) -> Verdict:
    """The assessment without a model: the agent's to-do list and its closing words."""
    reason = looks_unfinished(text, steps)
    return Verdict(not reason, reason, carry_on(reason) if reason else "")


@dataclass
class World:
    folio: Folio
    store: FolioStore
    thread: FakeThread
    host: FakeHost
    deps: Deps
    library: list[Any] = field(default_factory=list)
    reviews: list[dict[str, Any]] = field(default_factory=list)
    seat: Any = None

    def add(self, folder: Path, *, name: str = "", opened: float = 0.0, threads: int = 0) -> str:
        """Put a folder into the library; returns the project's Folio key."""
        from dodaios.folio import activity

        self.library.append(
            SimpleNamespace(
                id=f"p{len(self.library) + 1}",
                path=str(folder),
                name=name or folder.name,
                last_opened_at=opened,
                scratch=False,
                archived=False,
                threads=threads,
            )
        )
        return activity.key_for(activity.main_root(folder) or folder)

    async def finish_runs(self) -> None:
        import asyncio

        while self.folio._runs:
            await asyncio.gather(*list(self.folio._runs.values()), return_exceptions=True)
            await asyncio.sleep(0)


def make_world(tmp_path: Path, monkeypatch: Any) -> World:
    import time

    from dodaios.folio import supervisor

    monkeypatch.setattr(supervisor, "POLL_S", 0.01)

    async def no_model(system: str, prompt: str, max_tokens: int) -> str:
        return "[]"  # a test never asks a model: no ideas, no critique

    from dodaios.self_build import brain

    monkeypatch.setattr(brain, "_override", no_model)
    store = FolioStore(tmp_path / "data" / "folio.db")
    code_store = CodeStore(tmp_path / "data" / "self_build_code.db")
    thread, host = FakeThread(), FakeHost(tmp_path)
    world_ref: list[World] = []

    async def seat() -> tuple[Any, str]:
        chosen = world_ref[0].seat
        return chosen, "" if chosen is not None else "every plan is at its limit"

    async def review(config: Any, **kwargs: Any) -> dict[str, Any]:
        queued = world_ref[0].reviews
        return queued.pop(0) if queued else {"verdict": "pass", "findings": []}

    deps = Deps(
        store=store,
        config=lambda: SimpleNamespace(ui=SimpleNamespace(language="en")),
        thread=thread,
        host=lambda: host,
        seat=seat,
        brief=lambda folder, repo: brief_mod.refresh(code_store, folder, repo=repo)[0],
        assess=plain_assess,
        review=review,
    )
    library: list[Any] = []

    def threads_of(project_id: str) -> list[Any]:
        item = next(p for p in library if p.id == project_id)
        return [
            SimpleNamespace(updated_at=time.time(), title=f"work {n}", preview="")
            for n in range(item.threads)
        ]

    async def no_team(name: str) -> list[str]:
        return []

    folio = Folio(
        deps,
        library_projects=lambda: list(library),
        library_threads=threads_of,
        team_talk=no_team,
    )
    world = World(
        folio=folio,
        store=store,
        thread=thread,
        host=host,
        deps=deps,
        library=library,
        seat=SimpleNamespace(provider="claude", label="Claude Code", drop_env=()),
    )
    world_ref.append(world)
    return world
