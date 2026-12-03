"""Replay two spoken requests before the first workspace tool call exists."""

import asyncio
import json

import pytest

from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.protocols import ExecutionContext, SupervisorToolDescriptor, ToolResult
from dodaios.i18n import t
from tests.fakes.fake_native_voice import FakeToolGateway
from tests.fakes.fake_subscription_session import (
    PausingSubscriptionReasoning,
    SubscriptionGateway,
    completed_response,
    spoken_result,
)
from tests.unit.live import test_subscription_session as live

make_session = live.make_session
LAUNCH = "Start a coding agent to write an installation guide for the sample project."
COMPOUND_LAUNCH = (
    "Here is the next part of our exercise. Could you describe the sample layout and "
    "spawn a, um, a small documentation agent to write an installation guide?"
)
STATUS = "While you are doing that, check on the other coding agents and tell me their status."
STATUS_ANSWER = "The parser agent is waiting for input."
START_ANSWER = "The installation guide agent is running."
CREATE = {"action": "create", "prompt": "Write an installation guide for the sample project."}
CREATED = {
    "status": "created",
    "agents": [{"terminal_id": "thread:sample-guide"}],
    "deliveries": [{"terminal_id": "thread:sample-guide", "status": "accepted"}],
}


class Workspace(SubscriptionGateway):
    """A recording launcher below the real workspace tool and voice dispatcher."""

    def __init__(self, creation):
        super().__init__()
        self.creation = creation
        self.tool = WorkspaceOrchestrationTool(self)

    def catalog(self):
        tool = self.tool
        return (SupervisorToolDescriptor(
            tool.name, tool.description, tool.schema, tool.risk_tier,
            is_action_tool=True, describe_args=tool.describe_args,
        ),)

    async def execute(self, name, args, request):
        assert name == self.tool.name
        context = ExecutionContext(
            request.trace_id, request.user_utterance, request.config_snapshot, None
        )
        return await self.tool.execute(args, context)

    async def run(self, args, *, trace_id):
        self.calls.append(args)
        if args["action"] == "status":
            return {"status": "ok", "counts": {"needs_input": 1}, "needs_you": ["parser"]}
        assert args["action"] == "create"
        return self.creation


def tool_round(identifier, args):
    return completed_response(identifier, [
        live.agent_call(identifier, WorkspaceOrchestrationTool.name, args),
    ])


def say(identifier, text):
    return completed_response(identifier, [spoken_result(text)])


def spoken(session):
    return [event["content"] for event in session._connection.sent
            if event["type"] == "session.commentary.append"]


def reports_parser_status(text):
    words = text.casefold()
    return "parser" in words and any(cue in words for cue in ("input", "waiting", "needs"))


def status_receipt(session):
    found = []
    for _, name, args, receipt in session._ledger.operations(session.session_id):
        if name == "call_tool":
            name, args = args["name"], json.loads(args["arguments_json"])
        if name == "task_status":
            found.append(receipt)
        elif name == WorkspaceOrchestrationTool.name and args.get("action") == "status":
            found.append(receipt["output"])
    assert len(found) == 1
    return found[0]


async def caption(session, identifier, text, *, final=True):
    await session._event({
        "type": f"session.input_transcript.{'done' if final else 'delta'}",
        "segment_id": identifier, "transcript": text, "snapshot": True, "is_final": final,
        "start_ms": 1, "end_ms": 3 if final else 2,
    })


async def delegation(session, identifier, prompt):
    await session._event({
        "type": "session.delegation.created", "delegation": {"id": identifier}, "prompt": prompt,
    })


async def settle(session):
    async with asyncio.timeout(10):
        while session._jobs:
            await live.wait_for_jobs(session)


class DelayedLaunch:
    """The provider answers only the current request and may retry its delegation."""

    def __init__(self, status_tool, status_answer=STATUS_ANSWER):
        self.status_tool = status_tool
        self.status_answer = status_answer
        self.planning = asyncio.Event()
        self.release = asyncio.Event()
        self.proposed = 0
        self.active_launch_rounds = 0

    async def stream(self, **request):
        latest = request["input"][-1]
        if latest.get("type") == "function_call_output":
            answer = self.status_answer if latest["call_id"] == "read-status" else START_ANSWER
            response = say("answer", answer)
        elif latest.get("role") == "user" and latest["content"][0].get("text") == STATUS:
            if self.status_tool == "task_status":
                response = completed_response("read-status", [{
                    "type": "function_call", "id": "read-status", "call_id": "read-status",
                    "name": "task_status", "arguments": "{}",
                }])
            else:
                response = tool_round("read-status", {"action": "status"})
        else:
            self.planning.set()
            self.active_launch_rounds += 1
            try:
                await self.release.wait()
            finally:
                self.active_launch_rounds -= 1
            self.proposed += 1
            response = tool_round(f"create-guide-{self.proposed}", CREATE)
        for event in response:
            yield event


@pytest.mark.parametrize(("order", "first_delegated", "status_tool", "status_answer"), [
    (LAUNCH, True, "workspace-orchestrate", STATUS_ANSWER),
    (LAUNCH, True, "task_status", STATUS_ANSWER),
    (LAUNCH, False, "task_status", STATUS_ANSWER),
    (LAUNCH, False, "task_status", STATUS_ANSWER + " " + START_ANSWER),
    (COMPOUND_LAUNCH, False, "task_status", STATUS_ANSWER),
], ids=["planning-workspace-status", "planning-task-status", "caption-only-task-status",
        "status-includes-unconfirmed-start", "compound-spoken-order"])
async def test_status_returns_before_the_requested_agent_is_launched(
    make_session, order, first_delegated, status_tool, status_answer,
):
    launcher = Workspace(CREATED)
    session, _, _, _, _, _ = make_session([], launcher)
    session._reasoning = provider = DelayedLaunch(status_tool, status_answer)
    try:
        if first_delegated:
            # The wire may ask for reasoning before ASR finalizes the user segment.
            await caption(session, "voice-turn", order.rstrip("."), final=False)
            await delegation(session, "first", order)
            await asyncio.wait_for(provider.planning.wait(), 10)
        await caption(session, "voice-turn", order)
        await live.delegate_input(session, "second", STATUS)
        await live._until(lambda: any(map(reports_parser_status, spoken(session))))
        assert [args["action"] for args in launcher.calls] == ["status"]
        assert status_receipt(session)["needs_you"] == ["parser"]
        assert all(START_ANSWER not in text for text in spoken(session))
        if first_delegated:
            assert provider.active_launch_rounds == 1
        status_messages = len(spoken(session))

        provider.release.set()
        await settle(session)
        assert [args["action"] for args in launcher.calls] == ["status", "create"]
        assert launcher.calls[-1]["prompt"] == CREATE["prompt"]
        receipt = session._ledger.operation(session.session_id, "create-guide-1")
        assert receipt["success"] and receipt["output"]["agents"] == CREATED["agents"]
        assert START_ANSWER in spoken(session)[status_messages:]
        # A replay can arrive with a fresh delegation ID, and the model supplies
        # a fresh tool-call ID per proposal. No new user request authorized it.
        await delegation(session, "second", STATUS)
        await delegation(session, "delayed-original", order)
        await settle(session)
        assert [args["action"] for args in launcher.calls].count("create") == 1
    finally:
        provider.release.set()
        await session.handle_control({"type": "cancel_work"})
        await settle(session)


def assert_recorded_create(operation, receipt):
    output = operation["output"]
    assert output["status"] == receipt["status"]
    assert output.get("reason") == receipt.get("reason")
    assert output.get("terminal_id") == receipt.get("terminal_id")
    assert output.get("agents", []) == receipt.get("agents", [])
    assert output.get("deliveries", []) == receipt.get("deliveries", [])
    if receipt.get("agents"):
        assert operation["success"] is True  # The pane exists, even if delivery is uncertain.
    else:
        assert operation["success"] is False
        assert output["success"] is False


@pytest.mark.parametrize(("receipt", "reply"), [
    ({"status": "unavailable", "reason": "The fixture launcher is offline."}, "launch_unconfirmed"),
    ({"status": "needs_clarification", "reason": "Choose a project."}, "launch_clarify"),
    ({"status": "created", "agents": []}, "launch_unconfirmed"),
    ({**CREATED, "deliveries": [{"terminal_id": "thread:sample-guide", "status": "uncertain"}]},
     "launch_delivery_unconfirmed"),
], ids=["failed", "tool-returned-without-a-create", "missing-id", "uncertain-brief-delivery"])
async def test_failed_or_unconfirmed_launch_cannot_be_announced(make_session, receipt, reply):
    launcher = Workspace(receipt)
    session, _, _, _, _, _ = make_session([
        tool_round("attempt", CREATE), say("unfounded", START_ANSWER),
        say("honest", "I could not confirm the launch."),
    ], launcher)
    await live.delegate_input(session, "first", LAUNCH)
    await settle(session)
    assert [args["action"] for args in launcher.calls] == ["create"]
    assert_recorded_create(session._ledger.operation(session.session_id, "attempt"), receipt)
    assert spoken(session) == [t(f"speech.{reply}", "en")]


async def test_successful_gateway_reply_requesting_clarification_does_not_confirm_a_start(
    make_session,
):
    name = WorkspaceOrchestrationTool.name
    receipt = {"status": "needs_clarification", "reason": "Choose a project."}
    gateway = FakeToolGateway(Workspace(receipt).catalog())
    gateway.results[name] = ToolResult(True, receipt)
    session, _, _, _, _, _ = make_session([
        tool_round("attempt", CREATE), say("unfounded", START_ANSWER),
    ], gateway)
    await live.delegate_input(session, "first", LAUNCH)
    await settle(session)
    assert gateway.calls == [(name, CREATE)]
    stored = session._ledger.operation(session.session_id, "attempt")
    assert stored["success"] is True and stored["output"]["status"] == "needs_clarification"
    assert not stored["output"].get("agents") and not stored["output"].get("terminal_id")
    assert spoken(session) == [t("speech.launch_clarify", "en")]


@pytest.mark.parametrize("created", [True, False], ids=["delivered", "failed"])
async def test_language_repair_respects_the_create_receipt(make_session, created):
    launcher = Workspace(CREATED if created else {"status": "unavailable"})
    draft = "Der neue Agent arbeitet jetzt an der Anleitung für das Projekt."  # i18n-allow
    session, reasoning, _, _, _, _ = make_session([
        tool_round("create", CREATE), say("draft", draft), say("render", START_ANSWER),
    ], launcher, reply_language="en")
    await live.delegate_input(session, "order", LAUNCH)
    await settle(session)

    assert [args["action"] for args in launcher.calls] == ["create"]
    if created:
        assert len(reasoning.requests) == 3 and reasoning.requests[-1]["tools"] == []
        assert spoken(session) == [START_ANSWER]
    else:
        assert len(reasoning.requests) == 2
        assert spoken(session) == [t("speech.launch_unconfirmed", "en")]


@pytest.mark.parametrize(("receipt", "reply"), [
    ({"status": "unavailable"}, "launch_unconfirmed"),
    ({**CREATED, "deliveries": [{"terminal_id": "thread:sample-guide", "status": "uncertain"}]},
     "launch_delivery_unconfirmed"),
], ids=["failed", "uncertain-delivery"])
async def test_background_launch_report_uses_the_finished_tool_receipt(
    make_session, receipt, reply,
):
    launcher = Workspace(receipt)
    session, _, _, _, _, _ = make_session([say("report", START_ANSWER)], launcher)
    release = asyncio.Event()
    run = launcher.run

    async def delayed(args, *, trace_id):
        await release.wait()
        return await run(args, trace_id=trace_id)

    launcher.run = delayed
    try:
        await caption(session, "voice-turn", LAUNCH)
        pending = await session._tools.execute_releasable(
            "slow-create", WorkspaceOrchestrationTool.name, CREATE, session._tools.revision,
            deadline_s=0.001,
        )
        assert pending["pending"] and not spoken(session)
        release.set()
        await asyncio.gather(*session._background_work)
        await live._until(lambda: bool(spoken(session)))
        await settle(session)
        assert [args["action"] for args in launcher.calls] == ["create"]
        persisted = session._ledger.operation(session.session_id, "slow-create")
        assert_recorded_create(persisted, receipt)
        assert spoken(session) == [t(f"speech.{reply}", "en")]
    finally:
        release.set()
        await asyncio.gather(*session._background_work)
        await settle(session)


@pytest.mark.parametrize(("earlier_count", "claim"), [
    (0, START_ANSWER), (2, START_ANSWER), (0, START_ANSWER + " What else do you need?"),
], ids=["no-history", "unrelated-creations", "claim-followed-by-question"])
async def test_an_unattempted_launch_cannot_be_announced(make_session, earlier_count, claim):
    launcher = Workspace(CREATED)
    tasks = ["Check the parser.", "Check the sample formatter."][:earlier_count]
    rounds = []
    for i, task in enumerate(tasks):
        rounds.extend([
            tool_round(f"earlier-create-{i}", {"action": "create", "prompt": task}),
            say(f"earlier-answer-{i}", "The earlier agent was created."),
        ])
    rounds.extend(say(f"claim-{index}", claim) for index in range(8))
    session, _, _, _, _, _ = make_session(rounds, launcher)
    for i, task in enumerate(tasks):
        launcher.creation = {"status": "created", "agents": [{"terminal_id": f"thread:prior-{i}"}]}
        await live.delegate_input(session, f"prior-{i}", f"Start a coding agent. {task}")
        await settle(session)
    prior_receipts = session._ledger.operations(session.session_id)
    assert len(prior_receipts) == earlier_count
    before = len(spoken(session))
    await live.delegate_input(session, "first", LAUNCH)
    await settle(session)
    assert [args["prompt"] for args in launcher.calls] == tasks
    assert session._ledger.operations(session.session_id) == prior_receipts
    assert all(START_ANSWER not in text for text in spoken(session)[before:])


async def test_late_final_caption_does_not_repeat_an_already_receipted_launch(make_session):
    launcher = Workspace(CREATED)
    session, _, _, _, _, _ = make_session([], launcher)
    session._reasoning = provider = DelayedLaunch("task_status")
    provider.release.set()
    await caption(session, "voice-turn", LAUNCH.rstrip("."), final=False)
    await delegation(session, "early", LAUNCH)
    await settle(session)
    assert [args["action"] for args in launcher.calls] == ["create"]
    assert session._ledger.operation(session.session_id, "create-guide-1")["output"] == CREATED
    await caption(session, "voice-turn", LAUNCH)
    await live.delegate_input(session, "second", STATUS)
    await settle(session)
    assert [args["action"] for args in launcher.calls] == ["create", "status"]
    assert any(map(reports_parser_status, spoken(session)))


async def test_cancel_control_withdraws_late_replay_but_allows_a_fresh_request(make_session):
    launcher = Workspace(CREATED)
    session, _, _, _, _, _ = make_session([], launcher)
    session._reasoning = provider = DelayedLaunch("task_status")
    try:
        await caption(session, "first-utterance", LAUNCH.rstrip("."), final=False)
        await delegation(session, "first-request", LAUNCH)
        await asyncio.wait_for(provider.planning.wait(), 10)
        await session.handle_control({"type": "cancel_work"})
        provider.release.set()
        await settle(session)
        await caption(session, "first-utterance", LAUNCH)
        await delegation(session, "late-original", LAUNCH)
        await settle(session)
        assert launcher.calls == []
        assert START_ANSWER not in spoken(session)
        await live.delegate_input(session, "fresh-user-request", LAUNCH)
        await settle(session)
        assert [args["action"] for args in launcher.calls] == ["create"]
    finally:
        provider.release.set()
        await session.handle_control({"type": "cancel_work"})
        await settle(session)


async def test_replanned_create_reuses_its_receipt_and_a_fresh_order_can_launch(make_session):
    launcher = Workspace(CREATED)
    session, _, _, _, _, _ = make_session([
        tool_round("initial-call", {**CREATE, "request_id": "initial"}),
        tool_round("replanned-call", {**CREATE, "request_id": "different"}),
        say("first-answer", START_ANSWER),
        tool_round("fresh-call", CREATE), say("second-answer", START_ANSWER),
    ], launcher)
    await live.delegate_input(session, "first", LAUNCH)
    await settle(session)
    assert [args["action"] for args in launcher.calls] == ["create"]
    retried = session._ledger.operation(session.session_id, "replanned-call")
    original = session._ledger.operation(session.session_id, "initial-call")
    assert retried["output"] == original["output"]
    assert retried["reused_receipt"]
    await live.delegate_input(session, "second", LAUNCH)
    await settle(session)
    assert [args["action"] for args in launcher.calls] == ["create", "create"]
    fresh = session._ledger.operation(session.session_id, "fresh-call")
    assert fresh["success"] and not fresh.get("reused_receipt")


@pytest.mark.parametrize("replacement", [
    "Cancel the agent launch. I do not want that agent started.",
    "Actually, check on the existing coding agent instead.",
], ids=["cancel", "correct-to-inspection"])
async def test_an_explicit_change_withdraws_the_unstarted_launch(make_session, replacement):
    launcher = Workspace(CREATED)
    session, _, _, _, _, _ = make_session([], launcher)
    session._reasoning = provider = PausingSubscriptionReasoning([
        tool_round("unused", CREATE), tool_round("stale-create", CREATE),
        say("answer", "I will leave the installation guide alone."),
        tool_round("late-proposal", CREATE), say("late-answer", START_ANSWER),
    ])
    try:
        await live.delegate_input(session, "first", LAUNCH)
        await asyncio.wait_for(provider.entered[0].wait(), 10)
        await live.delegate_input(session, "second", replacement)
        provider.release[0].set()
        await settle(session)
        await delegation(session, "late-original", LAUNCH)
        await settle(session)
        assert launcher.calls == []
        assert START_ANSWER not in spoken(session)
    finally:
        provider.release[0].set()
        await session.handle_control({"type": "cancel_work"})
        await settle(session)


@pytest.mark.parametrize("asr_revision", [False, True], ids=["new-utterance", "final-asr-revision"])
async def test_changed_brief_is_the_only_one_sent_to_the_launcher(make_session, asr_revision):
    launcher = Workspace(CREATED)
    revised = {"action": "create", "prompt": "Prepare a terminology glossary."}
    session, _, _, _, _, _ = make_session([], launcher)
    session._reasoning = provider = PausingSubscriptionReasoning([
        tool_round("old", CREATE), tool_round("revised", revised),
        say("answer", "The glossary agent is running."),
    ])
    try:
        if asr_revision:
            await caption(session, "one-utterance", LAUNCH, final=False)
            await delegation(session, "early", LAUNCH)
        else:
            await live.delegate_input(session, "first", LAUNCH)
        await asyncio.wait_for(provider.entered[0].wait(), 10)
        if asr_revision:
            await caption(session, "one-utterance", "Start a coding agent to prepare a glossary.")
        else:
            await live.delegate_input(
                session, "revision", "Actually, start the coding agent on a glossary instead.",
            )
        provider.release[0].set()
        await settle(session)
        assert [args["prompt"] for args in launcher.calls] == [revised["prompt"]]
        assert session._ledger.operation(session.session_id, "revised")["output"] == CREATED
        assert session._ledger.operation(session.session_id, "old") is None
    finally:
        provider.release[0].set()
        await session.handle_control({"type": "cancel_work"})
        await settle(session)
