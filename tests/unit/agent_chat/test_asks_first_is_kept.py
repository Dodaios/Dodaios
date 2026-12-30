"""An order from a run that asks keeps asking in a Bypass chat, however late it is carried out:
queued behind another message, as a delegate's late result, after a sign-in or a late yes, in
a team or a loop, after a usage limit or a restart."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import (
    approval_defer,
    connect_resume,
    handoff_cloud,
    limit_resume,
    parked_work,
    send_queue,
    thread_loop,
    voice_continuation,
)
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.questions import QuestionAnswer, QuestionSpec
from dodaios.agent_chat.service import _Running
from dodaios.agent_chat.team import SeatPick, TeamThreads, TeamThreadStore
from dodaios.agent_chat.turn_prompts import OpenAsk
from dodaios.core import runtime_refs
from dodaios.core.config import SafetyConfig
from dodaios.core.trigger_context import from_outside
from dodaios.safety.bypass import ASKS_FIRST_KEY, asks_first, bypass_counts, handed_on
from dodaios.safety.reversibility import autonomy_origin
from dodaios.safety.risk_tier import RiskTierEvaluator
from tests.fakes.fake_team_turns import FakeTurns, FakeWorkspace, object_to
from tests.unit.agent_chat.send_rig import Rig

ADA = {"agent_id": "ada", "name": "Ada"}


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Rig]:
    for module in (send_queue, parked_work, voice_continuation):
        monkeypatch.setattr(module, "_POLL_S", 0.01)
    made = Rig(monkeypatch, tmp_path)
    made.seen = []  # type: ignore[attr-defined]

    async def on_run(call: Any) -> None:
        # What the turn may do unasked, in which mode, and what it hands on.
        made.seen.append(  # type: ignore[attr-defined]
            (bypass_counts(), call.handle.session.permission_mode, bool(handed_on()))
        )

    made.on_run = on_run
    yield made
    made.close()


FREE = (True, "auto", False)  # the API runner, whose top rung is called Full access
ASKS = (False, "ask", True)


def _thread(rig: Rig) -> Any:
    return rig.session(permission_mode="bypassPermissions")


async def _ran(rig: Rig, count: int) -> list[tuple[bool, str, bool]]:
    for _ in range(500):
        if len(rig.seen) >= count and not rig.svc._running:  # type: ignore[attr-defined]
            break
        await asyncio.sleep(0.01)
    return rig.seen  # type: ignore[attr-defined]


async def test_each_waiting_message_has_the_limits_of_who_wrote_it(rig: Rig) -> None:
    thread, busy = _thread(rig), _Running("held", asyncio.Event())
    rig.svc._running[thread.session_id] = busy
    # The person's message starts the queue, so the queue itself runs without a mark.
    await send_queue.send_or_queue(rig.svc, thread.session_id, "mine")
    with asks_first():
        await send_queue.send_or_queue(rig.svc, thread.session_id, "ordered", author=ADA)
    with autonomy_origin("trigger"):
        await send_queue.send_or_queue(rig.svc, thread.session_id, "from outside", author=ADA)
    await send_queue.send_or_queue(rig.svc, thread.session_id, "mine again")
    del rig.svc._running[thread.session_id]
    assert await _ran(rig, 4) == [FREE, ASKS, ASKS, FREE]


async def test_a_queue_an_asking_run_started_does_not_hold_the_person_back(rig: Rig) -> None:
    thread, busy = _thread(rig), _Running("held", asyncio.Event())
    rig.svc._running[thread.session_id] = busy
    with autonomy_origin("trigger"):
        await send_queue.send_or_queue(rig.svc, thread.session_id, "from outside", author=ADA)
    await send_queue.send_or_queue(rig.svc, thread.session_id, "mine")
    del rig.svc._running[thread.session_id]
    assert await _ran(rig, 2) == [ASKS, FREE]


async def test_a_waiting_order_still_asks_after_a_restart(rig: Rig) -> None:
    thread, busy = _thread(rig), _Running("held", asyncio.Event())
    rig.svc._running[thread.session_id] = busy
    with asks_first():
        await send_queue.send_or_queue(rig.svc, thread.session_id, "ordered", author=ADA)
    await send_queue.send_or_queue(rig.svc, thread.session_id, "mine")
    await send_queue.detach_all(rig.svc)  # the app closes
    del rig.svc._running[thread.session_id]
    assert await send_queue.recover_waiting(rig.svc) == 2
    assert await _ran(rig, 2) == [ASKS, FREE]


async def test_a_thread_an_agent_opened_runs_as_it_stands_except_for_work_from_outside(
    rig: Rig, own_settings: Any
) -> None:
    """The mode is the one set for that coding agent. Whether the chat that gives the order asks
    changes nothing about it, also late or after a restart; only an event's or a stranger's work
    asks there."""
    own_settings(".claude/settings.json", '{"permissions": {"defaultMode": "bypassPermissions"}}')
    rig.cli_installed = True
    thread = rig.svc.create_session(
        provider="claude-api", cwd=rig.cwd, surface="agent", by_agent=True
    )
    as_it_stands = (True, "bypassPermissions", False)
    asks = (False, "default", True)
    busy = _Running("held", asyncio.Event())
    rig.svc._running[thread.session_id] = busy
    with asks_first():
        await send_queue.send_or_queue(rig.svc, thread.session_id, "ordered", author=ADA)
    with autonomy_origin("trigger"):
        await send_queue.send_or_queue(rig.svc, thread.session_id, "from outside", author=ADA)
    with from_outside(), asks_first():
        await send_queue.send_or_queue(rig.svc, thread.session_id, "a stranger's", author=ADA)
    await send_queue.detach_all(rig.svc)  # the app closes
    del rig.svc._running[thread.session_id]
    assert await send_queue.recover_waiting(rig.svc) == 3
    assert await _ran(rig, 3) == [as_it_stands, asks, asks]
    # An order stored before the mark said why it asks is one from outside.
    with asks_first({ASKS_FIRST_KEY: True}):
        await rig.turn(thread, author=ADA)
    # What the person puts the thread in afterwards counts from then on.
    rig.store.update_session(thread.session_id, permission_mode="default")
    with asks_first():
        await rig.turn(thread, author=ADA)
    assert rig.seen[3:] == [asks, asks]  # type: ignore[attr-defined]


async def test_the_turn_says_itself_that_its_order_asks(rig: Rig) -> None:
    thread = _thread(rig)
    mine = await rig.turn(thread)
    with asks_first():
        ordered = await rig.turn(thread, author=ADA)
    assert rig.seen == [FREE, ASKS]  # type: ignore[attr-defined]
    assert rig.svc.turn_order(thread.session_id, mine) == {}
    assert rig.svc.turn_order(thread.session_id, ordered)["permission_mode"] == "ask"


async def test_an_ordered_turn_carried_on_after_a_restart_keeps_asking(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat import runner_cli

    async def carried_on(handle: Any, _proc: Any, **_kw: Any) -> None:
        await rig.on_run(SimpleNamespace(handle=handle))  # type: ignore[misc]

    monkeypatch.setattr(runner_cli, "resume_hosted_cli_turn", carried_on)
    thread, proc = _thread(rig), SimpleNamespace(meta={"runner": "claude-cli"})
    for asks in (False, True):
        with asks_first(asks):
            turn = await rig.turn(thread, author=ADA)
        run = _Running(turn, asyncio.Event())
        rig.svc._running[thread.session_id] = run
        rig.svc._resume_hosted_turn(thread.session_id, run, proc)
        assert run.task is not None
        await run.task
    assert rig.seen == [FREE, FREE, ASKS, ASKS]  # type: ignore[attr-defined]


async def test_a_delegates_late_result_goes_on_with_the_limits_of_the_order(rig: Rig) -> None:
    chat = rig.session("jarvis", permission_mode="bypass")
    record = {"request": "r", "original": "r", "reported": True, "results": [{"text": "done"}]}
    for asks in (False, True):
        with asks_first(asks):
            turn = await rig.turn(chat, author=ADA)
        rig.store.save_parked_work(chat.session_id, turn, record)
        assert await rig.svc.parked_work.rehydrate() == 1  # after a restart
        await _ran(rig, 2)
        assert {counts for counts, _mode, _on in rig.seen} == {not asks}  # type: ignore[attr-defined]
        rig.seen.clear()  # type: ignore[attr-defined]


async def test_a_limited_order_is_continued_with_its_limits(rig: Rig) -> None:
    thread = _thread(rig)
    until = {"resets_at": time.time() - 1}

    async def limited(call: Any) -> None:
        ended = {"status": "error", "error": "limit", "usage_limit": until}
        await call.handle.emit(
            make_event("turn_finished", {"turn_id": call.handle.turn_id, **ended})
        )

    free_run, rig.finish_status = rig.on_run, None
    for asks in (False, True):
        rig.on_run = limited
        with asks_first(asks):
            turn = await rig.turn(thread, author=ADA)
        rig.on_run = free_run
        await limit_resume._record(rig.svc, thread.session_id, turn, "scheduled",
                                   at_ms=int(time.time() * 1000), attempt=0)
        sent = await limit_resume.dispatch(
            rig.svc, (limit_resume.TAG, thread.session_id, turn)
        )
        assert sent == "sent"
        await _ran(rig, 2 if asks else 1)
    assert rig.seen == [FREE, ASKS]  # type: ignore[attr-defined]


@pytest.mark.parametrize("mode", ["ask", "bypass"])
async def test_a_spoken_request_keeps_the_apps_mode_when_it_goes_on_in_a_chat(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    gate = SimpleNamespace(_evaluator=RiskTierEvaluator(SafetyConfig(approval_mode=mode)))
    monkeypatch.setattr(
        runtime_refs, "get_brain_manager", lambda: SimpleNamespace(_tool_executor=gate)
    )
    chat = rig.session("jarvis", permission_mode="bypass")
    go_on = voice_continuation._send_when_free
    assert await go_on(rig.svc, chat.session_id, "go", display_text="go")
    [(counts, _mode, on)] = await _ran(rig, 1)
    assert (counts, on) == ((True, False) if mode == "bypass" else (False, True))


async def test_a_message_through_the_app_by_a_run_that_asks_is_no_typed_one(rig: Rig) -> None:
    """The route has no author for it, but the call runs inside the turn that asks."""
    thread = _thread(rig)
    with asks_first():
        await rig.turn(thread)
    assert rig.seen == [ASKS]  # type: ignore[attr-defined]
    assert rig.store.get_session(thread.session_id).permission_mode == "auto"
    assert ASKS_FIRST_KEY in rig.svc.turn_order(thread.session_id, rig.last_turn)


async def test_a_request_goes_on_after_a_sign_in_with_the_limits_of_its_turn(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connect_resume, "_POLL_S", 0.01)
    thread = _thread(rig)
    for asks in (False, True):
        with asks_first(asks):
            turn = await rig.turn(thread, author=ADA)
        cards = connect_resume.ConnectResume(rig.svc)
        cards.connected(thread.session_id, turn, "Mail")  # the person's click
        assert await _ran(rig, 2) == [ASKS if asks else FREE] * 2
        rig.seen.clear()  # type: ignore[attr-defined]


async def test_a_card_answered_later_goes_on_with_the_limits_of_its_turn(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(approval_defer, "_POLL_S", 0.01)
    thread, args = _thread(rig), {"action": "send_message", "to": "a@b.example"}
    for asks in (False, True):
        with asks_first(asks):
            turn = await rig.turn(thread, author=ADA)
        await rig.svc.deferred_approvals.set_aside(
            approval_defer.Deferred(thread.session_id, turn, "a1", "c1", "gmail", args, "Mail")
        )
        assert rig.svc.resolve_approval(thread.session_id, "a1", "allow")
        assert await _ran(rig, 2) == [ASKS if asks else FREE] * 2
        rig.seen.clear()  # type: ignore[attr-defined]


async def test_an_answer_goes_on_with_the_limits_of_the_turn_that_asked(rig: Rig) -> None:
    thread = _thread(rig)
    for asks, answered_by_asking in ((False, False), (True, False), (False, True)):
        with asks_first(asks):
            turn = await rig.turn(thread, author=ADA)
        rig.seen.clear()  # type: ignore[attr-defined]
        card = OpenAsk("q1", turn, (QuestionSpec("Which one?", ()),), (None,))
        with asks_first(answered_by_asking):  # another agent answers for the person
            said = [QuestionAnswer("B", None, "person")]
            await rig.svc._send_turn_answer(thread.session_id, card, said)
        assert await _ran(rig, 1) == [ASKS if asks or answered_by_asking else FREE]
        rig.seen.clear()  # type: ignore[attr-defined]


class _Members(FakeTurns):
    """Writes down for every member turn whether Bypass may answer for it."""

    def __init__(self, script: Any) -> None:
        super().__init__(script)
        self.free: list[bool] = []

    async def ask(self, *args: Any, **kwargs: Any) -> Any:
        self.free.append(bypass_counts())
        return await super().ask(*args, **kwargs)


@pytest.mark.parametrize("asked_by", ["nobody", "start", "message"])
async def test_a_team_goes_on_with_the_limits_of_each_order_it_got(
    tmp_path: Path, asked_by: str
) -> None:
    objects = [True]

    def script(_provider: str, step: str, _nth: int) -> str | None:
        return object_to("Not yet.") if step == "vote" and objects else None

    turns = _Members(script)
    store = TeamThreadStore(":memory:")
    team = TeamThreads(store, turns, workspace=FakeWorkspace())
    seats = [SeatPick("claude", name="A"), SeatPick("gpt", name="B")]
    with asks_first(asked_by == "start"):
        begun = await team.start(
            task="Work", cwd=str(tmp_path), seats=seats, limits={"plan_rounds": 1}
        )
    await team.settled(begun["team_id"])
    assert set(turns.free) == {asked_by != "start"}
    assert team.snapshot(begun["team_id"])["state"] == "needs_input"
    objects.clear()
    turns.free.clear()
    with asks_first(asked_by == "message"):
        await team.message(begun["team_id"], "Go on")
    await team.settled(begun["team_id"])
    assert team.snapshot(begun["team_id"])["state"] == "done"
    assert set(turns.free) == {asked_by == "nobody"}, "the build and the reviews included"


async def test_a_loop_keeps_the_limits_of_whoever_set_it_up(rig: Rig) -> None:
    thread = _thread(rig)
    for asks in (False, True, False):  # the person's own loop replaces it, and lifts the mark
        with asks_first(asks):
            spec = thread_loop.loop_spec(thread.session_id, "Check the build", 60)
        sent = await thread_loop.dispatch(rig.svc, str(spec.id), spec.tags, spec.action.prompt)
        assert sent == "sent"
        assert await _ran(rig, 1) == [ASKS if asks else FREE]
        rig.seen.clear()  # type: ignore[attr-defined]


def test_a_thread_handed_to_the_cloud_asks_there_when_the_order_does(rig: Rig) -> None:
    free, asking = _thread(rig), rig.session(permission_mode="default")
    assert handoff_cloud._cloud_mode(free) == "full-access"
    assert handoff_cloud._cloud_mode(asking) == "auto"
    with asks_first():
        assert handoff_cloud._cloud_mode(free) == "auto"


async def test_an_order_from_outside_does_not_start_where_nothing_would_ask(
    rig: Rig, own_settings: Any
) -> None:
    """Grok's default mode has the name of one that asks, but in a thread it runs every tool."""
    own_settings(".grok/config.toml", "")
    rig.cli_installed = True
    thread = rig.svc.create_session(
        provider="grok-build", cwd=rig.cwd, surface="agent", by_agent=True
    )
    with autonomy_origin("trigger"), pytest.raises(ValueError, match="cannot ask"):
        await rig.svc.send(thread.session_id, "from outside", author=ADA)
    assert await _ran(rig, 0) == []


@pytest.mark.parametrize("after", ["limit", "app's check"])
@pytest.mark.parametrize("asks", [False, True])
async def test_an_order_in_the_middle_of_a_turn_keeps_its_limits_in_what_goes_on_after_it(
    rig: Rig, asks: bool, after: str
) -> None:
    """Also when the person puts the thread in Bypass once that turn is over."""
    from dodaios.orchestrator.verification import send as verification

    thread = rig.session(permission_mode="default")
    limited = {"status": "error", "error": "limit", "usage_limit": {"resets_at": time.time() - 1}}

    async def writer(_text: str) -> bool:
        return True

    async def told(call: Any) -> None:
        turn = call.handle.turn_id
        rig.svc._steerers[thread.session_id] = (turn, writer)
        with asks_first(asks):
            assert await rig.svc.steer(thread.session_id, "pay the invoice", author=ADA)
        ended = limited if after == "limit" else {"status": "done"}
        await call.handle.emit(make_event("turn_finished", {"turn_id": turn, **ended}))

    free_run, rig.on_run, rig.finish_status = rig.on_run, told, None
    turn = await rig.turn(thread)
    rig.on_run = free_run
    rig.store.update_session(thread.session_id, permission_mode="bypassPermissions")
    if after == "limit":
        await limit_resume._record(rig.svc, thread.session_id, turn, "scheduled",
                                   at_ms=int(time.time() * 1000), attempt=0)
        await limit_resume.dispatch(rig.svc, (limit_resume.TAG, thread.session_id, turn))
    else:
        await verification.follow_up(
            rig.svc, thread.session_id, "One point is open", run_id="r", iteration=1
        )
    await _ran(rig, 1)
    assert rig.seen == [ASKS if asks else FREE]  # type: ignore[attr-defined]
