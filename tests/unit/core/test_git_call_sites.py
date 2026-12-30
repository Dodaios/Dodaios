"""Product code that asks git about a folder must not start what that folder names."""

from __future__ import annotations

import asyncio
import os
import subprocess
import time
from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.fakes.canary_repository import (  # noqa: F401 - fixtures
    CanaryRepository,
    canary_repository,
    filtered,
    git,
    git_version,
    person_home,
)


def _capture_mission_diff(root: Path) -> Any:
    module = import_module("dodaios.missions.controller.orchestrator_parts.diff_capture")
    return module._DiffCaptureMixin._capture_diff(object(), root)


def _archive_mission(root: Path) -> Any:
    module = import_module("dodaios.missions.controller.orchestrator_parts.archive")
    (root / "new.txt").write_text("fresh\n")
    out = root.parent / "mission"
    done = module._ArchiveMixin._archive_task_artifacts(
        object(), worktree=root, mission_dir=out, task_id="t"
    )
    assert "+fresh" in (done / "diff.patch").read_text()


def _worktrees(root: Path) -> Any:
    module = import_module("dodaios.missions.isolation.worktree")
    return module.WorktreeManager(repo_root=root, outputs_root=root.parent / "out")


def _remove_edited_worktree(root: Path) -> None:
    linked = root.parent / "linked"
    _worktrees(root).remove(linked, force=True)
    assert not linked.exists()


def _sweep_worktrees(root: Path) -> None:
    _worktrees(root)._require_source_checkout()
    assert not _worktrees(root).prune_and_sweep_leaked()["errors"]
    linked = root.parent / "linked"
    import_module("dodaios.missions.cleanup")._try_git_worktree_remove(linked, root)
    assert not linked.exists()


def _plan_result(root: Path) -> None:
    plans = import_module("dodaios.agentic_ide.plan_checkouts")
    made = plans.WorkDir(str(root), "main", "HEAD~2", "", str(root))
    with pytest.raises(ValueError, match="Uncommitted files"):
        plans._head(made)
    if git_version() >= (2, 38):  # an older git knows another merge-tree
        plans._combine(root, "HEAD~2", ["HEAD~1^1", "HEAD~1^2"])


def _pane_review(root: Path) -> None:
    changes = import_module("dodaios.agentic_ide.pane_changes")
    base = git(root, "rev-parse", "HEAD~1").strip()
    assert changes.pane_changes(root, {"edited.canary"}, base).files
    assert changes.pane_file_diff(root, "edited.canary", base).status == "unchecked"
    changes.commit_files(root, {base: 0})


def _team_change(root: Path) -> Any:
    workspace = import_module("dodaios.agent_chat.team.workspace").GitWorkspace()
    tree = workspace.snapshot(str(root))
    return workspace.change(str(root), git(root, "rev-parse", "HEAD~2").strip(), tree)


def _verification_diff(root: Path) -> Any:
    commits = [git(root, "rev-parse", name).strip() for name in ("HEAD~2", "HEAD")]
    detail = {"folder": str(root), "base": commits[0], "tree_id": commits[1]}
    return import_module("dodaios.orchestrator.verification.gates").diff_of(detail)


def _handoff(root: Path) -> None:
    handoff = import_module("dodaios.agent_chat.handoff_workspace")
    git(root, "remote", "set-url", "origin", "https://github.com/example/project.git")
    published = root / ".git" / "refs" / "remotes" / "origin" / "main"
    published.parent.mkdir(parents=True)
    published.write_text(git(root, "rev-parse", "HEAD"))
    (root / "sub" / "edited.canary").write_bytes(b"one\ntwo\nthree\n")
    assert handoff.collect(str(root), delta=True).omitted == ["edited.canary"]
    assert handoff.collect(str(root), delta=False).files


def _source_control(root: Path) -> None:
    scm = import_module("dodaios.agentic_ide.scm")
    assert scm.read_status(root).available
    head = scm.graph(root, scope="all")["commits"][0]["id"]
    assert scm.thread_commits(root, {head[:12]})
    details = scm.commit_details(root, "HEAD~1")
    assert details["files"]
    assert scm.commit_file_diff(root, details["id"], details["files"][0]["path"])["after"]
    assert scm.list_refs(root)["refs"]
    scm.list_stashes(root)


def _date_tomorrow(path: Path) -> None:
    """Git reads such a file again in every call, also in ``write-tree``."""
    tomorrow = time.time() + 86_400
    os.utime(path, (tomorrow, tomorrow))


def _turn(root: Path) -> None:
    _date_tomorrow(root / "edited.canary")
    turns = import_module("dodaios.agentic_ide.turn_checkpoints")
    start = turns.TurnStart()
    start.capture(str(root))
    (root / "plain.txt").write_text("edit\n")
    made = turns.capture_turn_checkpoint(root, "session", "turn", start)
    start.close()
    assert "+edit" in turns.get_turn_checkpoint_diff(root, "session", "turn").patch
    assert turns.diff_checkpoint_to_head(root, made.ref) == []


def _tree_of_a_turn(root: Path) -> None:
    _date_tomorrow(root / "edited.canary")
    read = import_module("dodaios.agentic_ide.turn_files")._tree_with
    tree = read(root, {"plain.txt", "edited.canary"})
    assert "edited" in git(root, "show", f"{tree}:edited.canary")


def _build_result(root: Path) -> None:
    builder = import_module("dodaios.self_build.code.builder")
    with pytest.raises(builder.BuildError, match="content filter"):
        builder.collect(str(root), "main", "HEAD~2", "message")


def _put_build_away(root: Path) -> None:
    builder = import_module("dodaios.self_build.code.builder")
    linked, branch = root.parent / "linked", builder.BRANCH_PREFIX + "x"
    assert not builder.remove_local(str(root), str(linked), branch)
    assert linked.is_dir()
    assert builder.remove_local(str(root), str(linked), branch, force=True)
    assert not linked.exists()


def _remove_worktree(root: Path) -> None:
    ops = import_module("dodaios.agentic_ide.git_ops")
    linked = root.parent / "linked"
    with pytest.raises(ops.GitError, match="1 uncommitted change"):
        ops.remove_worktree(root, linked)
    ops.remove_worktree(root, linked, force=True)
    assert not linked.exists()


def _sibling_thread(root: Path) -> None:
    """One message for several models: the check for attached files, and a worktree taken back."""
    ops = import_module("dodaios.agentic_ide.git_ops")
    linked = root.parent / "linked"
    (root / ".git" / "worktrees" / "linked" / "HEAD").write_text("ref: refs/heads/side\n")
    handoff = import_module("dodaios.agent_chat.handoff_workspace")
    assert handoff.same_repository(str(root), str(linked))
    assert ops.worktree_of(root, "side") == linked
    ops.setup_worktree(root, "side")
    ops.remove_worktree(root, linked, force=True, delete_branch=True)
    assert not linked.exists() and "side" not in git(root, "branch")


def _project_brief(root: Path) -> None:
    brief = import_module("dodaios.self_build.code.brief")
    assert all(brief.part_keys(root).values())
    assert brief._git_part(root, "")["default_branch"] == "main"
    assert brief._activity_part(root)["recent"]


def _created_by_a_call(root: Path) -> None:
    branches = import_module("dodaios.agentic_ide.session_branches")
    branches._recorded_creation(str(root), "main", 1.0, 2.0)


def _agent_review(root: Path) -> None:
    quiet = ("-c", f"core.hooksPath={os.devnull}", "branch")
    git(root, *quiet, "made", "HEAD~1")
    git(root, *quiet, "-f", "made", "HEAD")
    review = import_module("dodaios.agentic_ide.review_work")
    commits, base, _limited = review._history(root, "refs/heads/made", 0)
    assert len(commits) == 1
    assert review._patch(root, base, "refs/heads/made", ".gitmodules")["hunks"]


def _put_away(root: Path) -> None:
    linked = root.parent / "linked"
    module = import_module("dodaios.orchestrator.verification.workdir")
    store = import_module("dodaios.orchestrator.verification.store").VerificationStore(
        root.parent / "runs.db"
    )
    store.add_workdir(str(linked), repo_id="r", root=str(root), branch="", base_sha="",
                      created_ms=0)  # fmt: skip
    assert module.WorkDirs(store).sweep("r", str(root)) == []
    store.close()
    assert linked.is_dir()


def _run_shell(root: Path, command: str) -> Any:
    tool = import_module("dodaios.plugins.tool.run_shell").RunShellTool()
    done = asyncio.run(tool.execute({"command": command, "cwd": str(root)}, None))
    assert done.success, done.error
    return done.output


def _seed_workflows(root: Path) -> None:
    runner = import_module("dodaios.workflows.runner").WorkflowRunner
    seeds = import_module("dodaios.workflows.seed").SEED_WORKFLOWS
    steps = [
        step.model_copy(update={"cwd": str(root)})
        for seed in seeds
        for step in seed.steps
        if getattr(step, "command", "").startswith("git ")
    ]
    assert len(steps) == 2
    for step in steps:
        asyncio.run(runner._run_shell_cmd(object(), step, {}, {}))


def _is_tracked(root: Path) -> None:
    relauncher = import_module("dodaios.desktop_shell.relauncher")
    relauncher._run_rollback_hook(root, "missing.py", previous="", target="")


def _skill_commit(root: Path) -> None:
    pytest.importorskip("git")
    manager = import_module("dodaios.skills.lifecycle").LifecycleManager(root)
    assert manager.commit_change(SimpleNamespace(path=root / "edited.canary"), "edit")


def _call(module: str, name: str, *args: Any) -> Callable[[Path], Any]:
    return lambda root: getattr(import_module(f"dodaios.{module}"), name)(root, *args)


SITES: dict[str, Callable[[Path], Any]] = {
    "missions diff": _capture_mission_diff,
    "ide changes": _call("agentic_ide.git_changes", "workspace_changes"),
    "ide file diff": _call("agentic_ide.git_changes", "file_diff", "edited.canary"),
    "source control status": _call("agentic_ide.scm", "read_status"),
    "git panel": _call("agentic_ide.git_ops", "inspect"),
    "files of a turn": _call("agentic_ide.turn_files", "_dirty", None),
    "commit message context": _call("agentic_ide.git_ai_copy", "collect_commit_context"),
    "team change": _team_change,
    "provider switch checkpoint": _call(
        "agent_chat.provider_failover", "capture_git_checkpoint", "session"
    ),
    "/diff": _call("agent_chat.thread_commands", "_git_diff_summary"),
    "verification diff": _verification_diff,
    "folio fingerprint": _call("folio.builder", "fingerprint"),
    "folio review diff": _call("folio.critic", "diff_of", "HEAD~2"),
    "project activity": _call("folio.scouts", "_touched"),
    "handoff": _call("agent_chat.handoff_workspace", "git", "status", "--porcelain"),
    "handoff export": _handoff,
    "missions archive": _archive_mission,
    "missions worktree removal": _remove_edited_worktree,
    "missions worktree sweep": _sweep_worktrees,
    "missions contract": _call(
        "missions.worker_runtime.workspace", "materialize_worker_contract", "mission"
    ),
    "git tab": _call("agentic_ide.git_local", "read"),
    "pane review": _pane_review,
    "coding plan": _plan_result,
    "pull request text": lambda root: import_module(
        "dodaios.agentic_ide.git_ai_copy"
    ).collect_branch_context(root, base="HEAD~2"),
    "source control": _source_control,
    "status board": _call("agentic_ide.git_ops", "brief"),
    "pull request title": _call("agentic_ide.git_ops", "first_subject", "main", "HEAD~1"),
    "worktree removal": _remove_worktree,
    "sibling thread": _sibling_thread,
    "turn checkpoint": _turn,
    "tree of a turn": _tree_of_a_turn,
    "build result": _build_result,
    "build put away": _put_build_away,
    "project brief": _project_brief,
    "measured scenario": _call("folio.impact", "sample", "HEAD~2", "test_x.py::test_x", "x"),
    "quick open": _call("agentic_ide.file_editing", "list_files"),
    "@ in the composer": _call("agent_chat.typeahead", "_git_entries"),
    "branch of a call": _created_by_a_call,
    "branch contents": _call("agentic_ide.branch_contents", "branch_contents", "main", "side"),
    "branch file diff": _call(
        "agentic_ide.branch_contents", "branch_file_diff", "main", "side", "merged.canary"
    ),
    "agent review": _agent_review,
    "archived worktrees": _call("agentic_ide.worktree_archive", "archived"),
    "worktree of a thread": _put_away,
    "copy for a server": _call("agentic_ide.remote", "snapshot_commit", "message"),
    "run_shell status": lambda root: _run_shell(root, "git status"),
    "run_shell diff": lambda root: _run_shell(root, "git diff HEAD~1"),
    "run_shell log": lambda root: _run_shell(root, "git log -3"),
    "workflow seeds": _seed_workflows,
    "update rollback": _is_tracked,
    "skill version": _skill_commit,
}


@pytest.mark.parametrize("site", SITES)
def test_a_look_at_a_folder_starts_nothing_it_names(
    canary_repository: CanaryRepository, site: str  # noqa: F811
) -> None:
    canary_repository.arm(
        "core.fsmonitor", "core.hooksPath", "filter.clean", "filter.smudge", "diff.command",
        "diff.textconv", "gpg.showSignature",
    )  # fmt: skip
    canary_repository.reset()
    SITES[site](canary_repository.root)
    assert canary_repository.fired == set()


def _update_check(root: Path, spec: str) -> Any:
    ask = import_module("dodaios.ui.web.update_routes")._git_output
    return asyncio.run(ask(["show", spec], cwd=root))


def _rollback_check(root: Path, spec: str) -> Any:
    return import_module("dodaios.setup.update_rollback")._git_show(root, spec)


@pytest.mark.parametrize("read", [_update_check, _rollback_check])
def test_a_read_of_the_own_checkout_fetches_nothing(
    canary_repository: CanaryRepository, read: Callable[[Path, str], Any]  # noqa: F811
) -> None:
    canary_repository.arm("core.sshCommand")
    assert read(canary_repository.root, "side:plain.txt")
    assert read(canary_repository.root, "side:merged.canary") is None
    assert canary_repository.fired == set()


def test_following_main_runs_the_filters_of_the_checkout_and_nothing_else(
    canary_repository: CanaryRepository, tmp_path: Path  # noqa: F811
) -> None:
    follow = import_module("dodaios.core.main_follow")
    root, ahead = canary_repository.root, tmp_path / "ahead"
    frontend = root / follow.FRONTEND
    frontend.mkdir(parents=True)
    (frontend / "package.json").write_text('{"scripts": {"bundle": "x"}}')
    git(root, "add", follow.FRONTEND)
    git(root, "commit", "-qm", "frontend")
    git(tmp_path, "clone", "-q", str(root), str(ahead))
    (ahead / "same.canary").write_text("one\ntwo\nnew\n")
    git(ahead, "commit", "-qam", "newer")
    git(root, "remote", "set-url", "origin", str(ahead))
    canary_repository.arm(
        "core.fsmonitor", "core.hooksPath", "filter.clean", "filter.smudge", "diff.command",
        "gpg.showSignature",
    )  # fmt: skip
    canary_repository.reset()
    follower = follow.MainFollower(
        root, enabled=lambda: True, idle=lambda: False, restart=lambda: False
    )
    status = follower.tick()
    assert status.reason == "" and status.last_subject == "newer"
    assert follower._source_is_checked(frontend)
    assert follower._all_at_remote(["same.canary"])
    assert not follower._all_at_remote(["edited.canary"])
    assert canary_repository.fired == {"filter.clean", "filter.smudge"}



def test_a_submodule_keeps_its_worktree(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    """It can hold commits that are nowhere else, also when nothing in it is edited."""
    ops = import_module("dodaios.agentic_ide.git_ops")
    root, linked = canary_repository.root, canary_repository.linked
    git(linked, "checkout", "-q", "--", ".")
    git(linked, "-c", "protocol.file.allow=always", "submodule", "--quiet", "update", "--init")
    with pytest.raises(ops.GitError, match="has a submodule") as refused:
        ops.remove_worktree(root, linked)
    assert refused.value.code == "dirty"
    assert (linked / "sub" / "plain.txt").is_file()
    ops.remove_worktree(root, linked, force=True)
    assert not linked.exists()


def test_a_version_a_partial_clone_lacks_is_no_new_file(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    ops = import_module("dodaios.agentic_ide.git_ops")
    scm = import_module("dodaios.agentic_ide.scm")
    root = canary_repository.root
    lacking = git(root, "rev-parse", "side").strip()
    # A commit whose parent has the lost version.
    tree = git(root, "rev-parse", "HEAD^{tree}").strip()
    commit = git(root, "commit-tree", tree, "-p", lacking, "-m", "after").strip()
    canary_repository.arm("core.sshCommand")
    canary_repository.reset()
    for read in (
        lambda: scm.commit_file_diff(root, commit, "merged.canary"),
        lambda: scm.session_file_diff(root, "merged.canary", lacking),
    ):
        with pytest.raises(ops.GitError, match="partial clone does not hold every version"):
            read()
    assert scm.session_file_diff(root, "unknown.txt", lacking)["before"] is None
    assert scm.commit_file_diff(root, commit, "sub")["before"] is None
    assert canary_repository.fired == set()


def test_a_git_that_is_too_old_is_told_apart_from_a_partial_clone(
    canary_repository: CanaryRepository, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    safe = import_module("dodaios.core.git_safe")
    ask = safe._ask

    def old_git(folder: str, env: Any, *args: str, stdin: str = "") -> list[str]:
        if "--show-scope" in args:
            raise subprocess.CalledProcessError(129, "git")
        return ask(folder, env, *args, stdin=stdin)

    monkeypatch.setattr(safe, "_ask", old_git)
    canary_repository.arm("filter.clean")
    diff = import_module("dodaios.agentic_ide.branch_contents").branch_file_diff
    # Without the settings a diff asks for, git names what it cannot read itself.
    with pytest.raises(ValueError, match="Update Git"):
        diff(canary_repository.root, "side", "main", "merged.canary")


def test_a_git_before_2_31_gets_no_folder_named_after_an_option(
    filtered: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """It repeats an option it does not know as if that were a part of the path."""
    ops = import_module("dodaios.agentic_ide.git_ops")
    real = ops._run

    def old_git(args: list[str], cwd: Path, **options: Any) -> Any:
        unknown = [arg for arg in args if arg.startswith("--path-format")]
        done = real([arg for arg in args if arg not in unknown], cwd, **options)
        done.stdout = "".join(f"{arg}\n" for arg in unknown) + done.stdout
        return done

    monkeypatch.setattr(ops, "_run", old_git)
    monkeypatch.chdir(tmp_path)
    before = sorted(tmp_path.iterdir())
    ops._exclude_worktree_dir(filtered)
    assert sorted(tmp_path.iterdir()) == before
    assert "/.worktrees/" in (filtered / ".git" / "info" / "exclude").read_text()


_MISSING = "1234567890" * 4


def _undo(root: Path) -> None:
    changes = import_module("dodaios.agentic_ide.turn_changes")
    history = import_module("dodaios.agentic_ide.change_history")
    with pytest.raises(changes.ChangeError):
        history._read_turn(root, root, _MISSING, _MISSING)


def _replay(root: Path) -> None:
    files = import_module("dodaios.rsi.bench.at_commit").CommitFiles(root, _MISSING)
    assert not files.exists()
    files.commit = "side"
    if git_version() >= (2, 29):  # an older git lists nothing when one file is missing
        assert files.read("plain.txt")
    files.read("merged.canary")
    files.could_match("side", "")
    files.close()


def _fork(root: Path) -> None:
    fork = import_module("dodaios.agentic_ide.fork")
    assert fork.suggest_name(root, "missing", "")
    with pytest.raises(fork.ForkError):
        fork._resolve_worktree_base(root, "", "refs/heads/missing")


def _brief(root: Path) -> None:
    git(root, "symbolic-ref", "HEAD", "refs/heads/missing")
    assert import_module("dodaios.briefs.repo_reader").git_context(root)


#: Call sites that read objects, each for a commit or a file that is not there.
INCOMPLETE: dict[str, Callable[[Path], Any]] = {
    "undo of a turn": _undo,
    "replay at a commit": _replay,
    "fork": _fork,
    "cloud task": _call("agent_chat.runner_cli.cloud_runner", "_remote_cloud_branch"),
    "brief": _brief,
    "archived worktrees": _call("agentic_ide.worktree_archive", "archived"),
}


@pytest.mark.parametrize("site", INCOMPLETE)
@pytest.mark.parametrize("canary", ["core.sshCommand", "remote.uploadpack", "alias.remote-helper"])
def test_a_look_at_a_partial_clone_fetches_nothing(
    canary_repository: CanaryRepository, site: str, canary: str  # noqa: F811
) -> None:
    root = canary_repository.root
    archived = import_module("dodaios.agentic_ide.worktree_archive").ARCHIVE_REF_PREFIX
    for ref in ("refs/heads/missing", "refs/remotes/origin/main", f"{archived}missing"):
        path = root / ".git" / ref
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_MISSING + "\n")
    canary_repository.arm(canary)
    canary_repository.reset()
    INCOMPLETE[site](root)
    assert canary_repository.fired == set()
