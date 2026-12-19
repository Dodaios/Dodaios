"""Unit tests for dodaios.agentic_ide.git_ai_copy (F3 AI commit & PR copy)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from dodaios.agentic_ide.git_ai_copy import (
    filter_and_truncate_patch,
    generate_commit_message,
    generate_pr_copy,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


def _init_repo(tmp_path: Path) -> Path:
    _git(["init", "-b", "main"], tmp_path)
    _git(["config", "user.email", "dev@example.com"], tmp_path)
    _git(["config", "user.name", "Dev"], tmp_path)
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(["add", "app.py"], tmp_path)
    _git(["commit", "-m", "init"], tmp_path)
    return tmp_path


def test_filter_and_truncate_patch_omits_lockfiles_and_caps_length() -> None:
    patch = (
        "diff --git a/package-lock.json b/package-lock.json\n"
        "+lots of noise\n"
        "diff --git a/src/main.py b/src/main.py\n"
        "+print('hello')\n"
    )
    out = filter_and_truncate_patch(patch, max_chars=2000)
    assert "omitted noisy diff for package-lock.json" in out
    assert "print('hello')" in out

    capped = filter_and_truncate_patch("diff --git a/a.py b/a.py\n+" + ("x" * 500), max_chars=80)
    assert "truncated" in capped
    assert len(capped) < 120


@pytest.mark.asyncio
async def test_generate_commit_message_uses_llm_and_strips_fences(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    _git(["add", "app.py"], repo)

    async def _fake_llm(system_prompt: str, user_prompt: str) -> str:
        assert "app.py" in user_prompt
        return "```\nfeat(app): bump x to 2\n```"

    res = await generate_commit_message(repo, llm_complete=_fake_llm)
    assert res.used_ai is True
    assert res.message == "feat(app): bump x to 2"
    assert res.files_considered == 1


@pytest.mark.asyncio
async def test_generate_commit_message_falls_back_without_llm(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "app.py").write_text("x = 3\n", encoding="utf-8")

    res = await generate_commit_message(repo, llm_complete=None)
    assert res.used_ai is False
    assert "app.py" in res.message


@pytest.mark.asyncio
async def test_generate_pr_copy_parses_title_and_body(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _git(["checkout", "-b", "feat/demo"], repo)
    (repo / "app.py").write_text("x = 4\n", encoding="utf-8")
    _git(["add", "app.py"], repo)
    _git(["commit", "-m", "feat: update x"], repo)

    async def _fake_llm(system_prompt: str, user_prompt: str) -> str:
        return "TITLE: Update x value\nBODY:\n## Summary\n- Set x to 4\n"

    pr = await generate_pr_copy(repo, base="main", branch="feat/demo", llm_complete=_fake_llm)
    assert pr.used_ai is True
    assert pr.title == "Update x value"
    assert "Set x to 4" in pr.body


def test_pull_request_routes_forward_body(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from dodaios.agentic_ide import git_ops, github_pulls
    from dodaios.ui.web import agentic_ide_git_routes as routes

    monkeypatch.setattr("dodaios.agentic_ide.thread_folders._known_roots", lambda: [tmp_path])
    captured_ops: dict[str, object] = {}

    def _fake_create_pr(folder, *, title="", body="", draft=False):
        captured_ops.update(folder=folder, title=title, body=body, draft=draft)
        return "https://example.invalid/pr/10"

    monkeypatch.setattr(git_ops, "create_pull_request", _fake_create_pr)
    res = routes.open_pull_request(
        routes.PullRequestRequest(
            folder=str(tmp_path),
            title="feat: ai pr",
            body="## Summary\n- Generated",
            draft=True,
        )
    )
    assert res == {"ok": True, "url": "https://example.invalid/pr/10"}
    assert captured_ops["title"] == "feat: ai pr"
    assert captured_ops["body"] == "## Summary\n- Generated"
    assert captured_ops["draft"] is True

    captured_branch: dict[str, object] = {}

    def _fake_open_for_branch(folder, *, branch="", title="", body="", draft=False):
        captured_branch.update(
            folder=folder, branch=branch, title=title, body=body, draft=draft
        )
        return "https://example.invalid/pr/11"

    monkeypatch.setattr(routes, "_workspace_folder", lambda _ws: tmp_path)
    monkeypatch.setattr(github_pulls, "open_for_branch", _fake_open_for_branch)
    monkeypatch.setattr(routes.git_overview, "clear_github", lambda _folder: None)
    branch_res = routes.open_branch_pull_request(
        routes.BranchPullRequestRequest(
            workspace_id="ws-1",
            branch="feat/demo",
            title="feat: branch pr",
            body="## Summary\n- Branch body",
            draft=False,
        )
    )
    assert branch_res == {"ok": True, "url": "https://example.invalid/pr/11"}
    assert captured_branch["branch"] == "feat/demo"
    assert captured_branch["title"] == "feat: branch pr"
    assert captured_branch["body"] == "## Summary\n- Branch body"


def test_create_pull_request_passes_body_to_gh_and_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from dodaios.agentic_ide import git_ops, github_link, github_pulls

    repo = _init_repo(tmp_path)
    _git(["checkout", "-b", "feat/body"], repo)

    recorded_args: list[list[str]] = []
    real_run = git_ops._run

    def _fake_run(args, cwd, *, timeout=60, program="git", extra_env=None):
        if program == "gh":
            recorded_args.append(list(args))
            return subprocess.CompletedProcess(
                args=["gh", *args],
                returncode=0,
                stdout="https://example.invalid/pr/42\n",
                stderr="",
            )
        return real_run(args, cwd, timeout=timeout, program=program, extra_env=extra_env)

    monkeypatch.setattr(git_ops, "gh_available", lambda: True)
    monkeypatch.setattr(git_ops, "push", lambda _path: "origin/feat/body")
    monkeypatch.setattr(git_ops, "_run", _fake_run)

    url = git_ops.create_pull_request(
        repo, title="feat: add body", body="## Summary\n- Works", draft=False
    )
    assert url == "https://example.invalid/pr/42"
    assert recorded_args[-1] == [
        "pr",
        "create",
        "--base",
        "main",
        "--head",
        "feat/body",
        "--title",
        "feat: add body",
        "--body",
        "## Summary\n- Works",
    ]

    # Body-only without title uses --fill + --body
    git_ops.create_pull_request(repo, body="Only body")
    assert recorded_args[-1] == [
        "pr",
        "create",
        "--base",
        "main",
        "--head",
        "feat/body",
        "--fill",
        "--body",
        "Only body",
    ]

    # github_pulls.open_for_branch forwards body when falling back to gh CLI
    monkeypatch.setattr(github_link, "credential", lambda: None)
    monkeypatch.setattr(github_link, "bound_repository", lambda _path: "")
    github_pulls.open_for_branch(repo, title="Fallback", body="Fallback body")
    assert "--body" in recorded_args[-1]
    assert "Fallback body" in recorded_args[-1]
