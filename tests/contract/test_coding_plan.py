"""Exercise one lead call through the workspace and real Git with scripted agent turns."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from uuid import uuid4

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.agentic_ide import git_ops, plan_checkouts
from dodaios.brain.delegate_tool import DelegateTool
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.coding_plan import CodingPlan, planned_session
from dodaios.core.delegated_work import collect_delegated_work
from dodaios.core.protocols import ChatTurn, ExecutionContext, current_chat_turn
from dodaios.orchestrator import async_tools, jobs
from dodaios.plugins.tool.job_tools import JobStatusTool, JobStopTool
from tests.contract import test_coding_launch_models as launch

rig = launch.rig
catalogs = launch.catalogs
_DONE = 'Recorded the change.\n```team-step\n{"status":"done"}\n```'
_OK = 'Checked the result.\n```team-verdict\n{"verdict":"approve","findings":[]}\n```'
_REVIEW = {"id": "review", "task": "Check the combined change", "model": "GPT 6.2 Astra"}
_UI = {"id": "ui", "task": "Build the view", "model": "Gemini Neon", "owns": ["view.txt"]}
_API = {"id": "api", "task": "Build the service", "model": "GPT 6.2 Astra", "owns": ["api.txt"]}


@pytest.mark.parametrize("bad", [
    [], [_UI], [_UI, _API], [_UI, _UI, _REVIEW], [_UI, dict(_REVIEW, owns=["bad"])],
    [dict(_UI, after=["missing"]), _REVIEW], [dict(_UI, after=["review"]), _REVIEW],
    [dict(_UI, after=["api"]), dict(_API, after=["ui"]), _REVIEW],
    [dict(_UI, owns=["src"]), dict(_API, owns=["SRC/data"]), _REVIEW],
    [dict(_UI, account="other"), _REVIEW], [dict(_UI, count=2), _REVIEW],
    *[[dict(_UI, owns=[p]), _REVIEW] for p in ("/root", "../bad", "a/.git/x", "a/*", "C:/bad")],
])
def test_bad_plan_cannot_dispatch(bad):
    with pytest.raises(ValueError):
        CodingPlan.parse(bad)


def test_plan_requires_approval_and_single_agent_stays_unchanged():
    tool = DelegateTool(lambda: {})
    single = {"target": "coding_agent", "task": "Fix the issue"}
    plan = {**single, "tasks": [_UI, _REVIEW]}
    assert tool.risk_tier_for_args(single) == "monitor"
    assert tool.risk_tier_for_args(plan) == "ask"
    assert "view.txt" in tool.describe_args(plan)["plan"]
    assert "Gemini Neon" in tool.describe_args(plan)["plan"]


@pytest.fixture
def project(rig, catalogs, monkeypatch, tmp_path):
    if not shutil.which("git"):
        pytest.skip("Git is not installed")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    root = Path(rig.workspace.folder)
    git_ops.init_repository(root)
    return root


def _write(root: Path, path: str) -> None:
    (root / path).write_text("content", encoding="utf-8")
    git_ops._ok(["add", path], root)
    git_ops._ok(["commit", "-m", "Implement assigned change"], root)


def _call(rig, project, nodes):
    tool = WorkspaceOrchestrationTool(rig.orchestrator)
    delegate = DelegateTool(lambda: {tool.name: tool})
    args = {
        "target": "coding_agent", "task": "Build the view and service",
        "completion_criteria": "Project tests pass", "tasks": nodes,
        "options": {"folder": str(project)},
    }
    ctx = ExecutionContext(
        trace_id=uuid4(), user_utterance=args["task"], config={"turn_id": "turn1"},
        memory_read=None,
    )
    return delegate, args, ctx


async def _start(rig, project, nodes):
    delegate, args, ctx = _call(rig, project, nodes)
    collected = []
    token = current_chat_turn.set(ChatTurn("lead", "turn1", "request", True, "trace"))
    try:
        with collect_delegated_work(collected.append):
            result = await delegate.execute(args, ctx)
            assert result.success, result
            repeated = await delegate.execute(args, ctx)
            assert repeated.output["job_id"] == result.output["job_id"]
            assert len(collected) == 1
            return result.output["job_id"], collected[0], ctx
    finally:
        current_chat_turn.reset(token)


async def _finish(work):
    async with asyncio.timeout(240):
        while True:
            result = await work.probe()
            if result and result["status"] != "running":
                return result
            await asyncio.sleep(.05)


def _script(rig, monkeypatch, choose):
    create = rig.service.create_session

    def scripted(**kwargs):
        session = create(**kwargs)
        rig.service.steps[session.session_id] = [choose(session)]
        return session

    monkeypatch.setattr(rig.service, "create_session", scripted)


async def test_two_writers_join_for_a_fresh_review(rig, project, monkeypatch):
    active = set()
    both = asyncio.Event()
    review_files = []
    original = plan_checkouts.base_commit(project)

    def choose(session):
        folder = Path(session.cwd)
        if session.title == _REVIEW["task"]:
            review_files.extend(p.name for p in folder.glob("*.txt"))
            return [
                make_event("tool_call", {"name": "shell", "call_id": "t",
                                         "input": {"command": "pytest -q"}}),
                make_event("tool_result", {"call_id": "t", "output": "4 passed in 1.0s"}),
                _OK,
            ]

        async def change(handle):
            assert planned_session.get() == session.session_id
            active.add((session.model, session.title))
            if len(active) == 2:
                both.set()
            await asyncio.wait_for(both.wait(), 90)
            name = "api.txt" if session.title == _API["task"] else "view.txt"
            await asyncio.to_thread(_write, folder, name)

        return [change, _DONE]

    _script(rig, monkeypatch, choose)
    jid, work, ctx = await _start(rig, project, [_UI, _API, _REVIEW])
    result = await _finish(work)
    status = await JobStatusTool().execute({"ids": [jid], "full": True}, ctx)
    full = async_tools.read_result(jid)
    assert result["status"] == "done", full
    assert status.success and "view.txt" in str(status.output)
    assert active == {("gemini-4-neon", _UI["task"]), ("gpt-6.2-astra", _API["task"])}
    assert sorted(review_files) == ["api.txt", "view.txt"]
    assert len({s.cwd for s in rig.threads()}) == 3
    assert plan_checkouts.base_commit(project) == original
    assert not list(project.glob("*.txt"))
    assert full["output"]["commit"] != original
    assert full["output"]["tests"]["verdict"] == "confirmed"


@pytest.mark.parametrize("problem", ["scope", "test", "verdict", "blocked"])
async def test_no_false_success_or_dependent_start(rig, project, monkeypatch, problem):
    def choose(session):
        if session.title == _REVIEW["task"]:
            return "Looks good" if problem == "verdict" else _OK
        if problem == "blocked":
            return '```team-step\n{"status":"blocked","note":"Needs input"}\n```'
        path = "other.txt" if problem == "scope" else "view.txt"
        _write(Path(session.cwd), path)
        return _DONE

    _script(rig, monkeypatch, choose)
    jid, work, _ = await _start(rig, project, [_UI, _REVIEW])
    assert (await _finish(work))["status"] == "failed"
    tasks = jobs.get_ledger().get(jid).meta["tasks"]
    if problem in {"scope", "blocked"}:
        assert len(rig.threads()) == 1
        assert tasks[-1]["state"] == "blocked"
    else:
        assert len(rig.threads()) == 2
        assert tasks[-1]["state"] == "failed"


async def test_each_step_runs_in_the_mode_set_for_its_coding_agent(
    rig, project, monkeypatch, own_settings
):
    own_settings(".codex/config.toml", 'approval_policy = "never"')
    own_settings(".gemini/antigravity-cli/settings.json", '{"toolPermission": "always-proceed"}')

    def choose(session):
        if session.title == _REVIEW["task"]:
            return _OK
        _write(Path(session.cwd), "view.txt")
        return _DONE

    _script(rig, monkeypatch, choose)
    jid, work, _ = await _start(rig, project, [_UI, _REVIEW])
    await _finish(work)
    modes = {"ui": "skip-permissions", "review": "sandbox-only"}
    assert {t["id"]: t["access"] for t in jobs.get_ledger().get(jid).meta["tasks"]} == modes
    assert {s.permission_mode for s in rig.threads()} == set(modes.values())


async def test_refuse_unavailable_model_before_creating_any_checkout(rig, project):
    delegate, args, ctx = _call(rig, project, [_UI, dict(_REVIEW, model="Unavailable")])
    token = current_chat_turn.set(ChatTurn("lead", "turn1", "request", True, "trace"))
    try:
        with collect_delegated_work(lambda _: pytest.fail("Started an invalid plan")):
            result = await delegate.execute(args, ctx)
            assert not result.success and "Unavailable" in str(result.output)
    finally:
        current_chat_turn.reset(token)
    assert not (project / ".worktrees").exists()
    assert not rig.threads()


async def test_user_stop_cancels_child_and_skips_queued_work(rig, project):
    rig.service.hold = asyncio.Event()
    jid, work, ctx = await _start(
        rig, project, [_UI, dict(_API, after=["ui"]), _REVIEW]
    )
    await asyncio.wait_for(rig.service.runner_started.wait(), 120)
    stopped = await JobStopTool().execute({"job_id": jid}, ctx)
    assert stopped.success and stopped.output["outcome"] == "stopping"
    assert (await _finish(work))["status"] == "cancelled"
    assert not rig.service.running_session_ids()
    await rig.settle()
    assert len(rig.service.prompts) == 1
    assert not rig.service.running_session_ids()


async def test_dependency_passes_the_exact_result_to_the_next_agent(rig, project, monkeypatch):
    child = {"id": "inspect", "task": "Check the view", "after": ["ui"]}

    def choose(session):
        if session.title == _UI["task"]:
            _write(Path(session.cwd), "view.txt")
            return _DONE
        assert (Path(session.cwd) / "view.txt").exists()
        return "Found a problem.\n```team-step\n{\"status\":\"blocked\"}\n```"

    _script(rig, monkeypatch, choose)
    jid, work, _ = await _start(rig, project, [child, _UI, _REVIEW])
    assert (await _finish(work))["status"] == "failed"
    child_row, writer, review = jobs.get_ledger().get(jid).meta["tasks"]
    assert child_row["base"] == writer["commit"]
    assert review["state"] == "blocked"
    assert "ui: Recorded the change" in rig.service.prompts[1][1]


async def test_plan_cannot_start_from_an_unowned_turn(rig, project):
    delegate, args, ctx = _call(rig, project, [_UI, _REVIEW])
    refused = await delegate.execute(args, ctx)
    assert not refused.success and "lead conversation" in str(refused.output)
    assert not rig.threads()


async def test_worktree_failure_never_falls_back_to_shared_files(rig, project, monkeypatch):
    def unavailable(*args, **kwargs):
        raise git_ops.GitError("No checkout")

    monkeypatch.setattr(git_ops, "prepare", unavailable)
    jid, work, _ = await _start(rig, project, [_UI, _REVIEW])
    assert (await _finish(work))["status"] == "failed"
    assert "No checkout" in jobs.get_ledger().get(jid).error
    assert not rig.threads()
    await rig.settle()
    assert not rig.service.prompts
    assert not rig.service.running_session_ids()
