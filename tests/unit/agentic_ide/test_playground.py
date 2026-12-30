"""Unit tests for the offline Dodaios Playground repo and its REST route."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide import library, playground
from dodaios.agentic_ide.git_ops import GitError
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.ui.web import agentic_ide_git_routes as routes


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(  # noqa: S603
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return proc.stdout.strip()


def _run_unittest(cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [sys.executable, "-B", "-m", "unittest", "-v"],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


@pytest.fixture
def isolated_playground(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "user-data"
    monkeypatch.setattr(playground, "user_data_dir", lambda: data_dir)
    monkeypatch.setattr("dodaios.core.paths.user_data_dir", lambda: data_dir)
    return data_dir


def test_creates_playground_without_global_git_config(
    isolated_playground: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_home = tmp_path / "empty-home"
    empty_home.mkdir()
    for var in (
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(empty_home))
    monkeypatch.setenv("USERPROFILE", str(empty_home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    repo = playground.ensure_playground()

    assert repo == isolated_playground / "playground"
    assert (repo / ".git").exists()
    assert (repo / "README.md").is_file()
    assert (repo / "pricing.py").is_file()
    assert (repo / "test_pricing.py").is_file()
    assert _git(repo, "branch", "--show-current") == "main"
    assert _git(repo, "log", "-1", "--format=%an <%ae>") == "Dodaios <playground@local>"
    assert _git(repo, "status", "--porcelain") == ""


def test_initial_unittest_fails_reproducibly_and_fix_passes(isolated_playground: Path) -> None:
    repo = playground.ensure_playground()

    before = _run_unittest(repo)
    assert before.returncode != 0
    combined = before.stdout + before.stderr
    assert "test_capped_discount_never_exceeds_maximum" in combined
    assert "Ran 4 tests" in combined
    assert "FAILED (failures=1)" in combined

    pricing = repo / "pricing.py"
    pricing.write_text(
        pricing.read_text(encoding="utf-8").replace(
            "discount = max(discount, max_discount_cents)",
            "discount = min(discount, max_discount_cents)",
        ),
        encoding="utf-8",
    )

    after = _run_unittest(repo)
    assert after.returncode == 0
    assert "OK" in (after.stdout + after.stderr)


def test_ensure_playground_is_idempotent_and_reset_restores_initial_commit(
    isolated_playground: Path,
) -> None:
    repo = playground.ensure_playground()
    initial_sha = _git(repo, "rev-parse", "HEAD")

    pricing = repo / "pricing.py"
    original_pricing = pricing.read_text(encoding="utf-8")
    pricing.write_text(original_pricing + "\n# local edit\n", encoding="utf-8")
    scratch = repo / "scratch.txt"
    scratch.write_text("keep me until reset\n", encoding="utf-8")

    # Idempotent call preserves user edits and untracked files.
    assert playground.ensure_playground() == repo
    assert "# local edit" in pricing.read_text(encoding="utf-8")
    assert scratch.exists()

    # Commit the edit on a separate branch to test full history reset too.
    _git(repo, "checkout", "-b", "experiment")
    _git(repo, "add", "pricing.py")
    _git(
        repo,
        "-c", "user.name=Dodaios",
        "-c", "user.email=playground@local",
        "-c", "commit.gpgsign=false",
        "commit", "-m", "test: edit pricing",
    )
    assert _git(repo, "rev-parse", "HEAD") != initial_sha

    assert playground.ensure_playground(reset=True) == repo
    assert _git(repo, "branch", "--show-current") == "main"
    assert _git(repo, "rev-parse", "HEAD") == initial_sha
    assert pricing.read_text(encoding="utf-8") == original_pricing
    assert not scratch.exists()
    assert _git(repo, "status", "--porcelain") == ""


def test_open_and_reset_start_no_program_the_folder_names(isolated_playground: Path) -> None:
    """A coding agent works in the folder and can write its hooks and its config."""
    repo = playground.ensure_playground()
    canary = isolated_playground / "canary"
    program = isolated_playground / "program.sh"
    program.write_text(f'#!/bin/sh\necho ran > "{canary.as_posix()}"\n', encoding="utf-8")
    program.chmod(0o755)
    shutil.copy(program, repo / ".git" / "hooks" / "post-checkout")
    _git(repo, "config", "core.fsmonitor", program.as_posix())
    (repo / "pricing.py").write_text("# edited\n", encoding="utf-8")

    playground.ensure_playground()
    playground.ensure_playground(reset=True)

    assert not canary.exists()
    assert "def apply_discount" in (repo / "pricing.py").read_text(encoding="utf-8")


def _rmtree_writable(path: Path) -> None:
    def _on_error(func: object, target: str, _exc: object) -> None:
        os.chmod(target, stat.S_IWRITE)
        if callable(func):
            func(target)

    shutil.rmtree(path, onerror=_on_error)


def test_reset_recovers_when_git_directory_is_missing(isolated_playground: Path) -> None:
    repo = playground.ensure_playground()
    _rmtree_writable(repo / ".git")

    recovered = playground.ensure_playground(reset=True)
    assert recovered == repo
    assert (recovered / ".git").exists()
    assert _git(recovered, "status", "--porcelain") == ""


def test_playground_route_registers_project_pretrusts_and_supports_reset(
    isolated_playground: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trusted_calls: list[tuple[Path, list[str]]] = []

    def fake_trust(folder: Path, agents: list[str]) -> list[object]:
        trusted_calls.append((folder, list(agents)))
        return []

    monkeypatch.setattr(routes, "ensure_trusted", fake_trust)

    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)

    res = client.post("/api/agentic-ide/git/playground", json={})
    assert res.status_code == 200
    body = res.json()
    expected_folder = isolated_playground / "playground"
    assert Path(body["folder"]) == expected_folder
    assert body["name"] == playground.PLAYGROUND_NAME
    assert body["starter_prompt"] == playground.STARTER_PROMPT

    projects = library.list_projects()
    assert any(
        Path(p.path) == expected_folder and p.name == playground.PLAYGROUND_NAME
        for p in projects
    )
    assert len(trusted_calls) == 1
    assert trusted_calls[0][0] == expected_folder
    assert len(trusted_calls[0][1]) > 0

    # Mutate file, then call with reset=True via HTTP route.
    (expected_folder / "pricing.py").write_text("# corrupted\n", encoding="utf-8")
    assert client.post("/api/agentic-ide/git/playground", json={"reset": "yes"}).status_code == 422
    reset_res = client.post("/api/agentic-ide/git/playground", json={"reset": True})
    assert reset_res.status_code == 200
    assert "def apply_discount" in (expected_folder / "pricing.py").read_text(encoding="utf-8")


def test_playground_route_maps_git_error_to_422(
    isolated_playground: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*, reset: bool = False) -> Path:
        raise GitError("Git is not installed.", code="missing")

    monkeypatch.setattr(playground, "ensure_playground", boom)
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)

    res = client.post("/api/agentic-ide/git/playground", json={})
    assert res.status_code == 422
    assert res.json()["detail"] == {"message": "Git is not installed.", "code": "missing"}
