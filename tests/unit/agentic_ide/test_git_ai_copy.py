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
