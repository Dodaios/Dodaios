"""A small world for Folio's tests: a scripted coding agent, a fake GitHub, real git.

``FakeThread`` (``tests/fakes/fake_folio_thread.py``) plays the coding
thread: each message it is sent runs the next step of ``script``, which writes
files into the worktree and appends the events a real turn would leave.
``FakeHost`` is GitHub as Folio uses it. The repositories are real git
repositories in a temp folder; nothing reaches the network and no model is
asked.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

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
        """As GitHub answers it: the branch's open pull request, else its newest."""
        found = [p for p in reversed(self.pulls.values()) if p.url.endswith(branch)]
        return next((p for p in found if p.state == "OPEN"), found[0] if found else None)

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
    #: Folio's file, and how the app makes a Folio over it (:meth:`restart`).
    db: Path = Path()
    make_folio: Callable[[Deps], Folio] | None = None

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

    async def restart(self) -> None:
        """The app restarts: a new store and a new Folio over the same file. GitHub and the
        coding threads are not the app's: they stay as they are."""
        assert self.make_folio is not None
        await self.folio.close()
        self.store.close()
        self.store = FolioStore(self.db)
        self.deps = replace(self.deps, store=self.store, stopping=set())
        self.folio = self.make_folio(self.deps)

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

    def make_folio(deps: Deps) -> Folio:
        return Folio(
            deps,
            library_projects=lambda: list(library),
            library_threads=threads_of,
            team_talk=no_team,
        )

    world = World(
        folio=make_folio(deps),
        store=store,
        thread=thread,
        host=host,
        deps=deps,
        library=library,
        seat=SimpleNamespace(provider="claude", label="Claude Code", drop_env=()),
        db=tmp_path / "data" / "folio.db",
        make_folio=make_folio,
    )
    world_ref.append(world)
    return world


@pytest.fixture
def settled_by_settle_merge(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[str, str]]]:
    """Hold Folio to it while a test runs: a merge is settled, and a check kept, only by
    ``review.settle_merge``. The store's ``keep_merged`` called by anything else is a
    failure of the test, though Folio's loop logs and survives it. Yields the ``(run,
    commit)`` pairs that function was given, in order."""
    from dodaios.folio import review

    given: list[tuple[str, str]] = []
    inside: list[bool] = []
    past: list[str] = []
    settle_merge, keep_merged = review.settle_merge, FolioStore.keep_merged

    def settling(deps: Deps, run: Any, head: str, **kwargs: Any) -> bool:
        given.append((run.id, head))
        inside.append(True)
        try:
            return settle_merge(deps, run, head, **kwargs)
        finally:
            inside.pop()

    def keeping(store: FolioStore, run_id: str, head: str, **kwargs: Any) -> bool:
        if not inside:
            past.append(f"{run_id} at {head}")
        return keep_merged(store, run_id, head, **kwargs)

    monkeypatch.setattr(review, "settle_merge", settling)
    monkeypatch.setattr(FolioStore, "keep_merged", keeping)
    yield given
    assert not past, f"merges settled past review.settle_merge: {past}"
