"""A created agent's chat queues its person's message instead of refusing it."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from dodaios.agent_chat import send_queue
from dodaios.agent_chat.send_queue import MAX_QUEUED, QueueFull, send_or_queue
from dodaios.agent_chat.service import SessionBusy


class BusyChat:
    """Just enough of the chat service: one running flag per session."""

    def __init__(self, surface: str = "society") -> None:
        self.surface = surface
        self.busy: set[str] = set()
        #: Idle chats whose agent is busy elsewhere: ``send`` still refuses.
        self.refusing: set[str] = set()
        self.sent: list[tuple[str, str]] = []
        self.notices: list[tuple[str, dict]] = []
        self.fail_next = False
        self.store = SimpleNamespace(
            get_session=lambda sid: SimpleNamespace(session_id=sid, surface=self.surface),
            queue_notice_events=lambda sid: [
                {"kind": "notice", "payload": payload} for s, payload in self.notices if s == sid
            ],
        )

    def is_running(self, session_id: str) -> bool:
        return session_id in self.busy

    async def send(self, session_id, text, attachments=None, *, tool_choices=None) -> str:
        if session_id in self.busy or session_id in self.refusing:
            raise SessionBusy(session_id)
        if self.fail_next:
            self.fail_next = False
            raise ValueError("the runner refused it")
        self.sent.append((session_id, text))
        return f"turn-{len(self.sent)}"

    async def post_notice(self, session_id: str, payload: dict) -> None:
        self.notices.append((session_id, dict(payload)))


@pytest.fixture(autouse=True)
def fast_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(send_queue, "_POLL_S", 0.01)


async def _until(predicate, limit_s: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + limit_s
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.01)


async def test_a_free_chat_sends_at_once():
    chat = BusyChat()
    turn_id, queue_id = await send_or_queue(chat, "society:scout", "hello")
    assert (turn_id, queue_id) == ("turn-1", "")
    assert chat.notices == []


async def test_an_order_already_being_delivered_cannot_be_steered_a_second_time():
    chat = BusyChat("agent")
    started, release = asyncio.Event(), asyncio.Event()

    async def deliver() -> str:
        chat.busy.add("t1")
        started.set()
        await release.wait()
        return "t2"

    chat.steer = lambda *_a, **_kw: pytest.fail("the runner already received the order")
    queue_id = await send_queue.enqueue_delivery(chat, "t1", "task", deliver=deliver)
    await asyncio.wait_for(started.wait(), timeout=2)
    try:
        assert not await send_queue.steer_waiting(chat, "t1", queue_id)
        assert not await send_queue.send_waiting_now(chat, "t1", queue_id)
        assert not await send_queue.edit_waiting(chat, "t1", queue_id, "stale")
        assert not await send_queue.discard(chat, "t1", queue_id)
    finally:
        release.set()
    await _until(lambda: len(chat.notices) == 2)
    assert chat.notices[-1][1]["turn_id"] == "t2"


async def test_declined_steer_keeps_the_order_if_the_turn_ends_while_steering():
    chat = BusyChat("agent")
    chat.busy.add("t1")
    _, queue_id = await send_or_queue(chat, "t1", "the task")

    async def decline(*_args):
        chat.busy.clear()
        # A poll while the steer request is outstanding must keep the queue alive.
        await asyncio.sleep(send_queue._POLL_S * 4)
        assert send_queue.queue_state(chat, "t1")["items"] == []
        return False

    chat.steer = decline
    assert not await send_queue.steer_waiting(chat, "t1", queue_id)
    await _until(lambda: chat.sent)
    assert chat.sent == [("t1", "the task")]


async def test_a_busy_agent_chat_queues_and_runs_the_message_next():
    chat = BusyChat()
    chat.busy.add("society:scout")
    turn_id, queue_id = await send_or_queue(chat, "society:scout", "and also this")
    assert turn_id == "" and queue_id
    assert chat.notices[0][1] == {
        "kind": "message_queued",
        "queue_id": queue_id,
        "text": "and also this",
    }
    await asyncio.sleep(0.05)
    assert chat.sent == []  # still waiting for the running turn
    chat.busy.clear()
    await _until(lambda: chat.sent)
    assert chat.sent == [("society:scout", "and also this")]
    await _until(lambda: len(chat.notices) == 2)
    assert chat.notices[1][1] == {
        "kind": "message_dequeued",
        "queue_id": queue_id,
        "status": "sent",
        "turn_id": "turn-1",
    }


async def test_a_waiting_message_keeps_who_wrote_it():
    chat = BusyChat()
    authors: list[dict | None] = []

    async def send(session_id, _text, _attachments=None, *, tool_choices=None, author=None) -> str:
        if chat.is_running(session_id):
            raise SessionBusy(session_id)
        authors.append(author)
        return "turn-1"

    chat.send = send
    jarvis = {"agent_id": "jarvis", "name": "Dodaios"}
    await send_or_queue(chat, "society:scout", "at once", author=jarvis)
    chat.busy.add("society:scout")
    await send_or_queue(chat, "society:scout", "later", author=jarvis)
    await send_or_queue(chat, "society:scout", "the person's")
    chat.busy.clear()
    await _until(lambda: len(authors) == 3)
    assert authors == [jarvis, jarvis, None]


async def test_waiting_messages_keep_their_order():
    chat = BusyChat()
    chat.busy.add("society:scout")
    for text in ("one", "two", "three"):
        await send_or_queue(chat, "society:scout", text)
    chat.busy.clear()

    async def finish_each_turn():
        # Every started turn holds the seat briefly, like a real one.
        while len(chat.sent) < 3:
            seen = len(chat.sent)
            await _until(lambda seen=seen: len(chat.sent) > seen)
            chat.busy.add("society:scout")
            await asyncio.sleep(0.03)
            chat.busy.clear()

    await asyncio.wait_for(finish_each_turn(), timeout=3)
    assert [text for _, text in chat.sent] == ["one", "two", "three"]


async def test_a_new_message_never_overtakes_waiting_ones():
    chat = BusyChat()
    chat.busy.add("society:scout")
    await send_or_queue(chat, "society:scout", "first")
    chat.busy.clear()
    # The seat is free now, but "first" still waits in the queue.
    turn_id, queue_id = await send_or_queue(chat, "society:scout", "second")
    assert turn_id == "" and queue_id
    await _until(lambda: len(chat.sent) == 2)
    assert [text for _, text in chat.sent] == ["first", "second"]


async def test_other_chats_still_refuse_while_busy():
    for surface, session_id in (
        ("society", "society:scout:routine:t1:r1"),
        ("society", "society:scout:with:jarvis"),
    ):
        chat = BusyChat(surface)
        chat.busy.add(session_id)
        with pytest.raises(SessionBusy):
            await send_or_queue(chat, session_id, "hello")


async def test_the_queue_is_bounded():
    chat = BusyChat()
    chat.busy.add("society:scout")
    for index in range(MAX_QUEUED):
        await send_or_queue(chat, "society:scout", f"message {index}")
    with pytest.raises(QueueFull):
        await send_or_queue(chat, "society:scout", "one too many")


async def test_a_message_that_fails_to_start_is_reported_and_the_next_runs():
    chat = BusyChat()
    chat.busy.add("society:scout")
    first = (await send_or_queue(chat, "society:scout", "broken"))[1]
    await send_or_queue(chat, "society:scout", "fine")
    chat.fail_next = True
    chat.busy.clear()
    await _until(lambda: chat.sent)
    assert chat.sent == [("society:scout", "fine")]
    failed = [p for _, p in chat.notices if p.get("status") == "failed"]
    assert failed and failed[0]["queue_id"] == first
    # The runner's own error text never reaches the chat (AP-34).
    assert "refused" not in failed[0]["text"]


async def test_a_message_behind_a_long_running_turn_still_runs():
    # A turn may run for many minutes; the message behind it waits for that
    # turn, not for a fixed idle timer.
    chat = BusyChat()
    chat.busy.add("society:scout")
    queue_id = (await send_or_queue(chat, "society:scout", "after the setup"))[1]
    await asyncio.sleep(0.15)
    assert not any(p.get("status") == "failed" for _, p in chat.notices)
    chat.busy.clear()
    await _until(lambda: chat.sent)
    assert chat.sent == [("society:scout", "after the setup")]
    assert any(
        p
        == {"kind": "message_dequeued", "queue_id": queue_id, "status": "sent", "turn_id": "turn-1"}
        for _, p in chat.notices
    )


async def test_waiting_for_a_credential_does_not_expire_accepted_messages():
    chat = BusyChat()
    chat.busy.add("society:scout")
    queue_id = (await send_or_queue(chat, "society:scout", "after the credential"))[1]
    await asyncio.sleep(0.08)
    assert chat.sent == []
    assert not any(p.get("status") == "failed" for _, p in chat.notices)
    chat.busy.clear()
    await _until(
        lambda: any(
            p.get("queue_id") == queue_id and p.get("status") == "sent" for _, p in chat.notices
        )
    )


@pytest.mark.parametrize(
    "surface, session_id", [("jarvis", "chat-1"), ("society", "society:jarvis")]
)
async def test_lead_chat_queues_without_calling_send_on_the_running_goal(surface, session_id):
    class SteeringChat(BusyChat):
        async def send(self, sid, text, attachments=None, *, tool_choices=None):
            assert not self.is_running(sid), "A followup must not cancel a live goal"
            return await super().send(sid, text, attachments, tool_choices=tool_choices)

    chat = SteeringChat(surface)
    chat.busy.add(session_id)
    _, queue_id = await send_or_queue(chat, session_id, "followup")
    assert queue_id and not chat.sent
    chat.busy.clear()
    await _until(lambda: chat.sent)
    assert chat.sent == [(session_id, "followup")]


async def test_followups_do_not_overtake_a_first_send_during_async_setup():
    started, release = asyncio.Event(), asyncio.Event()

    class PreparingChat(BusyChat):
        async def send(self, sid, text, attachments=None, *, tool_choices=None):
            if text == "first":
                started.set()
                await release.wait()
                raise SessionBusy(sid)  # A teammate temporarily owns the shared seat.
            return await super().send(sid, text, attachments, tool_choices=tool_choices)

    chat = PreparingChat()
    first = asyncio.create_task(send_or_queue(chat, "society:scout", "first"))
    await started.wait()
    await send_or_queue(chat, "society:scout", "second")
    await send_or_queue(chat, "society:scout", "third")
    await asyncio.sleep(0.04)
    assert chat.sent == []
    release.set()
    await first
    # Replace the setup-only barrier with a free seat after all admissions.
    chat.send = BusyChat.send.__get__(chat)
    await _until(lambda: len(chat.sent) == 3)
    assert [text for _, text in chat.sent] == ["first", "second", "third"]


async def test_queued_messages_keep_attachments_and_their_own_timezone():
    from dodaios.tasks.context import client_timezone

    delivered = []

    class ContextChat(BusyChat):
        async def send(self, sid, text, attachments=None, *, tool_choices=None):
            turn = await super().send(sid, text, attachments, tool_choices=tool_choices)
            delivered.append((attachments, tool_choices, client_timezone.get()))
            return turn

    chat = ContextChat()
    chat.busy.add("society:scout")
    for timezone in ("Europe/Berlin", "America/New_York"):
        token = client_timezone.set(timezone)
        try:
            await send_or_queue(
                chat, "society:scout", timezone, [{"name": timezone}], tool_choices=[timezone]
            )
        finally:
            client_timezone.reset(token)
    chat.busy.clear()
    await _until(lambda: len(delivered) == 2)
    assert delivered == [
        ([{"name": zone}], [zone], zone) for zone in ("Europe/Berlin", "America/New_York")
    ]


async def test_opening_the_chat_closes_waiting_notices_a_restart_orphaned():
    chat = BusyChat()
    chat.notices.append(
        ("society:scout", {"kind": "message_queued", "queue_id": "old", "text": "lost"})
    )
    chat.notices.append(
        ("society:scout", {"kind": "message_queued", "queue_id": "done", "text": "ok"})
    )
    chat.notices.append(
        ("society:scout", {"kind": "message_dequeued", "queue_id": "done", "status": "sent"})
    )
    assert await send_queue.close_orphans(chat, "society:scout") == 1
    closed = chat.notices[-1][1]
    assert closed["queue_id"] == "old" and closed["status"] == "failed"
    assert await send_queue.close_orphans(chat, "society:scout") == 0


async def test_orphan_recovery_keeps_a_message_admitted_during_history_read(monkeypatch):
    chat = BusyChat(surface="jarvis")
    chat.busy.add("main-chat")
    original_read = chat.store.queue_notice_events
    admitted = []
    loop = asyncio.get_running_loop()

    def read_with_admission(sid):
        if not admitted:
            admitted.append(
                asyncio.run_coroutine_threadsafe(
                    send_or_queue(chat, sid, "arrived during recovery"),
                    loop,
                ).result(timeout=2)
            )
        return original_read(sid)

    monkeypatch.setattr(chat.store, "queue_notice_events", read_with_admission)
    assert await send_queue.close_orphans(chat, "main-chat") == 0
    assert len(admitted) == 1 and admitted[0][1]
    assert not any(payload.get("kind") == "message_dequeued" for _, payload in chat.notices)
    chat._society_send_queues["main-chat"].drain.cancel()


async def test_orphan_recovery_does_not_fail_a_message_sent_during_history_read(monkeypatch):
    chat = BusyChat(surface="jarvis")
    chat.busy.add("main-chat")
    original_read = chat.store.queue_notice_events
    loop = asyncio.get_running_loop()
    reads = []

    async def finish_message():
        chat.busy.clear()
        await _until(lambda: bool(chat.sent))
        await _until(lambda: any(payload.get("status") == "sent" for _, payload in chat.notices))

    def read_while_message_completes(sid):
        reads.append(sid)
        if len(reads) == 1:
            asyncio.run_coroutine_threadsafe(
                send_or_queue(chat, sid, "arrived and finished during recovery"),
                loop,
            ).result(timeout=2)
            stale_snapshot = original_read(sid)
            asyncio.run_coroutine_threadsafe(finish_message(), loop).result(timeout=2)
            return stale_snapshot
        return original_read(sid)

    monkeypatch.setattr(chat.store, "queue_notice_events", read_while_message_completes)
    assert await send_queue.close_orphans(chat, "main-chat") == 0
    assert len(reads) == 2
    assert chat.sent == [("main-chat", "arrived and finished during recovery")]
    assert [
        payload.get("status")
        for _, payload in chat.notices
        if payload.get("kind") == "message_dequeued"
    ] == ["sent"]


async def test_orphan_recovery_retries_at_most_once_during_continuous_admissions(monkeypatch):
    chat = BusyChat(surface="jarvis")
    chat.notices.append(
        ("main-chat", {"kind": "message_queued", "queue_id": "old", "text": "lost"}),
    )
    original_read = chat.store.queue_notice_events
    reads = []

    def unstable_read(sid):
        reads.append(sid)
        chat._society_send_generation = getattr(chat, "_society_send_generation", 0) + 1
        return original_read(sid)

    monkeypatch.setattr(chat.store, "queue_notice_events", unstable_read)
    assert await send_queue.close_orphans(chat, "main-chat") == 0
    assert len(reads) == 2
    assert not any(payload.get("kind") == "message_dequeued" for _, payload in chat.notices)


async def test_concurrent_reopens_publish_one_orphan_receipt(monkeypatch):
    chat = BusyChat(surface="jarvis")
    chat.notices.append(
        ("main-chat", {"kind": "message_queued", "queue_id": "old", "text": "lost"}),
    )
    original_post = chat.post_notice

    async def slow_post(sid, payload):
        await asyncio.sleep(0.01)
        await original_post(sid, payload)

    monkeypatch.setattr(chat, "post_notice", slow_post)
    results = await asyncio.gather(
        send_queue.close_orphans(chat, "main-chat"),
        send_queue.close_orphans(chat, "main-chat"),
    )
    assert sum(results) == 1
    assert sum(payload.get("kind") == "message_dequeued" for _, payload in chat.notices) == 1


async def test_a_coding_thread_queues_and_stop_pauses_the_queue():
    chat = BusyChat(surface="agent")
    chat.busy.add("t1")
    _, queue_id = await send_or_queue(chat, "t1", "next job")
    assert queue_id
    assert send_queue.queue_state(chat, "t1") == {
        "paused": False,
        "items": [{"queue_id": queue_id, "text": "next job"}],
    }
    send_queue.pause(chat, "t1")
    chat.busy.clear()
    await asyncio.sleep(0.05)
    assert chat.sent == []  # Stop: the halted agent does not start the next job
    send_queue.resume(chat, "t1")
    await _until(lambda: chat.sent)
    assert chat.sent == [("t1", "next job")]


async def test_a_queued_message_can_be_taken_back():
    chat = BusyChat(surface="agent")
    chat.busy.add("t1")
    _, queue_id = await send_or_queue(chat, "t1", "never mind")
    assert await send_queue.discard(chat, "t1", queue_id)
    assert chat.notices[-1][1]["status"] == "removed"
    chat.busy.clear()
    await asyncio.sleep(0.05)
    assert chat.sent == []


async def test_try_steer_goes_to_the_running_cli_with_text_and_files_but_no_tool_picks():
    chat = BusyChat(surface="agent")
    chat.busy.add("t1")
    steered: list[tuple[str, list | None]] = []

    async def steer(session_id: str, text: str, attachments: list | None = None) -> bool:
        steered.append((text, attachments))
        # Whether the running CLI reads files mid-turn is the service's call.
        return not attachments or attachments[0]["name"] != "refused.png"

    chat.steer = steer
    picture = [{"name": "a.png"}]
    assert await send_queue.try_steer(chat, "t1", "go left")
    assert await send_queue.try_steer(chat, "t1", "look", picture)
    assert await send_queue.try_steer(chat, "t1", "", picture)  # a picture alone
    assert not await send_queue.try_steer(chat, "t1", "pic", [{"name": "refused.png"}])
    assert not await send_queue.try_steer(chat, "t1", "with a tool", tool_choices=["x"])
    assert not await send_queue.try_steer(chat, "t1", "  ")
    assert [text for text, _ in steered] == ["go left", "look", "", "pic"]
    assert steered[0][1] is None and steered[1][1] == picture
    chat.surface = "society"
    assert not await send_queue.try_steer(chat, "t1", "go right")


async def test_an_explicit_send_now_steers_ahead_of_waiting_messages():
    chat = BusyChat(surface="agent")
    chat.busy.add("t1")
    steered: list[str] = []

    async def steer(session_id: str, text: str, attachments: list | None = None) -> bool:
        steered.append(text)
        return True

    chat.steer = steer
    _, queue_id = await send_or_queue(chat, "t1", "after this job")
    assert queue_id
    # An automatic steer keeps the waiting message's place ...
    assert not await send_queue.try_steer(chat, "t1", "auto")
    # ... the person's "send it now" goes into the running turn anyway.
    assert await send_queue.try_steer(chat, "t1", "now", overtake=True)
    assert steered == ["now"]
    assert send_queue.queue_state(chat, "t1")["items"][0]["queue_id"] == queue_id
    chat.busy.clear()
    assert not await send_queue.try_steer(chat, "t1", "idle", overtake=True)


async def test_a_waiting_message_can_go_into_the_running_turn_now():
    chat = BusyChat(surface="agent")
    chat.busy.add("t1")
    refuse = {"value": False}
    steered: list[tuple[str, list | None]] = []

    async def steer(session_id: str, text: str, attachments: list | None = None) -> bool:
        if refuse["value"]:
            return False
        steered.append((text, attachments))
        return True

    chat.steer = steer
    _, first = await send_or_queue(chat, "t1", "first")
    _, second = await send_or_queue(chat, "t1", "second", [{"name": "a.png"}])
    _, picked = await send_or_queue(chat, "t1", "with a tool", tool_choices=["x"])
    refuse["value"] = True
    assert not await send_queue.steer_waiting(chat, "t1", second)
    assert [i["queue_id"] for i in send_queue.queue_state(chat, "t1")["items"]] == [
        first,
        second,
        picked,
    ]
    refuse["value"] = False
    assert not await send_queue.steer_waiting(chat, "t1", picked)  # tool picks need a new turn
    assert not await send_queue.steer_waiting(chat, "t1", "gone")
    assert await send_queue.steer_waiting(chat, "t1", second)
    assert steered == [("second", [{"name": "a.png"}])]
    assert chat.notices[-1][1] == {
        "kind": "message_dequeued",
        "queue_id": second,
        "status": "steered",
    }
    assert [i["queue_id"] for i in send_queue.queue_state(chat, "t1")["items"]] == [first, picked]
    chat.busy.clear()
    assert not await send_queue.steer_waiting(chat, "t1", first)  # the turn ended: it runs next
    await _until(lambda: chat.sent)
    assert chat.sent[0] == ("t1", "first")


async def test_send_now_stops_a_turn_that_cannot_take_it_and_starts_the_message_next():
    chat = BusyChat(surface="agent")
    chat.busy.add("t1")
    cancelled: list[str] = []

    async def cancel(session_id: str) -> bool:
        cancelled.append(session_id)
        chat.busy.discard(session_id)
        return True

    chat.cancel = cancel  # no ``steer``: this agent cannot take a message mid-turn
    _, first = await send_or_queue(chat, "t1", "first")
    _, second = await send_or_queue(chat, "t1", "second")
    send_queue.pause(chat, "t1")  # Stop pressed earlier: send-now releases the queue
    assert await send_queue.send_waiting_now(chat, "t1", "gone") == ""
    assert await send_queue.send_waiting_now(chat, "t1", second) == "next"
    assert cancelled == ["t1"]
    await _until(lambda: chat.sent)
    assert chat.sent[0] == ("t1", "second")  # ahead of the message that waited longer
    await _until(lambda: len(chat.sent) == 2)
    assert chat.sent[1] == ("t1", "first")
    assert not send_queue.queue_state(chat, "t1")["paused"]


async def test_send_now_starts_on_release_even_while_the_old_checkpoint_is_pending(
    monkeypatch, tmp_path
):
    from tests.unit.agent_chat.send_rig import Rig

    rig = Rig(monkeypatch, tmp_path)
    sid = rig.session().session_id
    ready = asyncio.Event()
    started = asyncio.Event()
    release = asyncio.Event()

    async def run(call):
        if call.prompt == "first":
            ready.set()
            await call.handle.cancel.wait()
        else:
            started.set()

    async def checkpoint(state, cwd):
        if state.run.cancel.is_set():
            await release.wait()

    rig.on_run = run
    monkeypatch.setattr(rig.svc, "_capture_turn_checkpoint", checkpoint)
    monkeypatch.setattr(send_queue, "_POLL_S", 60)
    try:
        await rig.svc.send(sid, "first")
        await asyncio.wait_for(ready.wait(), 2)
        _, qid = await send_or_queue(rig.svc, sid, "second")
        drain = rig.svc._society_send_queues[sid].drain
        sending = asyncio.create_task(send_queue.send_waiting_now(rig.svc, sid, qid))
        try:
            await asyncio.wait_for(started.wait(), 2)
        finally:
            release.set()
            assert await sending == "next"
            await asyncio.wait_for(drain, 2)
            await rig.svc.wait_turn(sid)
        assert [call["prompt"] for call in rig.calls] == ["first", "second"]
    finally:
        rig.close()


async def test_send_now_steers_when_the_cli_takes_it():
    chat = BusyChat(surface="agent")
    chat.busy.add("t1")

    async def steer(session_id: str, text: str, attachments: list | None = None) -> bool:
        return True

    async def cancel(session_id: str) -> bool:
        raise AssertionError("a steerable turn is never stopped")

    chat.steer, chat.cancel = steer, cancel
    _, waiting = await send_or_queue(chat, "t1", "go left")
    assert await send_queue.send_waiting_now(chat, "t1", waiting) == "steered"
    assert send_queue.queue_state(chat, "t1")["items"] == []


async def test_service_steer_writes_to_the_cli_and_records_the_message():
    from dodaios.agent_chat.service import AgentChatService, _Running

    svc = AgentChatService.__new__(AgentChatService)
    svc._running, svc._preparing, svc._steerers = {}, {}, {}
    events: list[dict] = []

    async def emit(session_id: str, event: dict) -> None:
        events.append(event)

    svc._emit = emit
    run = _Running("turn-1", asyncio.Event())
    run.task = asyncio.create_task(asyncio.sleep(5))
    svc._running["s"] = run
    written: list[str] = []

    async def writer(text: str) -> bool:
        written.append(text)
        return bool(text != "late")

    svc._set_steerer("s", "turn-1", writer)
    assert svc.can_steer("s")
    assert await svc.steer("s", " go left ")
    assert written == ["go left"]
    assert events[0]["kind"] == "user_message"
    assert events[0]["payload"] == {"text": "go left", "turn_id": "turn-1", "steered": True}
    assert not await svc.steer("s", "late")  # the CLI no longer takes input
    assert len(events) == 1
    svc._set_steerer("s", "turn-1", None)
    assert not svc.can_steer("s")
    run.task.cancel()


async def test_service_steer_hands_a_picture_to_a_cli_that_reads_it_mid_turn(tmp_path):
    from dodaios.agent_chat.service import AgentChatService, _Running

    drops = tmp_path / ".jarvis" / "drops"
    drops.mkdir(parents=True)
    (drops / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    attachment = {
        "name": "shot.png",
        "reference": '".jarvis/drops/shot.png"',
        "kind": "image",
        "detail": "a described screenshot",
        "described_by": "vision",
        "note": "",
    }
    svc = AgentChatService.__new__(AgentChatService)
    svc._running, svc._preparing, svc._steerers = {}, {}, {}
    provider = {"value": "claude-api"}
    svc.store = SimpleNamespace(
        get_session=lambda sid: SimpleNamespace(
            session_id=sid, provider=provider["value"], surface="agent", cwd=str(tmp_path)
        )
    )
    events: list[dict] = []

    async def emit(session_id: str, event: dict) -> None:
        events.append(event)

    svc._emit = emit
    run = _Running("turn-1", asyncio.Event())
    run.task = asyncio.create_task(asyncio.sleep(5))
    svc._running["s"] = run
    written: list[tuple[str, tuple[str, ...]]] = []

    async def writer(text: str, images: tuple[str, ...] = ()) -> bool:
        written.append((text, images))
        return True

    svc._set_steerer("s", "turn-1", writer)
    try:
        from dodaios.agent_chat import service as service_module

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(service_module, "session_runner", lambda session: "claude-cli")
            assert await svc.steer("s", "what is wrong here?", [attachment])
            prompt, images = written[0]
            assert prompt.startswith("what is wrong here?")
            assert images == (str(drops / "shot.png"),)
            # The CLI sees the picture itself: its description is not sent as well.
            assert "a described screenshot" not in prompt
            assert "look at it directly" in prompt and "shot.png" in prompt
            payload = events[0]["payload"]
            assert payload["steered"] is True and payload["turn_id"] == "turn-1"
            assert payload["typed"] == "what is wrong here?" and payload["text"] == prompt
            assert [row["name"] for row in payload["attachments"]] == ["shot.png"]

            # A seat that cannot read files mid-turn leaves the message for the next turn.
            patch.setattr(service_module, "session_runner", lambda session: "codex-cli")
            assert not await svc.steer("s", "and this?", [attachment])
            assert len(written) == 1 and len(events) == 1
    finally:
        run.task.cancel()


async def test_each_queued_message_keeps_its_own_away_flag():
    from dodaios.agent_chat.screen_reference import away_from_screen, is_away

    class RecordingChat(BusyChat):
        def __init__(self) -> None:
            super().__init__("jarvis")
            self.away_at_send: list[tuple[str, bool]] = []

        async def send(self, session_id, text, attachments=None, *, tool_choices=None) -> str:
            self.away_at_send.append((text, is_away()))
            return await super().send(session_id, text, attachments, tool_choices=tool_choices)

    chat = RecordingChat()
    chat.busy.add("chat-1")
    # The phone message queues first, so the drain task is created in its context.
    with away_from_screen():
        await send_or_queue(chat, "chat-1", "from the phone")
    await send_or_queue(chat, "chat-1", "from the desk")
    chat.busy.clear()
    await _until(lambda: len(chat.away_at_send) == 2)
    assert chat.away_at_send == [("from the phone", True), ("from the desk", False)]


async def test_the_dequeued_notice_names_the_turn_the_message_became():
    chat = BusyChat("jarvis")
    chat.busy.add("chat-1")
    _, queue_id = await send_or_queue(chat, "chat-1", "later")
    chat.busy.clear()
    await _until(lambda: any(p.get("status") == "sent" for _, p in chat.notices))
    sent = next(p for _, p in chat.notices if p.get("status") == "sent")
    assert (sent["queue_id"], sent["turn_id"]) == (queue_id, "turn-1")


async def test_a_waiting_message_can_be_edited_before_it_starts():
    chat = BusyChat("agent")
    chat.busy.add("thread-1")
    _, queue_id = await send_or_queue(chat, "thread-1", "first draft")
    assert await send_queue.edit_waiting(chat, "thread-1", queue_id, "second thought")
    # The chat's waiting line takes the new words under the same queue_id.
    assert chat.notices[-1][1] == {
        "kind": "message_queued", "queue_id": queue_id, "text": "second thought", "edited": True,
    }
    assert send_queue.queue_state(chat, "thread-1")["items"] == [
        {"queue_id": queue_id, "text": "second thought"},
    ]
    # Empty words with no files would send nothing; an unknown id changes nothing.
    assert not await send_queue.edit_waiting(chat, "thread-1", queue_id, "   ")
    assert not await send_queue.edit_waiting(chat, "thread-1", "gone", "x")
    chat.busy.clear()
    await _until(lambda: chat.sent == [("thread-1", "second thought")])


async def test_an_edited_waiting_message_survives_a_restart_with_its_new_words():
    chat = BusyChat("agent")
    saved: dict[str, dict] = {}
    chat.store.save_queued_message = lambda qid, sid, payload: saved.__setitem__(qid, payload)
    chat.busy.add("thread-1")
    _, queue_id = await send_or_queue(chat, "thread-1", "before")
    await send_queue.edit_waiting(chat, "thread-1", queue_id, "after")
    assert saved[queue_id]["text"] == "after"
async def test_queued_notice_carries_attachment_receipts_and_keeps_them_on_edit():
    chat = BusyChat("agent")
    chat.busy.add("thread-1")
    attachments = [
        {
            "name": "shot.png",
            "reference": "@.jarvis/drops/shot.png",
            "kind": "image",
            "detail": "huge extracted body that should not bloat the notice",
            "described_by": "vision",
            "note": "",
        }
    ]
    _, queue_id = await send_or_queue(chat, "thread-1", "check the red box", attachments)
    notice = chat.notices[-1][1]
    assert notice["kind"] == "message_queued"
    assert notice["queue_id"] == queue_id
    assert notice["text"] == "check the red box"
    assert notice["typed"] == "check the red box"
    assert notice["attachments"] == [
        {
            "name": "shot.png",
            "reference": "@.jarvis/drops/shot.png",
            "kind": "image",
            "described_by": "vision",
            "note": "",
        }
    ]

    # Editing text — including clearing it while an attachment stays — preserves receipts.
    assert await send_queue.edit_waiting(chat, "thread-1", queue_id, "")
    edited = chat.notices[-1][1]
    assert edited["edited"] is True
    assert edited["text"] == "shot.png"
    assert edited["typed"] == ""
    assert edited["attachments"] == notice["attachments"]


async def test_clear_drops_waiting_deliveries_and_stops_drain():
    chat = BusyChat("agent")
    chat.busy.add("thread-1")
    dropped: list[str] = []

    async def deliver() -> str:
        return "turn-never"

    queue_id = await send_queue.enqueue_delivery(
        chat,
        "thread-1",
        "queued followup",
        deliver=deliver,
        on_drop=dropped.append,
    )
    assert queue_id
    assert await send_queue.clear(chat, "thread-1", reason="interrupted") == 1
    assert dropped == ["interrupted"]
    assert send_queue.queue_state(chat, "thread-1")["items"] == []
    assert not getattr(chat, "_society_send_queues", {})
    assert chat.notices[-1][1] == {
        "kind": "message_dequeued",
        "queue_id": queue_id,
        "status": "removed",
    }


async def test_deleted_session_drains_and_drops_even_when_paused():
    chat = BusyChat("agent")
    chat.busy.add("thread-1")
    dropped: list[str] = []

    async def deliver() -> str:
        return "turn-never"

    await send_queue.enqueue_delivery(
        chat,
        "thread-1",
        "paused followup",
        deliver=deliver,
        on_drop=dropped.append,
    )
    send_queue.pause(chat, "thread-1")
    # Simulate session deletion while paused and busy.
    chat.store.get_session = lambda _sid: None
    await _until(lambda: dropped == ["closed"] and not getattr(chat, "_society_send_queues", {}))
    assert dropped == ["closed"]


async def test_enqueue_delivery_persists_supports_edit_and_steer_and_survives_orphan_check():
    import time

    chat = BusyChat("agent")
    chat.busy.add("thread-1")
    saved: dict[str, dict] = {}
    chat.store.save_queued_message = lambda qid, _sid, payload: saved.__setitem__(
        qid, {**payload, "queued_ms": int(time.time() * 1000)}
    )
    chat.store.delete_queued_message = lambda qid: saved.pop(qid, None)
    chat.store.queued_message = lambda qid: saved.get(qid)
    steered_texts: list[str] = []
    edited_texts: list[str] = []
    steered_callbacks: list[str] = []

    async def fake_steer(sid: str, text: str, attachments=None) -> bool:
        steered_texts.append(text)
        return True

    chat.steer = fake_steer  # type: ignore[attr-defined]

    async def deliver() -> str:
        return "turn-never"

    queue_id = await send_queue.enqueue_delivery(
        chat,
        "thread-1",
        "Initial Dodaios follow-up",
        deliver=deliver,
        on_edit=edited_texts.append,
        on_steer=lambda: steered_callbacks.append("steered"),
    )
    # Persisted by default so a reload/reconnect recovers it instead of marking it failed.
    assert chat.store.queued_message(queue_id) is not None

    # User can edit a Dodaios-queued prompt in the queue tray just like their own.
    assert await send_queue.edit_waiting(chat, "thread-1", queue_id, "Edited Dodaios follow-up")
    assert edited_texts == ["Edited Dodaios follow-up"]
    assert chat.store.queued_message(queue_id)["text"] == "Edited Dodaios follow-up"

    # User can click "Send now" on a Dodaios-queued prompt to steer it mid-turn.
    assert await send_queue.steer_waiting(chat, "thread-1", queue_id) is True
    assert steered_texts == ["Edited Dodaios follow-up"]
    assert steered_callbacks == ["steered"]
    assert chat.store.queued_message(queue_id) is None
    assert chat.notices[-1][1] == {
        "kind": "message_dequeued",
        "queue_id": queue_id,
        "status": "steered",
    }

    # A second persisted delivery survives detach_all + close_orphans without turning into failed.
    queue_id_2 = await send_queue.enqueue_delivery(
        chat,
        "thread-1",
        "Survives restart",
        deliver=deliver,
    )
    assert await send_queue.detach_all(chat) == 1
    closed, restored = await send_queue._close_orphans_locked(chat, "thread-1")
    assert closed == 0
    assert restored == 1
    assert send_queue.queue_state(chat, "thread-1")["items"] == [
        {"queue_id": queue_id_2, "text": "Survives restart"}
    ]
    await send_queue.clear(chat, "thread-1")


async def test_shutdown_owns_the_queue_when_the_wake_wins(monkeypatch):
    chat = BusyChat()
    chat.busy.add("society:scout")
    polling = asyncio.Event()

    async def finish_on_wake(pending):
        polling.set()
        try:
            await pending.wake.wait()
        except asyncio.CancelledError:
            # Model a completed wait racing shutdown on older event loops.
            if not pending.detaching:
                raise
        chat.busy.clear()

    monkeypatch.setattr(send_queue, "_wait_poll", finish_on_wake)
    await send_or_queue(chat, "society:scout", "keep for later")
    await asyncio.wait_for(polling.wait(), timeout=2)
    await asyncio.wait_for(send_queue.detach_all(chat), timeout=2)
    assert chat.sent == []
    assert not chat._society_send_queues


async def test_send_now_seals_stopped_turn_even_when_runner_already_exited():
    chat = BusyChat(surface="agent")
    chat.busy.add("t1")
    sealed: list[str] = []

    async def seal_stopped_turn(session_id: str) -> bool:
        sealed.append(session_id)
        return True

    chat.seal_stopped_turn = seal_stopped_turn  # type: ignore[attr-defined]
    _, waiting = await send_or_queue(chat, "t1", "continue after stale turn")
    send_queue.pause(chat, "t1")
    chat.busy.discard("t1")  # runner exited without closing the transcript turn
    assert await send_queue.send_waiting_now(chat, "t1", waiting) == "next"
    assert sealed == ["t1"]
    await _until(lambda: chat.sent == [("t1", "continue after stale turn")])


async def test_queue_actions_recover_persisted_entry_and_discard_orphan_notice():
    import time

    chat = BusyChat(surface="agent")
    chat.busy.add("t1")
    saved: dict[str, dict] = {}
    chat.store.save_queued_message = lambda qid, _sid, payload: saved.__setitem__(
        qid, {**payload, "queued_ms": int(time.time() * 1000)}
    )
    chat.store.delete_queued_message = lambda qid: saved.pop(qid, None)
    chat.store.queued_message = lambda qid: saved.get(qid)

    _, qid = await send_or_queue(chat, "t1", "original follow-up")
    assert await send_queue.detach_all(chat) == 1
    assert send_queue.queue_state(chat, "t1")["items"] == []

    # Editing before explicit recovery restores the saved item and updates it.
    assert await send_queue.edit_waiting(chat, "t1", qid, "updated follow-up") is True
    assert saved[qid]["text"] == "updated follow-up"

    # Send now after detach recovers the saved item, cancels the turn, and sends it.
    assert await send_queue.detach_all(chat) == 1

    async def cancel(session_id: str) -> bool:
        chat.busy.discard(session_id)
        return True

    chat.cancel = cancel  # type: ignore[attr-defined]
    assert await send_queue.send_waiting_now(chat, "t1", qid) == "next"
    await _until(lambda: chat.sent == [("t1", "updated follow-up")])

    # An orphaned message_queued notice with no saved row can still be removed cleanly.
    await chat.post_notice(
        "t1", {"kind": "message_queued", "queue_id": "orphan-1", "text": "stale"}
    )
    assert await send_queue.discard(chat, "t1", "orphan-1") is True
    assert chat.notices[-1][1] == {
        "kind": "message_dequeued",
        "queue_id": "orphan-1",
        "status": "removed",
    }
    assert await send_queue.discard(chat, "t1", "orphan-1") is False
