"""Only the latest version of a spoken turn should reach a Live tool."""

from contextlib import closing

import pytest

from dodaios.live.state import LiveLedger
from dodaios.live.tools import LiveTools
from tests.fakes.fake_subscription_session import ApprovalSubscriptionGateway


@pytest.fixture
def tools():
    with closing(LiveLedger(":memory:")) as ledger:
        gateway = ApprovalSubscriptionGateway()
        yield LiveTools(gateway, ledger, "call", language="en", backend_model="")


async def test_gateway_gets_corrected_context_and_latest_words_separately(tools):
    tools.note_user_caption("Check the red folder.", "one")
    tools.note_user_caption("Check the blue folder.", "one", is_final=True)
    tools.note_user_caption("Only the newest file.", "two", is_final=True)

    await tools.execute("lookup", "inspect-state", {}, tools.revision)
    [(_, _, request)] = tools.gateway.calls
    assert request.user_utterance == "Check the blue folder. Only the newest file."
    assert request.config_snapshot["workspace_user_utterance"] == "Only the newest file."


@pytest.mark.parametrize("second", ["Check", "Check that", "Check that again"])
def test_distinct_utterances_can_share_a_prefix_or_repeat(tools, second):
    tools.note_user_caption("Check that", "first", is_final=True)
    tools.note_user_caption(second, "second", is_final=True)

    assert tools.request_text == f"Check that {second}"
    assert tools.user_text == second


def test_late_final_corrects_its_own_segment_without_retaking_the_turn(tools):
    tools.note_user_caption("Check April.", "first")
    tools.note_user_caption("Use the archive.", "second", is_final=True)
    tools.note_user_caption("Check May.", "first", is_final=True)

    assert tools.request_text == "Check May. Use the archive."
    assert tools.user_text == "Use the archive."


async def test_only_a_final_yes_can_approve_once(tools):
    tools.note_user_caption("Inspect the state.", "order", is_final=True)
    pending = await tools.execute("ask", "inspect-state", {}, tools.revision)
    args = {"approval_id": pending["approval_id"]}

    async def confirm(call_id):
        return await tools.execute(call_id, "confirm_action", args, tools.revision)

    tools.revision += 1
    tools.note_user_caption("Yes", "answer")
    assert (await confirm("partial"))["executed"] is False
    tools.note_user_caption("No, wait.", "answer", is_final=True)
    assert (await confirm("veto"))["executed"] is False
    assert tools.gateway.confirmed == []

    tools.revision += 1
    tools.note_user_caption("Yes", "later", is_final=True)
    assert (await confirm("final"))["success"] is True
    assert (await confirm("again"))["executed"] is False
    assert len(tools.gateway.confirmed) == 1


async def test_correcting_an_order_cannot_approve_its_own_action(tools):
    tools.note_user_caption("Inspect the state.", "order")
    pending = await tools.execute("ask", "inspect-state", {}, tools.revision)
    tools.revision += 1
    tools.note_user_caption("Yes", "order", is_final=True)

    result = await tools.execute(
        "confirm", "confirm_action", {"approval_id": pending["approval_id"]}, tools.revision
    )
    assert result["executed"] is False
    assert tools.gateway.confirmed == []


async def test_a_repeated_confirmation_cannot_approve_a_second_pending_action(tools):
    tools.note_user_caption("Check both.", "order", is_final=True)
    first = await tools.execute("ask-a", "inspect-state", {}, tools.revision)
    second = await tools.execute("ask-b", "inspect-state", {}, tools.revision)
    tools.revision += 1
    tools.note_user_caption("Yes", "answer", is_final=True)
    args = {"approval_id": first["approval_id"]}
    assert (await tools.execute("yes", "confirm_action", args, tools.revision))["success"]
    tools.revision += 1
    tools.note_user_caption("Yes", "answer", is_final=True)
    repeated = await tools.execute("repeat", "confirm_action", args, tools.revision)
    assert repeated["executed"] is False and len(tools.gateway.confirmed) == 1
    tools.revision += 1
    tools.note_user_caption("Yes", "new-answer", is_final=True)
    approved = await tools.execute(
        "other", "confirm_action", {"approval_id": second["approval_id"]}, tools.revision,
    )
    assert approved["success"] and len(tools.gateway.confirmed) == 2
