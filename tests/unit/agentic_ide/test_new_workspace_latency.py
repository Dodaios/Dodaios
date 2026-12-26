"""Opening a NEW workspace on this computer answers before its slow chores.

The "New workspace" button waits for ``POST /api/agentic-ide/session``, and the
grid is drawn from its answer. Every millisecond in front of that answer is a
millisecond of dialog the user stares at, so these pin WHAT stands in front of
it rather than how long it takes:

* the folder's trust pre-seed and the resume point run after the answer, and
  no agent starts before the trust is written;
* the history write and the announcement to other windows run after it too;
* the codebase walk does not start while the workspace opens;
* each CLI's PATH lookup and each seat lookup happen once per distinct pick,
  not once per pane;
* the account store is read once per lookup, not once per CLI;
* whether a fresh worktree belongs to its project is read from the files git
  wrote, without starting a git process.

Structural on purpose (call counts, "not yet" before the answer), so a slow CI
machine cannot make them flaky.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import BackgroundTasks

from dodaios import agent_accounts
from dodaios.agentic_ide import file_index, git_ops, resume_store
from dodaios.agentic_ide import session as session_mod
from dodaios.agentic_ide.session import Registry
from dodaios.ui.web import agentic_ide_routes as routes
from dodaios.workspace import trust
from tests.fakes.fake_pty_manager import FakePtyManager


@pytest.fixture
def fake_pty() -> FakePtyManager:
    return FakePtyManager()


@pytest.fixture
def registry(fake_pty: FakePtyManager, monkeypatch: pytest.MonkeyPatch) -> Registry:
    monkeypatch.setattr(session_mod, "agent_argv", lambda name: (f"/usr/bin/{name}",))
    instance = Registry(pty_manager=fake_pty)
    monkeypatch.setattr(routes, "get_registry", lambda: instance)
    return instance


@pytest.fixture
def trusted(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every folder the open-time trust pre-seed marked, in order."""
    seen: list[str] = []

    def _record(root: Path, _agents: list[str], **kwargs: object) -> list[object]:
        if not kwargs.get("config_dirs"):
            seen.append(str(root))
        return []

    monkeypatch.setattr(trust, "ensure_trusted", _record)
    return seen


class _Bus:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def publish(self, event: Any) -> None:
        self.events.append(event)


async def _noop(*_args: object, **_kwargs: object) -> None:
    return None


def _open_request(folder: Path, panes: int) -> routes.StartSessionRequest:
    return routes.StartSessionRequest(
        folder=str(folder),
        terminals=[
            routes.TerminalRequest(agent="claude" if i % 2 else "codex") for i in range(panes)
        ],
    )


# ---------------------------------------------------------------- the answer


async def test_the_answer_comes_before_trust_resume_point_history_and_announcement(
    registry: Registry,
    trusted: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.agentic_ide import recents

    remembered: list[str] = []
    monkeypatch.setattr(recents, "remember", lambda path, **_k: remembered.append(path))
    bus = _Bus()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bus=bus)))
    after_answer = BackgroundTasks()

    answer = await routes.start_session(request, _open_request(tmp_path, 4), after_answer)

    # The grid can be drawn from the answer alone...
    assert answer["session"]["id"] == answer["state"]["active_id"]
    assert len(answer["session"]["terminals"]) == 4
    # ...and none of the chores stood in front of it.
    assert trusted == []
    assert resume_store.load() is None
    assert remembered == []
    assert bus.events == []

    await after_answer()

    assert trusted == [str(tmp_path)]
    saved = resume_store.load()
    assert saved is not None and [w.folder for w in saved.workspaces] == [str(tmp_path)]
    assert remembered == [str(tmp_path)]
    assert [event.reason for event in bus.events] == ["opened"]


async def test_the_answer_carries_the_new_workspace_once_not_twice(
    registry: Registry, trusted: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``session`` and ``state.session`` are the same workspace: built once."""
    built: list[str] = []
    real = session_mod.Session.to_dict

    def _counting(self: session_mod.Session) -> dict[str, Any]:
        built.append(self.id)
        return real(self)

    monkeypatch.setattr(session_mod.Session, "to_dict", _counting)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bus=None)))

    answer = await routes.start_session(request, _open_request(tmp_path, 3), BackgroundTasks())

    assert answer["session"] == answer["state"]["session"]
    assert built == [answer["session"]["id"]]


async def test_a_caller_without_an_answer_to_send_still_gets_everything_done(
    registry: Registry, trusted: list[str], tmp_path: Path
) -> None:
    """Voice, the CLI and tests call ``start`` directly: nothing is left owed."""
    session = await registry.start(str(tmp_path), [{"agent": "claude"}])
    assert session.trusting is not None
    await session.until_trusted()
    assert trusted == [str(tmp_path)]
    assert resume_store.load() is not None


# ------------------------------------------------------------ trust vs. spawn


async def test_no_agent_starts_before_its_folder_is_trusted(
    registry: Registry, fake_pty: FakePtyManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    order: list[str] = []

    def _slow_trust(root: Path, _agents: list[str], **kwargs: object) -> list[object]:
        if not kwargs.get("config_dirs"):
            release.wait(timeout=5)
            order.append("trusted")
        return []

    monkeypatch.setattr(trust, "ensure_trusted", _slow_trust)
    owed: list[tuple[Any, tuple[Any, ...]]] = []
    session = await registry.start(
        str(tmp_path), [{"agent": "claude"}], later=lambda func, *args: owed.append((func, args))
    )
    # The caller's after-the-answer queue never ran (a dropped connection): the
    # pane that attaches begins the seeding itself, and waits for it.
    attach = asyncio.create_task(
        registry.attach(session.terminals[0].key, 80, 24, _noop, _noop, workspace_id=session.id)
    )
    await asyncio.sleep(0.05)
    assert fake_pty.spawns == []
    assert not attach.done()

    release.set()
    await asyncio.wait_for(attach, timeout=5)
    order.append("spawned")
    assert order == ["trusted", "spawned"]
    assert len(fake_pty.spawns) == 1


async def test_two_workspaces_never_rewrite_a_trust_file_side_by_side(
    registry: Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seeding is read-modify-write of one config file: overlapping loses an entry."""
    inside = 0
    peak = 0
    lock = threading.Lock()

    def _slow(_root: Path, _agents: list[str], **_kwargs: object) -> list[object]:
        nonlocal inside, peak
        with lock:
            inside += 1
            peak = max(peak, inside)
        threading.Event().wait(0.05)
        with lock:
            inside -= 1
        return []

    monkeypatch.setattr(trust, "ensure_trusted", _slow)
    sessions = []
    for name in ("a", "b", "c"):
        (tmp_path / name).mkdir()
        sessions.append(await registry.start(str(tmp_path / name), [{"agent": "claude"}]))
    await asyncio.gather(*(s.until_trusted() for s in sessions))
    assert peak == 1


# ------------------------------------------------------------- codebase walk


async def test_the_codebase_walk_waits_until_the_workspace_is_on_screen(
    registry: Registry, trusted: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    primed: list[str] = []
    monkeypatch.setattr(file_index, "build_index_now", primed.append)
    monkeypatch.setattr(session_mod, "FILE_INDEX_AFTER_OPEN_S", 0.05)
    (tmp_path / "kept").mkdir()
    (tmp_path / "closed").mkdir()

    kept = await registry.start(str(tmp_path / "kept"), [{"agent": "claude"}])
    closed = await registry.start(str(tmp_path / "closed"), [{"agent": "claude"}])
    assert primed == []
    await registry.end(closed.id)

    await asyncio.sleep(0.2)
    # Started for the workspace still open; not for the one closed meanwhile.
    assert primed == [kept.folder]


async def test_several_workspaces_are_walked_one_after_the_other(
    registry: Registry, trusted: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start that restores several workspaces walks them through the boot queue
    one at a time (ADR-0049), not one walk per workspace at the same moment."""
    from dodaios.core import boot_queue

    inside = 0
    peak = 0
    walked: list[str] = []
    lock = threading.Lock()

    def _slow_walk(root: str) -> None:
        nonlocal inside, peak
        with lock:
            inside += 1
            peak = max(peak, inside)
        threading.Event().wait(0.03)
        with lock:
            inside -= 1
            walked.append(root)

    monkeypatch.setattr(file_index, "build_index_now", _slow_walk)
    monkeypatch.setattr(session_mod, "FILE_INDEX_AFTER_OPEN_S", 0.01)
    monkeypatch.setattr(boot_queue, "DEFAULT_GAP_S", 0.01)
    await boot_queue.reset_boot_queue_for_tests()  # a fresh queue picks up the short gap
    priorities: list[Any] = []
    real_submit = boot_queue.submit

    def _recording_submit(name: str, work: Any, **kwargs: Any) -> Any:
        priorities.append(kwargs.get("priority"))
        return real_submit(name, work, **kwargs)

    monkeypatch.setattr(boot_queue, "submit", _recording_submit)
    sessions = []
    for name in ("a", "b", "c"):
        (tmp_path / name).mkdir()
        sessions.append(await registry.start(str(tmp_path / name), [{"agent": "claude"}]))

    for _ in range(200):
        if len(walked) == 3:
            break
        await asyncio.sleep(0.01)
    await boot_queue.close_boot_queue()

    assert sorted(walked) == sorted(s.folder for s in sessions)
    assert peak == 1
    # Behind everything else queued at start: the brain, the ambient loops,
    # route imports and scans all go first (ADR-0049).
    assert priorities == [boot_queue.LATER] * 3


# ---------------------------------------------------- one lookup per pick


async def test_each_cli_and_each_seat_is_looked_up_once_per_open(
    trusted: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked_up: list[str] = []
    seated: list[tuple[str, str | None]] = []
    real_resolve = session_mod.resolve_account

    def _argv(agent: str) -> tuple[str, ...]:
        looked_up.append(agent)
        return (f"/usr/bin/{agent}",)

    def _resolve(agent: str, requested: str | None) -> str | None:
        seated.append((agent, requested))
        return real_resolve(agent, requested)

    monkeypatch.setattr(session_mod, "agent_argv", _argv)
    monkeypatch.setattr(session_mod, "resolve_account", _resolve)
    registry = Registry(pty_manager=FakePtyManager())

    session = await registry.start(
        str(tmp_path), [{"agent": "claude" if i % 2 else "codex"} for i in range(16)]
    )

    assert len(session.terminals) == 16
    assert sorted(looked_up) == ["claude", "codex"]
    assert sorted(seated) == [("claude", None), ("codex", None)]
    # Every pane still carries its own seat.
    assert {t.account for t in session.terminals if t.agent == "claude"} == {"claude:default"}


def test_a_found_cli_is_not_searched_for_again_until_it_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Checking a CLI and then starting each pane walked PATH every time."""
    spec = session_mod.workspace_agents.get_agent("claude")
    assert spec is not None
    binary = spec.executable or spec.launch_command or spec.name
    folder = tmp_path / "bin"
    folder.mkdir()
    exe = folder / (binary + (".exe" if os.name == "nt" else ""))
    exe.write_bytes(b"")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.setattr("dodaios.core.path_augment.ensure_cli_paths", lambda: [])
    monkeypatch.setattr(session_mod, "_FOUND_BINARIES", {})
    walks: list[str] = []
    real_which = shutil.which

    def _which(name: str, *args: Any, **kwargs: Any) -> str | None:
        walks.append(name)
        return real_which(name, *args, **kwargs)

    monkeypatch.setattr(shutil, "which", _which)

    first = session_mod.agent_argv("claude")
    for _ in range(15):
        assert session_mod.agent_argv("claude") == first
    assert first is not None and Path(first[0]) == exe
    assert walks == [binary]

    exe.unlink()
    assert session_mod.agent_argv("claude") is None
    assert len(walks) > 1


# ----------------------------------------------------------- account store


def test_an_account_lookup_reads_the_store_once(monkeypatch: pytest.MonkeyPatch) -> None:
    work = agent_accounts.create_account("claude", "Work seat")
    agent_accounts.set_active("claude", work.id)
    reads = 0
    real = agent_accounts._read_store

    def _counting() -> dict[str, Any]:
        nonlocal reads
        reads += 1
        return real()

    monkeypatch.setattr(agent_accounts, "_read_store", _counting)

    resolved = agent_accounts.resolve(work.id)
    assert resolved is not None and resolved.id == work.id
    assert reads == 1
    reads = 0
    assert agent_accounts.active_account("claude").id == work.id
    assert reads == 1
    reads = 0
    assert work.id in {account.id for account in agent_accounts.all_accounts()}
    assert reads == 1
    # The built-in login is known without the store at all.
    reads = 0
    assert agent_accounts.resolve(agent_accounts.builtin_id("claude")) is not None
    assert reads == 0


# ------------------------------------------------------------- worktrees


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_a_fresh_worktree_is_matched_to_its_project_without_a_git_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    for key in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{key}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{key}_EMAIL", "test@example.invalid")

    def _git(cwd: Path, *args: str) -> None:
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)

    project, other = tmp_path / "project", tmp_path / "other"
    for repo in (project, other):
        repo.mkdir()
        _git(repo, "init", "-q")
        (repo / "a.txt").write_text("a\n", encoding="utf-8")
        _git(repo, "add", "a.txt")
        _git(repo, "commit", "-qm", "init")
    _git(project, "worktree", "add", "-q", "-b", "agent/one", str(tmp_path / "tree"))
    (project / "sub").mkdir()

    started: list[list[str]] = []
    real_run = git_ops._run

    def _counting_run(args: list[str], *rest: Any, **kwargs: Any) -> Any:
        started.append(args)
        return real_run(args, *rest, **kwargs)

    monkeypatch.setattr(git_ops, "_run", _counting_run)

    assert git_ops.same_repository(tmp_path / "tree", project)
    assert not git_ops.same_repository(other, project)
    assert started == []
    # A folder inside a checkout is git's to answer, as it always was.
    assert git_ops.same_repository(project / "sub", project)
    assert len(started) == 1
