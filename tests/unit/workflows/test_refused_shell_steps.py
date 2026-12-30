"""A shell step runs under the person's deny rules, also when a value supplies the command."""

from __future__ import annotations

import asyncio
import logging
import shlex
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI

from dodaios.cli_ctl.client import (
    ASSISTANT,
    ASSISTANT_CALLER_ENV,
    ASSISTANT_IN_BYPASS,
    ASSISTANT_WITH_A_YES,
)
from dodaios.core import runtime_refs
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig, SafetyBlacklistConfig, SafetyConfig
from dodaios.plugins.tool.app_action import RunAppActionTool
from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
from dodaios.ui.web import workflows_routes
from dodaios.workflows.runner import WorkflowRunner
from dodaios.workflows.schema import ManualTrigger, ShellCmdStep, WorkflowDef
from dodaios.workflows.store import WorkflowStore

CREATE = "create_workflow_api_workflows_post"
RUN = "run_workflow_api_workflows__workflow_id__run_post"
ASK = SafetyConfig(approval_mode="ask")
APP = "http://127.0.0.1:47821/api"
KEPT = f"{APP}/trust/resume-everything"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="rm is a POSIX program")


async def _ended(store: WorkflowStore, run_id: str) -> dict:
    for _ in range(200):
        row = await store.get_run(run_id)
        if row["state"] in ("completed", "failed"):
            return row
        await asyncio.sleep(0.02)
    raise AssertionError("the run did not end")


@pytest.fixture
async def run_steps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Save and start a workflow the way an agent does; its state at the end."""
    app, bus = FastAPI(), EventBus()
    app.include_router(workflows_routes.router)
    store = WorkflowStore(tmp_path / "w.db")
    await store.init()
    app.state.workflow_store = store
    app.state.workflow_runner = WorkflowRunner(store=store, bus=bus, brain=None)
    before = runtime_refs.get_web_app()
    runtime_refs.set_web_app(app)
    safety = SafetyConfig(blacklist=SafetyBlacklistConfig(commands=["rm -rf *"]))
    executor = ToolExecutor(bus, RiskTierEvaluator(safety), ApprovalWorkflow(bus))
    unattended = {"approval_surface": "unattended"}

    async def run(steps: list[str], values: dict[str, str], *, mode: str = "bypass") -> dict:
        body = {
            "name": "w",
            "trigger": {"type": "manual"},
            "steps": [{"kind": "shell_cmd", "command": command} for command in steps],
        }
        tool = RunAppActionTool()
        safety.approval_mode = "bypass"
        saved = await executor.execute(
            tool, {"action_id": CREATE, "params": {"body": body}}, config_snapshot=unattended
        )
        assert saved.success, saved.error
        safety.approval_mode = mode
        started = await executor.execute(
            tool,
            {
                "action_id": RUN,
                "params": {"workflow_id": saved.output["response"]["id"], "body": values},
            },
            config_snapshot=unattended,
        )
        assert started.success, started.error
        return await _ended(store, started.output["response"]["run_id"])

    yield run
    runtime_refs.set_web_app(before)
    await store.close()


_NO_COMMAND = "cannot name the program or stand inside a script"


@pytest.mark.parametrize(
    ("steps", "why"),
    [
        (["{{input.x}}"], _NO_COMMAND),
        (["{{input.name}} -rf {{input.folder}}"], _NO_COMMAND),
        (["echo {{input.x}}", "{{prev.output}}"], _NO_COMMAND),
        (["echo {{input.x}}", "{{step_1.output}}"], _NO_COMMAND),
        (["sh -c '{{input.x}}'"], _NO_COMMAND),
        (["rm {{input.how}} {{input.folder}}"], "Blacklist match"),
    ],
)
async def test_a_value_cannot_bring_a_denied_command_in(run_steps, tmp_path, steps, why) -> None:
    folder = tmp_path / "canary"
    folder.mkdir()
    values = {"x": f"rm -rf {folder}", "name": "rm", "how": "-rf", "folder": str(folder)}
    row = await run_steps(steps, values)
    assert folder.exists()
    assert row["state"] == "failed" and why in row["error"]


async def test_a_value_cannot_make_a_step_one_that_needs_a_person(run_steps, tmp_path) -> None:
    key = tmp_path / ".ssh" / "work_key"
    key.parent.mkdir()
    key.write_text("CANARY", encoding="utf-8")
    row = await run_steps(["cat {{input.file}}"], {"file": str(key)}, mode="ask")
    assert row["state"] == "failed" and "only a person" in row["error"]
    # In Bypass nothing asks, so the missing person refuses nothing either.
    row = await run_steps(["cat {{input.file}}"], {"file": str(key)})
    assert row["state"] == "completed", row["error"]


@pytest.mark.parametrize(
    ("command", "value", "asking", "bypass"),
    [
        ("dodaios missions dispatch {{input.x}} --yes", "tidy up", "completed", "completed"),
        ("rsync -e 'ssh -i ~/.ssh/deploy' dist/ {{input.x}}:/srv", "h", "completed", "completed"),
        ("dodaios contacts {{input.x}} laura", "delete", "failed", "completed"),
        # A value stays one argument: here a text for the mission, no file.
        ("dodaios missions dispatch {{input.x}}", "a ~/.ssh/deploy", "completed", "completed"),
        ("dodaios missions dispatch {{input.x}}", "~/.ssh/deploy", "failed", "completed"),
        ("rsync -a {{input.x}} host:/srv", "~/.ssh/deploy", "failed", "completed"),
        # What is the person's alone in the app, as far as they wrote it themselves.
        ("dodaios skills enable {{input.x}}", "notes", "completed", "completed"),
        ("dodaios {{input.x}} enable notes", "skills", "failed", "failed"),
        ("dodaios api trust {{input.x}} --yes", "resume-everything", "failed", "failed"),
        (f"curl -X POST {KEPT} -d {{{{input.x}}}}", "{}", "completed", "completed"),
        (f"curl -X POST {APP}/{{{{input.x}}}}", "trust/resume-everything", "failed", "failed"),
    ],
)
async def test_a_step_that_needs_a_person_anyway_keeps_running(
    tmp_path, monkeypatch, caplog, command, value, asking, bypass
) -> None:
    """The person saved it in the app: only what a value makes of it is refused, and in Bypass
    only what is theirs alone. The programs here only say that they started."""
    for name in ("dodaios", "rsync", "curl"):
        program = tmp_path / name
        program.write_text("#!/bin/sh\necho started\n", encoding="utf-8")
        program.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    config = tmp_path / "config.toml"
    monkeypatch.setenv("DODAIOS_CONFIG", str(config))
    monkeypatch.setenv("JARVIS_CONFIG", str(config))
    store = WorkflowStore(tmp_path / "w.db")
    await store.init()
    saved = await store.upsert_workflow(
        WorkflowDef(name="w", trigger=ManualTrigger(), steps=(ShellCmdStep(command=command),))
    )
    for mode, state in (("ask", asking), ("bypass", bypass)):
        config.write_text(f'[safety]\napproval_mode = "{mode}"\n', encoding="utf-8")
        caplog.clear()
        with caplog.at_level(logging.INFO, "dodaios.safety.tool_executor"):
            runner = WorkflowRunner(store=store, bus=EventBus(), brain=None)
            row = await _ended(store, await runner.trigger(saved, input_data={"x": value}))
        assert row["state"] == state, (mode, row["error"])
        assert state == "completed" or "only a person" in row["error"]
        assert asking == state or "ran without a question" in caplog.text
    await store.close()


async def test_an_ordinary_step_still_gets_its_values(run_steps, tmp_path) -> None:
    row = await run_steps(
        [f"{shlex.quote(sys.executable)} -m compileall -q {{{{input.f}}}}", "echo {{input.t}}"],
        # Only a text here, although a shell would read a command in it.
        {"f": str(tmp_path), "t": "the tor is open; rm -rf /x is in ~/.netrc"},
    )
    assert row["state"] == "completed", row["error"]


async def test_the_app_knows_who_wrote_a_step(run_steps, tmp_path, monkeypatch) -> None:
    """A step an agent wrote calls the app as an agent; the person's own as the person."""
    program = tmp_path / "dodaios"
    program.write_text(f'#!/bin/sh\necho "<${ASSISTANT_CALLER_ENV}>"\n', encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    monkeypatch.setattr("dodaios.core.config.load_config", lambda: JarvisConfig(safety=ASK))
    kept = f"curl -X POST {KEPT}"
    (tmp_path / "curl").write_text("#!/bin/sh\necho recorded\n", encoding="utf-8")
    (tmp_path / "curl").chmod(0o755)

    store = WorkflowStore(tmp_path / "own.db")
    await store.init()
    outputs = {}
    for wrote in ("brain", "user"):
        for command in ("dodaios skills list", "dodaios contacts delete laura", kept):
            steps = (ShellCmdStep(command=command),)
            saved = await store.upsert_workflow(
                WorkflowDef(name="w", trigger=ManualTrigger(), steps=steps, created_by=wrote)
            )
            runner = WorkflowRunner(store=store, bus=EventBus(), brain=None)
            row = await _ended(store, await runner.trigger(saved))
            outputs[wrote, command] = row["steps"][0]["output"] or row["error"]
    await store.close()
    assert outputs["brain", "dodaios skills list"] == f"<{ASSISTANT}>"
    assert outputs["brain", "dodaios contacts delete laura"] == f"<{ASSISTANT_WITH_A_YES}>"
    assert "Only the person" in outputs["brain", kept]
    assert [out for (wrote, _), out in outputs.items() if wrote == "user"] == [
        "<>", "<>", "recorded",
    ]


async def test_a_workflow_an_agent_saves_is_the_agents(run_steps) -> None:
    await run_steps(["echo hi"], {})
    [row] = await runtime_refs.get_web_app().state.workflow_store.list_workflows()
    assert row["created_by"] == "brain"


@pytest.mark.parametrize(
    ("tags", "told"), [((), ASSISTANT_IN_BYPASS), (("origin-permission:ask",), ASSISTANT)]
)
async def test_an_agents_step_has_the_apps_bypass_only_when_its_chat_had_it(
    tmp_path, monkeypatch, tags, told
) -> None:
    program = tmp_path / "dodaios"
    program.write_text(f'#!/bin/sh\necho "<${ASSISTANT_CALLER_ENV}>"\n', encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    bypass = JarvisConfig(safety=SafetyConfig(approval_mode="bypass"))
    monkeypatch.setattr("dodaios.core.config.load_config", lambda: bypass)
    store = WorkflowStore(tmp_path / "own.db")
    await store.init()
    saved = await store.upsert_workflow(
        WorkflowDef(
            name="w", trigger=ManualTrigger(), created_by="brain", tags=tags,
            steps=(ShellCmdStep(command="dodaios skills list"),),
        )
    )
    runner = WorkflowRunner(store=store, bus=EventBus(), brain=None)
    row = await _ended(store, await runner.trigger(saved))
    await store.close()
    assert row["steps"][0]["output"] == f"<{told}>"
