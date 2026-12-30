"""A yes counts only as the whole answer to the question; a bare no withdraws the action."""

import asyncio
from contextlib import closing
from itertools import count
from types import SimpleNamespace

import pytest

from dodaios.brain.tool_gateway import BrainSupervisorToolGateway
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.protocols import ToolResult
from dodaios.live import tools as live_tools
from dodaios.live.state import LiveLedger
from dodaios.live.tools import LiveTools
from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
from tests.fakes.fake_subscription_session import ApprovalSubscriptionGateway


@pytest.mark.parametrize(
    "after_order",
    [
        ["No, do not send it.", "What is the weather?", "yes please"],
        ["No.", "yes"],
        # Whatever the words of a refusal are, the next yes answers another question.
        ["Um, no.", "yes please"],
        ["Oh no, please don't send that", "yes"],
        ["Rather not", "yes"],
        ["I changed my mind", "yes"],
        ["Let us leave that alone for today I think", "yes"],
        ["Lieber nein", "ja"],  # i18n-allow: spoken German
        ["Bitte schick das nicht ab", "ja"],  # i18n-allow: spoken German
        ["Ni hablar", "s\u00ed"],
        ["Ainda n\u00e3o", "sim"],
        # A refusal with a question behind it.
        ["No. What's the weather in Oslo?", "Yes please"],
        ["Not now, can you check the weather first?", "yes"],
        ["Leave it, what's the weather?", "yes"],
        ["Can we not do that?", "yes"],
        # A refusal that is only a question, and a real question back.
        ["Could you leave it?", "yes"],
        ["What does it say?", "yes"],
        ["Nein danke, wie sp\u00e4t ist es?", "ja"],  # i18n-allow: spoken German
    ],
)
async def test_a_spoken_no_drops_the_pending_action(tmp_path, after_order):
    ran = []

    class Ask:
        name = "tool-a"
        description = "a"
        risk_tier = "ask"
        is_action_tool = True
        schema = {"type": "object", "properties": {}}

        async def execute(self, args, ctx):
            ran.append(ctx.approved_by)
            return ToolResult(True, {}, None)

    bus = EventBus()
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode="ask")), ApprovalWorkflow(bus)
    )
    gateway = BrainSupervisorToolGateway.__new__(BrainSupervisorToolGateway)
    gateway._manager = SimpleNamespace(_tool_executor=executor)
    gateway._session_tools = None
    gateway._voice_tools = gateway._live_tools = lambda: {"tool-a": Ask()}
    tools = LiveTools(gateway, LiveLedger(tmp_path / "l.db"), "s", language="en", backend_model="")
    segments = count(1)

    def say(text):
        tools.note_user_caption(text, f"s{next(segments)}", is_final=True)
        tools.revision += 1

    say("Send the mail to Bob.")
    asked = await tools.execute(
        "c1", "call_tool", {"name": "tool-a", "arguments_json": "{}"}, tools.revision
    )
    assert asked["confirmation_required"]
    for text in after_order:
        say(text)
    await tools.execute(
        "c2", "confirm_action", {"approval_id": asked["approval_id"]}, tools.revision
    )
    assert ran == []


@pytest.fixture
def tools():
    with closing(LiveLedger(":memory:")) as ledger:
        gateway = ApprovalSubscriptionGateway()
        yield LiveTools(gateway, ledger, "call", language="en", backend_model="")


async def _order(tools):
    tools.note_user_caption("Inspect the state.", "order", is_final=True)
    return (await tools.execute("ask", "inspect-state", {}, tools.revision))["approval_id"]


async def _confirm(tools, approval_id, call_id="confirm"):
    result = await tools.execute(
        call_id, "confirm_action", {"approval_id": approval_id}, tools.revision
    )
    return result["success"]


async def test_a_yes_that_arrives_in_pieces_is_one_yes(tools):
    approval_id = await _order(tools)
    for text in ("Go", "Go ahead"):
        tools.revision += 1
        tools.note_user_caption(text, "answer", is_final=True)
    assert await _confirm(tools, approval_id)


@pytest.mark.parametrize("said", [
    "Schau mal nach dem Wetter in Berlin.",  # i18n-allow: spoken German
    # A no to "or do you want to change anything?" is no refusal.
    "No, send it like that.",
    "No problem.",
    # Nor is a sentence that merely holds one.
    "Stop the music",
    "Don't forget Anna",
    "Warum nicht?",  # i18n-allow: spoken German
    "Nicht schlecht",  # i18n-allow: spoken German
    "Never mind the typo",
    "What does it say?",
    "Nein, passt so, schick ab.",  # i18n-allow: spoken German
    "N\u00e3o, est\u00e1 bom, envia.",
    "No calend\u00e1rio j\u00e1 est\u00e1, envia",  # "in the calendar"
])
async def test_after_other_words_the_action_is_kept_and_asked_again(tools, said):
    approval_id = await _order(tools)
    withdrawn = []
    tools.gateway.cancel_pending = lambda *a, **kw: withdrawn.append(a)

    def say(segment, text):
        tools.revision += 1
        tools.note_user_caption(text, segment, is_final=True)

    say("other", said)
    assert withdrawn == []  # its draft in the chat stays
    say("answer", "Yes")
    refused = await tools.execute(
        "early", "confirm_action", {"approval_id": approval_id}, tools.revision
    )
    assert not refused["success"] and "confirm_action again" in refused["next_step"]
    assert not await _confirm(tools, approval_id, "the-same-yes")
    say("again", "Yes")
    assert await _confirm(tools, approval_id)


async def test_after_a_clear_no_the_model_is_sent_to_the_tool_not_to_the_question(tools):
    approval_id = await _order(tools)
    for segment, text in (("no", "No thanks"), ("answer", "Yes")):
        tools.revision += 1
        tools.note_user_caption(text, segment, is_final=True)
    refused = await tools.execute(
        "late", "confirm_action", {"approval_id": approval_id}, tools.revision
    )
    assert refused["approval_ids"] == [] and "own tool again" in refused["next_step"]


async def test_a_no_to_something_else_withdraws_nothing(tools):
    approval_id = await _order(tools)
    for segment, text in (("other", "What's the weather?"), ("answer", "No")):
        tools.revision += 1
        tools.note_user_caption(text, segment, is_final=True)
    assert approval_id in tools._pending


async def test_a_no_to_the_hang_up_question_is_not_a_no_to_the_action(tools):
    approval_id = await _order(tools)
    tools.arm_hangup("bye")
    tools.revision += 1
    tools.note_user_caption("No", "answer", is_final=True)
    assert approval_id in tools._pending


@pytest.fixture
def call(tools, monkeypatch):
    """The tools of a live session, which reports speech and turns."""
    monkeypatch.setattr(live_tools, "ANSWER_SILENCE_S", 0.05)
    monkeypatch.setattr(live_tools, "_WORDS_FOLLOW_S", 0.3)
    tools.hears_assistant = True
    return tools


def _says(tools, segment, text):
    tools.revision += 1
    tools.note_user_caption(text, segment, is_final=True)


async def test_in_a_call_a_later_turn_of_the_model_closes_the_question(call):
    """ "Are you still there?" "Yes." answers that, not the action before it."""
    approval_id = await _order(call)
    call.note_assistant_speech()  # "Shall I?"
    call.note_assistant_turn_end()
    call.note_assistant_turn_end()  # an empty turn says nothing
    assert not call._pending[approval_id].ask_again
    call.note_assistant_speech()  # "Are you still there?"
    call.note_assistant_turn_end()
    _says(call, "answer", "Yes")
    assert not await _confirm(call, approval_id)


async def test_in_a_call_what_the_model_says_after_the_yes_closes_nothing(call):
    approval_id = await _order(call)
    call.note_assistant_speech()
    call.note_assistant_turn_end()
    _says(call, "answer", "Yes")
    call.note_assistant_speech()  # "Okay, sending it now."
    call.note_assistant_turn_end()
    assert await _confirm(call, approval_id)


@pytest.mark.parametrize(("rest", "ran"), [
    ("but only tomorrow, I am in a meeting", False),
    ("yes please", True),
    ("", False),  # still speaking, or a noise: nobody knows
])
async def test_in_a_call_a_yes_waits_for_what_the_user_goes_on_to_say(call, rest, ran):
    approval_id = await _order(call)
    call.note_assistant_speech()
    call.note_assistant_turn_end()
    _says(call, "answer", "Yes")
    confirming = asyncio.create_task(_confirm(call, approval_id))
    await asyncio.sleep(0.02)
    call.note_user_speech()
    await asyncio.sleep(0.1)  # longer than the silence that settles a yes
    assert not confirming.done()
    if rest:
        _says(call, "rest", rest)
    assert await confirming is ran


async def test_in_a_call_speech_right_after_the_yes_is_newer_than_it(call, monkeypatch):
    """Both within one step of the clock that moves every 16 ms on Windows."""
    approval_id = await _order(call)
    call.note_assistant_speech()
    call.note_assistant_turn_end()
    step = live_tools.time.monotonic()
    with monkeypatch.context() as slow_clock:
        slow_clock.setattr(live_tools.time, "monotonic", lambda: step)
        _says(call, "answer", "Yes")
        call.note_user_speech()
    assert not await _confirm(call, approval_id)


@pytest.mark.parametrize("pieces", [
    ("Yes", " please"),
    ("Yes", ", please."),
    ("Yes", " send it"),
    ("Okay.", "Send it."),
    ("Ja,", "bitte"),  # i18n-allow: spoken German
    ("Ja.", "Schick sie ab."),  # i18n-allow: spoken German
    ("Sim,", "pode"),
    ("S\u00ed.", "Env\u00edalo."),
])
async def test_in_a_call_the_second_piece_of_a_yes_belongs_to_it(call, monkeypatch, pieces):
    monkeypatch.setattr(live_tools, "ANSWER_SILENCE_S", 30)
    approval_id = await _order(call)
    call.note_assistant_speech()
    call.note_assistant_turn_end()
    _says(call, "answer", pieces[0])
    confirming = asyncio.create_task(_confirm(call, approval_id))
    for _ in range(20_000):  # a hang guard, not a measured time
        if call._waiting_for_more:
            break
        await asyncio.sleep(0.001)
    monkeypatch.setattr(live_tools, "ANSWER_SILENCE_S", 0.05)
    _says(call, "rest", pieces[1])  # after the model's tool call: a segment of its own
    assert await confirming


async def test_the_second_piece_of_a_yes_approves_no_other_action(call):
    first = await _order(call)
    second = (await call.execute(
        "ask-2", "inspect-state", {"which": "other"}, call.revision))["approval_id"]
    assert second != first
    call.note_assistant_speech()
    call.note_assistant_turn_end()
    _says(call, "answer", "Yes")
    assert await _confirm(call, first)
    _says(call, "rest", "please")
    assert not await _confirm(call, second, "other")
    assert len(call.gateway.confirmed) == 1


@pytest.mark.parametrize("speaks_on", [False, True])
async def test_whoever_says_yes_and_closes_the_call_at_once_has_approved(
    call, monkeypatch, speaks_on,
):
    monkeypatch.setattr(live_tools, "ANSWER_SILENCE_S", 5)
    left = []
    monkeypatch.setattr(
        live_tools, "record_post_hangup_result", lambda _call, work: left.append(work.status))
    approval_id = await _order(call)
    call.note_assistant_speech()
    call.note_assistant_turn_end()
    _says(call, "answer", "Yes")
    confirming = asyncio.create_task(_confirm(call, approval_id))
    await asyncio.sleep(0.05)
    assert not confirming.done()
    if speaks_on:
        call.note_user_speech()
    async with asyncio.timeout(2):
        await call.close()
        assert await confirming is not speaks_on
    assert left == (["needs_approval"] if speaks_on else [])


async def test_in_a_call_a_typed_yes_is_complete_at_once(call, monkeypatch):
    monkeypatch.setattr(live_tools, "ANSWER_SILENCE_S", 30)
    approval_id = await _order(call)
    call.note_assistant_speech()
    call.note_assistant_turn_end()
    _says(call, "typed-1", "Yes")
    async with asyncio.timeout(5):
        assert await _confirm(call, approval_id)


async def test_in_a_call_a_report_of_speech_that_may_be_the_yes_itself_takes_nothing_back(call):
    """Gemini reports only that the model broke off, sometimes after the words."""
    approval_id = await _order(call)
    call.note_assistant_speech()
    call.note_assistant_turn_end()
    _says(call, "answer", "Yes")
    call.note_user_speech(certain=False)
    assert await _confirm(call, approval_id)


async def test_in_a_call_a_yes_said_before_the_question_answers_nothing(call):
    tools = call
    approval_id = await _order(tools)
    tools.revision += 1
    tools.note_user_caption("Yes", "early", is_final=True)
    assert not await _confirm(tools, approval_id, "early")
    tools.note_assistant_speech()
    assert not await _confirm(tools, approval_id, "still-the-early-yes")
    tools.revision += 1
    tools.note_user_caption("Yes", "answer", is_final=True)
    assert await _confirm(tools, approval_id, "answer")


async def test_in_a_call_only_a_new_proposal_reopens_the_question(call):
    """After a refused try the model may ask about anything; a yes to that runs nothing."""
    tools = call
    approval_id = await _order(tools)

    def turn(asked, segment, answer):
        tools.note_assistant_speech()  # ``asked`` is the model's, whatever it was
        tools.revision += 1
        tools.note_user_caption(answer, segment, is_final=True)

    turn("Shall I?", "s1", "Um, no.")
    for n in range(3):
        refused = await tools.execute(
            f"c{n}", "confirm_action", {"approval_id": approval_id}, tools.revision)
        assert not refused["success"] and "call inspect-state again" in refused["next_step"]
        turn("Shall I tell you about the weekend instead?", f"w{n}", "Yes please")
    assert not await _confirm(tools, approval_id, "weekend")
    # Proposed anew it is the same open action: no second approval or draft.
    again = await tools.execute("ask-2", "inspect-state", {}, tools.revision)
    assert again["confirmation_required"] and again["approval_id"] == approval_id
    assert not await _confirm(tools, approval_id, "an-old-yes")
    turn("Shall I?", "s9", "Yes")
    assert await _confirm(tools, approval_id, "answer")
    assert len(tools.gateway.confirmed) == 1


async def test_a_yes_the_phone_bridge_got_that_did_not_take_effect_is_asked_for_again(tools):
    asked = []
    tools.ask_approval = lambda approval_id, *_a: asked.append(approval_id)
    approval_id = await _order(tools)
    again = await tools.execute("again", "inspect-state", {}, tools.revision)
    assert again["approval_id"] == approval_id and asked == [approval_id]
    # It waits for another task on the screen, and the user goes on speaking.
    settling = asyncio.create_task(
        tools.settle_approval(approval_id, "yes", "Yes", deadline_s=5))
    await asyncio.sleep(0)
    tools.revision += 1
    assert (await settling)["result"]["status"] == "superseded"
    assert not await _confirm(tools, approval_id)
    again = await tools.execute("later", "inspect-state", {}, tools.revision)
    assert again["approval_id"] == approval_id and asked == [approval_id] * 2
    told = await tools.settle_approval(approval_id, "yes", "Yes", deadline_s=5)
    assert told["result"]["success"] and len(tools.gateway.confirmed) == 1


_DEPLOY = (
    "cd /srv/app && git fetch --all && npm ci && npm run build && rsync -a dist/ "
    "web@example.com:/var/www/new/ && ssh web@example.com 'rm -rf /var/www/old'"
)


@pytest.mark.parametrize(("tool", "args", "said"), [
    ("gmail", {"action": "delete_message", "message_id": "18f2a", "permanent": True},
     "gmail: action: delete message, message id: 18f2a, permanent: True (cannot be undone)"),
    ("google_calendar", {"action": "delete_event", "event_id": "abc"},
     "google calendar: action: delete event, event id: abc (cannot be undone)"),
    ("home_assistant", {"action": "call_service", "service": "unlock",
                        "entity_id": "lock.front_door", "data": {"from": ["a", 1]}},
     "home assistant: action: call service, service: unlock, entity id: lock.front_door, "
     "data: from: a, 1"),
    # A long command is read to its end, or said to go on.
    ("run_shell", {"command": _DEPLOY}, f"run shell: command: {_DEPLOY} (cannot be undone)"),
    ("run_shell", {"command": "echo " + "hi " * 100 + "; rm -rf /"},
     "run shell: command: echo " + "hi " * 91 + "hi"
     + " \u2026 and more, which only the app shows (cannot be undone)"),
    # What the card's own line names stays as it is.
    ("gmail", {"action": "send_message", "to": "bob@example.com", "subject": "Report"},
     "To: bob@example.com (new), Subject: Report (cannot be undone)"),
    ("run_shell", {"command": "git push --force"},
     "Run: git push --force (cannot be undone)"),
    ("inspect-state", {}, "inspect-state"),
])
def test_what_the_app_reads_out_names_the_action(tool, args, said):
    assert live_tools._action_line(tool, args, "en") == said


def test_what_the_app_reads_out_holds_no_secret():
    args = {"action": "log_in", "data": {"password": "hunter2xyz"}}
    said = live_tools._action_line("home_assistant", args, "en")
    assert "password" in said and "hunter2xyz" not in said
