"""Local fallback runs only frozen checks, on a disposable checkout, with no services."""

from __future__ import annotations

import subprocess
import sys
import sysconfig
import time
from dataclasses import asdict
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import pytest

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.orchestrator.verification import (
    driver,
    evidence,
    local_checks,
    local_evidence,
    verdict,
)
from dodaios.orchestrator.verification.run_context import RunContext
from dodaios.orchestrator.verification.store import ENDED, VerificationStore
from tests.fakes.canary_repository import git


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path.resolve() / "project"
    folder.mkdir()
    git(folder, "init", "-q")
    (folder / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (folder / "test_app.py").write_text(
        "import os\ndef test_app():\n    assert 'PRIVATE_MARKER' not in os.environ\n",
        encoding="utf-8",
    )
    git(folder, "add", ".")
    git(folder, "-c", "user.name=Test", "-c", "user.email=t@example.com", "commit", "-qm", "base")
    return folder


def test_only_absent_checks_make_local_fallback_eligible():
    assert evidence.Evidence("none", "none").local_eligible
    assert evidence.Evidence("unknown", "unknown", transient=True).local_eligible
    for status in ("running", "passing", "failing"):
        assert not evidence.Evidence("pushed", status).local_eligible
    assert not evidence.Evidence("pr_closed", "none").local_eligible


@pytest.mark.parametrize(("paths", "checkout", "scanned", "expected"), [
    (PureWindowsPath, r"D:\Work\Cache", "D:/Work/Cache", True),
    (PureWindowsPath, r"\\server\share\Cache", "//server/share/Cache", True),
    (PureWindowsPath, r"D:\Work\Cache", "E:/Work/Cache", False),
    (PureWindowsPath, r"D:\Work\Cache", "D:/Work/Cache-2", False),
    (PurePosixPath, "/work/Cache", "/work/Cache", True),
    (PurePosixPath, "/work/Cache", "/work/cache", False),
    (PurePosixPath, "/work/Cache", r"/work\Cache", False),
    (PurePosixPath, "/work/Cache", None, False),
])
def test_git_must_have_scanned_the_same_checkout(monkeypatch, paths, checkout, scanned, expected):
    monkeypatch.setattr(local_evidence, "Path", paths)
    context = RunContext("lead", checkout, commands=("pytest",), trusted=True)
    scan = {"status": "clean", "tree_id": "tree", "files": 1, "folder": scanned}
    found = {"checks": "none", "landing": "none"}
    decision = driver.Decision(driver.CLOSE, verdict=driver.UNVERIFIED)
    assert local_evidence.eligible(context, scan, found, decision) is expected


def test_never_run_scripts_or_untrusted_tests(repo: Path):
    (repo / "AGENTS.md").write_text(
        "Test with `pytest -p rogue`, `python -c run`, `npm test`, `./test`, "
        "`ruff check --fix`, `pytest ; echo marker`, `make test`.\n",
        encoding="utf-8",
    )
    (repo / "package.json").write_text('{"scripts":{"test":"echo marker"}}', encoding="utf-8")
    assert local_checks.discover(repo) == ()
    commands = local_checks.discover(repo, trusted=True)
    assert commands == ("python -m pytest -q -x -p no:cacheprovider",)
    assert not local_checks.run(repo, commands)
    assert not local_checks.run(repo, ("pytest ; echo marker", "npm test"), trusted=True)
    (repo / "pytest.ini").unlink()
    (repo / "AGENTS.md").write_text("Test with `pytest -q`.\n", encoding="utf-8")
    [result] = local_checks.run(repo, commands, trusted=True)
    assert result.status == "error" and result.exit_code is None


def test_default_lint_ignores_fix_config_and_uses_only_host_tools(repo: Path, monkeypatch):
    (repo / "AGENTS.md").write_text("Lint with `ruff check .`.\n", encoding="utf-8")
    (repo / "ruff.toml").write_text("fix = true\n", encoding="utf-8")
    source = repo / "unused.py"
    source.write_text("import os\n", encoding="utf-8")
    commands = local_checks.discover(repo)
    assert commands == ("ruff check .",)
    [result] = local_checks.run(repo, commands)
    assert result.status == "failed" and "--isolated" in result.command
    assert source.read_text(encoding="utf-8") == "import os\n"
    assert not (repo / ".ruff_cache").exists()
    monkeypatch.setattr(sysconfig, "get_path", lambda name: str(repo))
    (repo / "ruff").write_text("do not run", encoding="utf-8")
    [result] = local_checks.run(repo, commands)
    assert result.status == "skipped" and result.exit_code is None


def test_timeout_is_bounded_and_inconclusive(repo: Path):
    commands = local_checks.discover(repo, trusted=True)
    (repo / "test_app.py").write_text(
        "import time\ndef test_slow():\n    time.sleep(60)\n", encoding="utf-8",
    )
    start = time.perf_counter()
    [result] = local_checks.run(repo, commands, trusted=True, timeout_s=0.1)
    assert time.perf_counter() - start < 10
    assert result.status == "timeout" and result.exit_code is None
    assert result.duration_ms > 0


def test_verified_against_local_tree_and_recorded_without_child_output(repo: Path, monkeypatch):
    monkeypatch.setenv("PRIVATE_MARKER", "sensitive")
    commands = local_checks.discover(repo, trusted=True)
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    popen = subprocess.Popen
    seen = []

    def observe(argv: list[str], **kwargs: Any):
        seen.append((argv, kwargs))
        return popen(argv, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observe)
    [result] = local_checks.run(repo, commands, trusted=True)
    [(argv, options)] = seen
    assert argv[:4] == [sys.executable, "-I", "-B", "-m"]
    assert options["creationflags"] == NO_WINDOW_CREATIONFLAGS
    assert options["encoding"] == "utf-8" and options["shell"] is False
    assert options["stdout"] == subprocess.DEVNULL and "PRIVATE_MARKER" not in options["env"]
    assert result.status == "passed" and result.exit_code == 0 and result.duration_ms > 0
    scan = {"status": "clean", "files": 1, "tree_id": "tree", "committed": False}
    store = VerificationStore(repo.parent / "verification.db")
    try:
        store.start_run("job", "thread", workdir=str(repo))
        store.update_run("job", turn_status="done", tree_id="tree")
        store.add_step("job", 0, "gates", detail=scan)
        store.add_step("job", 0, "local_checks", detail={"checks": [asdict(result)]})
        decision = driver.decide(
            store.get("job") or {}, scan, None, now_ms=1, local_checks=[asdict(result)]
        )
        assert decision.verdict == "local_verified"
        store.update_run("job", state=ENDED, verdict=decision.verdict)
        steps = store.steps("job")
        assert steps[-1]["detail"]["checks"] == [asdict(result)]
        run = store.get("job") or {}
        answer = verdict.from_run(run, steps)
        assert answer.verdict == "verified" and "local_verified" in answer.summary
        assert answer.checks[-1].ok
        assert verdict.from_run({**run, "iteration": 1}, steps).verdict == "unverified"
        assert verdict.from_run({**run, "tree_id": "changed"}, steps).verdict == "unverified"
    finally:
        store.close()


def test_nonzero_exit_brings_a_bounded_follow_up(repo: Path):
    commands = local_checks.discover(repo, trusted=True)
    (repo / "test_app.py").write_text("def test_app():\n    assert False\n", encoding="utf-8")
    [result] = local_checks.run(repo, commands, trusted=True)
    assert result.status == "failed" and result.exit_code == 1
    run = {"turn_status": "done", "tree_id": "tree"}
    scan = {"status": "clean", "files": 1, "tree_id": "tree"}
    decision = driver.decide(run, scan, None, now_ms=1, local_checks=[asdict(result)])
    assert decision.action == driver.FOLLOW_UP and "pytest" in decision.prompt


@pytest.mark.parametrize("judged", ["unverified", "failed"])
def test_a_review_verdict_is_not_lost_to_green_ci(judged):
    run = {"state": ENDED, "turn_status": "done", "verdict": judged, "verdict_reason": "review"}
    steps = [
        {"step": "gates", "detail": {"status": "clean", "committed": True}},
        {"step": "evidence", "detail": {"checks": "passing"}},
    ]
    answer = verdict.from_run(run, steps)
    assert answer.verdict == judged and "review" in answer.summary
