"""Voice creates carry one approved order through a correctable brief rejection."""

import asyncio

import pytest

from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.protocols import ExecutionContext, SupervisorToolDescriptor
from dodaios.live.state import LiveLedger
from dodaios.live.tools import LiveTools
from tests.contract.test_workspace_chat_threads import app_chat, own_worktrees, rig  # noqa: F401
from tests.fakes.fake_native_voice import FakeToolGateway

CREATE = {"action": "create", "count": 1, "cli": "Codex",
          "prompt": "Make an upload survive a slow connection without losing the note."}
REJECTED = {"status": "needs_revision", "success": False, "input_written": False,
            "fix": [{"code": "no_done"}], "brief_kit": {"project_checks": ["pytest tests/sync"]}}


class VoiceGateway(FakeToolGateway):
    def __init__(self, workspace):
        self.tool = WorkspaceOrchestrationTool(workspace)
        super().__init__((SupervisorToolDescriptor(
            self.tool.name, self.tool.description, self.tool.schema, "monitor", True,
        ),))

    async def execute(self, name, arguments, request):
        assert name == self.tool.name
        return await self.tool.execute(arguments, ExecutionContext(
            request.trace_id, request.user_utterance, request.config_snapshot, None,
        ))


@pytest.fixture
def voice(tmp_path):
    ledger = LiveLedger(tmp_path / "voice.db")

    def build(workspace):
        live = LiveTools(VoiceGateway(workspace), ledger, "call", language="en", backend_model="")
        live.user_text = "Start one new agent to make uploads survive a slow connection."
        return live

    yield build
    ledger.close()


async def test_one_spoken_request_starts_one_thread_after_brief_revision(
    rig, briefs_on, voice, monkeypatch,  # noqa: F811
):
    live = voice(rig.orchestrator)
    run = rig.orchestrator.run
    statuses = []

    async def observe(args, **kwargs):
        result = await run(args, **kwargs)
        statuses.append(result["status"])
        if result["status"] == "needs_revision":
            assert [item["code"] for item in result["fix"]] == ["no_done"]
            assert not rig.threads()
        return result

    monkeypatch.setattr(rig.orchestrator, "run", observe)
    result = await live.execute("one", "workspace-orchestrate", CREATE, 0)
    assert result["success"] and statuses == ["needs_revision", "created"], result
    await live.execute("transport-replay", "workspace-orchestrate", CREATE, 0)
    await rig.settle()
    assert len(rig.threads()) == 1
    [(_, sent)] = rig.service.prompts
    assert CREATE["prompt"] in sent and "Done when:" in sent


class Receipts:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def run(self, args, *, trace_id):
        self.calls.append(args)
        self.entered.set()
        await self.release.wait()
        return self.reply


async def test_cancellation_before_revision_starts_nothing(voice):
    workspace = Receipts(REJECTED)
    live = voice(workspace)
    call = asyncio.create_task(live.execute("one", "workspace-orchestrate", CREATE, 0))
    await workspace.entered.wait()
    await live.cancel_work()
    workspace.release.set()
    result = await call
    assert not result["success"] and result["output"]["status"] == "superseded"
    assert len(workspace.calls) == 1


@pytest.mark.parametrize(("reply", "success", "attempts"), [
    ({"status": "pending"}, False, 1),
    ({"status": "uncertain"}, False, 1),
    ({}, False, 1),
    ({**REJECTED, "input_written": None}, False, 1),
    ({**REJECTED, "agents": [{"terminal_id": "id"}]}, False, 1),
    ({"status": "created", "agents": [{"terminal_id": "id"}]}, True, 1),
    (REJECTED, False, 2),
])
async def test_only_a_definitive_rejection_is_retried_once(voice, reply, success, attempts):
    workspace = Receipts(reply)
    workspace.release.set()
    result = await voice(workspace).execute("one", "workspace-orchestrate", CREATE, 0)
    assert result["success"] is success
    assert len(workspace.calls) == attempts
    if attempts == 2:
        assert "No agent started" in result["output"]["reason"]
        assert "pytest tests/sync" in workspace.calls[1]["_brief_parts"]["criteria"]
