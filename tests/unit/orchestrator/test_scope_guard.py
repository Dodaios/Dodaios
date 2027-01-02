"""Orders share ownership before delivery, and release it on every exit."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest

from dodaios.orchestrator.verification import scope_guard as guard
from dodaios.orchestrator.verification import workdir
from dodaios.orchestrator.verification.store import VerificationStore
from dodaios.rsi import repo_identity
from tests.fakes.canary_repository import git


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    project = tmp_path / "example"
    project.mkdir()
    git(project, "init", "-q")
    git(project, "config", "user.name", "Test")
    git(project, "config", "user.email", "test@example.com")
    (project / "app.py").write_text("value = 1\n", encoding="utf-8")
    git(project, "add", "app.py")
    git(project, "commit", "-qm", "base")
    return project


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    data = VerificationStore(tmp_path / "verification.db")
    monkeypatch.setattr(guard, "_claims", {})
    previous = workdir.dirs()
    workdir.set_dirs(workdir.WorkDirs(data, making=False, free_bytes=lambda _: 10**10))
    try:
        yield data
    finally:
        workdir.set_dirs(previous)
        data.close()


@pytest.mark.parametrize("second", ["app.py", "other.py"])
async def test_batch_allocates_before_send_and_localizes_without_setup(repo, second, monkeypatch):
    from dodaios.agentic_ide import project_scripts

    monkeypatch.setattr(
        project_scripts, "run_worktree_setup", lambda *_a, **_kw: pytest.fail("unrequested setup")
    )
    folder = str(repo)
    assert await guard.reserve("first", folder, "Fix ./app.py", "task") is None
    (repo / "app.py").write_text("unfinished", encoding="utf-8")
    made = await guard.reserve("second", folder, f"Fix {repo / second}", "task")
    assert made
    assert (Path(made.folder) / "app.py").read_text(encoding="utf-8") == "value = 1\n"
    assert (repo / "app.py").read_text(encoding="utf-8") == "unfinished"
    assert not git(Path(made.folder), "status", "--porcelain")
    resolution = await guard.activate("second", "s2", made.folder, "localized prompt")
    assert resolution.isolated and not guard.blocked(resolution)
    assert resolution.claim.paths == (second,)
    assert resolution.overlaps == (("app.py",) if second == "app.py" else ())
    assert "Do not modify: other checkouts" in guard.boundaries("edit", resolution)
    assert not guard.blocked(await guard.activate("first", "s1", folder, "edit"))


async def test_existing_threads_with_disjoint_scopes_share_checkout(repo):
    await guard.activate("one", "s1", str(repo), "Fix src/api/ and src/other.py")
    result = await guard.activate("two", "s2", str(repo), "Fix src/apis/core.py.")
    assert not guard.blocked(result)
    assert result.excluded == ("src/api", "src/other.py")
    text = guard.boundaries("edit", result)
    assert "Owned paths (repository-relative): src/apis/core.py" in text
    assert "Do not modify: src/api, src/other.py" in text


@pytest.mark.parametrize("reason", ["disk", "shared", "git", "unsafe"])
async def test_unsafe_isolation_falls_back_to_first_reservation_wins(
    repo, store, monkeypatch, reason
):
    from dodaios.agentic_ide import git_ops

    if reason == "disk":
        workdir.set_dirs(workdir.WorkDirs(store, making=False, free_bytes=lambda _: 1))
    elif reason == "shared":
        shared = [repo_identity.repo_id(repo)]
        workdir.set_dirs(workdir.WorkDirs(store, making=False, shared=shared))
    elif reason == "git":
        def fail(*args, **kwargs):
            raise git_ops.GitError("failed")
        monkeypatch.setattr(git_ops, "prepare", fail)
    elif reason == "unsafe":
        git(repo, "config", "filter.local.smudge", "false")
    folder = str(repo)
    assert await guard.reserve("one", folder, "Fix APP.py", "first") is None
    assert await guard.reserve("two", folder, "Fix app.py", "second") is None
    later = await guard.activate("two", "s2", folder, "")
    assert guard.blocked(later) and "Wait" in later.warning
    first = await guard.activate("one", "s1", folder, "")
    assert not guard.blocked(first)
    assert guard.boundaries("edit", first) == "edit"


@pytest.mark.parametrize("other", ["change src/api", "change src/api/", "no path"])
async def test_plain_folder_ancestor_or_unknown_waits_and_release_allows_retry(tmp_path, other):
    folder = str(tmp_path)
    assert await guard.reserve("one", folder, r"Fix .\src\lib\..\api\v1.py", "first") is None
    current = await guard.activate("one", "s1", folder, "")
    assert current.claim.paths == ("src/api/v1.py",)
    guard.cancel("one")  # batch cleanup cannot release a submitted order
    assert await guard.reserve("two", folder, other, "second") is None
    later = await guard.activate("two", "s2", folder, other)
    assert guard.blocked(later)
    guard.release("two")
    guard.release("one")
    assert not guard.blocked(await guard.activate("retry", "s2", folder, other))


async def test_project_subfolders_and_explicit_scope(repo):
    (repo / "lib").mkdir()
    first = await guard.activate("one", "s1", str(repo / "lib"), "Fix lib.py")
    assert first.claim.paths == ("lib/lib.py",)
    prompt = "Check app.py for context.\nOwned paths: lib/"
    result = await guard.activate("two", "s2", str(repo), prompt)
    assert result.claim.paths == ("lib",) and guard.blocked(result)


async def test_failure_and_cancellation_drop_only_pending_reservation(tmp_path, monkeypatch):
    folder = str(tmp_path)
    await guard.reserve("failed", folder, "fix app.py", "task")
    guard.cancel("failed")
    entered, finish = threading.Event(), threading.Event()

    def delayed(*args, **kwargs):
        entered.set()
        assert finish.wait(10)

    monkeypatch.setattr(workdir, "for_new_thread", delayed)
    task = asyncio.create_task(guard.reserve("pending", folder, "fix app.py", "task"))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        finish.set()
    assert not guard.blocked(await guard.activate("next", "s", folder, "fix app.py"))


def test_path_boundaries():
    assert guard.normalize_path(r"C:\project\src\app.py", "c:/Project") == "src/app.py"
    assert guard.normalize_path("/project/pkg/../app.py", "/project") == "app.py"
    for path in ("../outside.py", ".git/config", "/project-old/app.py", ".worktrees/x/app.py"):
        assert not guard.normalize_path(path, "/project")


async def test_simultaneous_existing_threads_only_one_wins_and_others_can_retry(tmp_path):
    folder = str(tmp_path)
    results = await asyncio.gather(*(
        guard.activate(str(index), f"s{index}", folder, "Fix ./app.py")
        for index in range(4)
    ))
    [winner] = [result for result in results if not guard.blocked(result)]
    guard.release(winner.claim.run_id)
    assert not guard.blocked(await guard.activate("retry", "s", folder, "Fix app.py"))


async def test_different_projects_and_unknown_scope(tmp_path):
    folder = str(tmp_path)
    first = await guard.activate("one", "s1", folder, "See https://example.com/a.py then fix it")
    assert not first.claim.paths
    assert guard.blocked(await guard.activate("two", "s2", folder, "Fix src/app.py"))
    other = tmp_path / "other"
    other.mkdir()
    assert not guard.blocked(await guard.activate("three", "s3", str(other), "Fix src/app.py"))


async def test_literal_scope_overrides_context_and_accepts_spaces(tmp_path):
    project = tmp_path / "folder with spaces"
    project.mkdir()
    folder = str(project)
    first = await guard.activate("one", "s1", folder, f"Change {project / 'app.py'}:33")
    assert first.claim.paths == ("app.py",)
    prompt = "Inspect app.py.\nOwned paths: src/ `a folder/file.txt`, README.rst"
    second = await guard.activate("two", "s2", folder, prompt)
    assert not guard.blocked(second)
    assert second.claim.paths == ("src", "a folder/file.txt", "README.rst")


async def test_excluded_files_are_not_claimed_and_survive_shared_boundaries(tmp_path):
    folder = str(tmp_path)
    first = await guard.activate(
        "one", "s1", folder, "Fix src/logic.py.\nDo not modify: auth/keys.py, config.toml"
    )
    assert first.claim.paths == ("src/logic.py",)
    assert first.excluded == ("auth/keys.py", "config.toml")
    other = await guard.activate(
        "two", "s2", folder, "Owned paths: auth/\nDo not modify: `auth/read only.py`"
    )
    assert not guard.blocked(other)
    assert other.claim.paths == ("auth",)
    assert set(other.excluded) == {"src/logic.py", "auth/read only.py"}
    assert "auth/read only.py" in guard.boundaries("edit", other)
