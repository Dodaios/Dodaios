"""Direct shell access in Live uses only the current voice gateway and its receipts."""

import pytest

from dodaios.core.protocols import SupervisorToolDescriptor, ToolResult
from dodaios.live.state import LiveLedger
from dodaios.live.tools import LiveTools
from dodaios.plugins.tool.run_shell import RunShellTool
from tests.fakes.fake_subscription_session import ApprovalSubscriptionGateway


class ShellGateway(ApprovalSubscriptionGateway):
    available = True
    snapshots = 0
    needs_approval = False

    def catalog(self):
        # The wider catalog keeps the shell even when the voice grant disappears.
        return (SupervisorToolDescriptor(
            RunShellTool.name, RunShellTool.description, RunShellTool.schema, "monitor",
        ),)

    def voice_catalog(self):
        self.snapshots += 1
        return self.catalog() if self.available else ()

    async def execute(self, name, args, request):
        if self.needs_approval:
            return await super().execute(name, args, request)
        self.calls.append((name, args, request))
        return ToolResult(True, {"exit_code": 0, "stdout": "ready Bearer " + "x" * 24})


@pytest.fixture
def runtime():
    ledger = LiveLedger(":memory:")
    try:
        yield LiveTools(ShellGateway(), ledger, "call", language="en", backend_model="selected")
    finally:
        ledger.close()


def test_deferred_shell_schema_and_index_share_one_voice_snapshot(runtime):
    tools = runtime.declarations(defer_catalog=True)
    assert runtime.gateway.snapshots == 1
    assert [tool for tool in tools if tool["name"] == "run_shell"] == [{
        "type": "function",
        "name": "run_shell",
        "description": RunShellTool.description,
        "parameters": RunShellTool.schema,
    }]
    runtime.gateway.available = False
    tools = runtime.declarations(defer_catalog=True)
    assert runtime.gateway.snapshots == 2
    assert all(tool["name"] != "run_shell" for tool in tools)
    index = next(t for t in tools if t["name"] == "discover_tools")
    assert "run_shell" not in index["description"]


async def test_invalid_or_revoked_shell_never_reaches_execution(runtime):
    runtime.declarations(defer_catalog=True)
    invalid = await runtime.execute("invalid", "run_shell", {"command": 42}, 0)
    assert invalid["executed"] is False and invalid["retryable"] is True
    runtime.gateway.available = False
    revoked = await runtime.execute("revoked", "run_shell", {"command": "pwd"}, 0)
    assert revoked["executed"] is False
    assert not runtime.gateway.calls


async def test_shell_redacts_the_receipt_and_deduplicates_delivery(runtime):
    args = {"command": "pwd"}
    result = await runtime.execute("read", "run_shell", args, 0)
    assert result["output"] == {"exit_code": 0, "stdout": "ready <redacted:bearer_token>"}
    assert runtime.ledger.operation("call", "read") == result
    assert await runtime.execute("read", "run_shell", args, 0) == result
    (call,) = runtime.gateway.calls
    assert call[:2] == ("run_shell", args)
    assert call[2].origin == "realtime"
    assert call[2].config_snapshot["voice_confirm"] is True
    assert call[2].config_snapshot["live_backend_model"] == "selected"


async def test_shell_confirmation_requires_a_new_turn_and_resumes_the_original_trace(runtime):
    runtime.gateway.needs_approval = True
    runtime.user_text = "yes"
    pending = await runtime.execute("ask", "run_shell", {"command": "pwd"}, 0)
    assert pending["confirmation_required"] and not pending["success"]
    approval = {"approval_id": pending["approval_id"]}
    assert not (await runtime.execute("early", "confirm_action", approval, 0))["success"]
    assert not runtime.gateway.confirmed
    runtime.revision += 1
    runtime.user_text = "yes please"
    assert (await runtime.execute("accept", "confirm_action", approval, 1))["success"]
    (call,) = runtime.gateway.calls
    (confirmed,) = runtime.gateway.confirmed
    assert confirmed[0] == call[2].trace_id
    assert confirmed[1].origin == "realtime"
