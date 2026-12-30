"""One reading of runner receipts, independent of the selected coding seat."""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.orchestrator.verification import gates, handoff_summary, local_evidence, self_checks
from dodaios.orchestrator.verification.run_context import RunContext
from tests.fakes.factory_orders import OrderLog


@pytest.mark.parametrize("runner", sorted(CLI_RUNNERS))
def test_every_registered_runner_uses_the_same_ownership_and_evidence(runner):
    log = OrderLog()
    start = log.start_turn("turn")
    start["payload"]["runner"] = runner
    log.call("files", "apply_patch", {"changes": [{"path": "src/a.py"}, {"path": "src/b.py"}]})
    log.result("files")
    log.call("test", "RunCommand", {"CommandLine": "python -m pytest"})
    log.result("test", "1 passed in 0.1s", exit_code=0)
    assert gates.written_paths(log.events) == ["src/a.py", "src/b.py"]
    assert self_checks.read(log.events)["passed"]
    log.call("edit", "write_file", {"filePath": "test_sum.py"})
    assert not self_checks.read(log.events)["passed"]
    assert gates.written_paths(log.events)[-1] == "test_sum.py"


def test_reused_identifiers_and_misleading_commands_supply_no_proof():
    log = OrderLog()
    log.start_turn("worker")
    log.call("t", "shell", {"command": "pytest -q"})
    log.result("t", "1 passed", agent_id="other")
    log.run("read", "echo pytest -q", "pytest -q")
    log.run("commit", "git commit -m 'pytest -q'", "ok")
    assert not self_checks.read(log.events)["passed"]
    log.run("mask", "pytest -q || true", "")
    assert not self_checks.read(log.events)["passed"]
    log.result("t", "1 failed in 0.1s")
    assert not self_checks.read(log.events)["passed"]
    log.call("c", "command_execution", {"cmd": ["python", "-m", "pytest"]})
    log.result("c", exit_code=1)
    assert not self_checks.read(log.events)["passed"]


def test_a_report_comes_only_from_the_final_worker_message():
    log = OrderLog()
    log.start_turn("one")
    log.text("Earlier result")
    log.start_turn("two")
    log.text("Trying another option", phase="commentary")
    log.text("A nested report", agent_id="child")
    assert not handoff_summary.reported_outcome(log.events, "two")["outcome"]
    log.text("Missing keys return None.\nRESULT: fixed")
    saved = handoff_summary.reported_outcome(log.events, "two")
    assert saved["outcome"] == "Missing keys return None."
    assert saved["result"].startswith("RESULT: fixed")


@pytest.mark.parametrize("where", ["before", "after"])
def test_a_changed_checkout_never_gets_a_green_check(tmp_path: Path, where: str):
    from dodaios.orchestrator.verification import local_checks

    (tmp_path / "AGENTS.md").write_text("Lint with `ruff check .`.\n", encoding="utf-8")
    (tmp_path / "file.py").write_text("x = 0\n", encoding="utf-8")
    folder = str(tmp_path.resolve())
    commands = local_checks.discover(folder)
    assert commands
    trees = iter(["changed"] if where == "before" else ["base", "changed"])
    result = local_evidence.measure(
        RunContext("lead", folder, commands=commands), "base", lambda _cwd: next(trees),
    )
    [check] = result["checks"]
    assert check["status"] == "error" and "checkout changed" in check["reason"]


def test_review_can_cite_a_final_blank_context_line(tmp_path):
    from dodaios.orchestrator.verification import intent_review
    from tests.fakes.canary_repository import git

    git(tmp_path, "init", "-q")
    source = tmp_path / "worker.py"
    source.write_text("answer = 0\n\n", encoding="utf-8")
    git(tmp_path, "add", "worker.py")
    old = git(tmp_path, "write-tree").strip()
    source.write_text("answer = 42\n\n", encoding="utf-8")
    git(tmp_path, "add", "worker.py")
    current = git(tmp_path, "write-tree").strip()
    patch = gates.diff_of({"folder": str(tmp_path), "base": old, "tree_id": current})
    index = intent_review.citations(patch)
    assert not index.incomplete
    assert index.contains("worker.py", 1) and index.contains("worker.py", 2)
