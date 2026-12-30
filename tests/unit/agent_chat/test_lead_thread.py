"""The lead keeps one endless conversation (dodaios/agent_chat/lead.py)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from dodaios.agent_chat import lead
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore, ChatSelection


def _service(cwd: Path, path: str = ":memory:") -> AgentChatService:
    store = AgentChatStore(path)
    return AgentChatService(store, assistant_name=lambda: "Dodaios", default_cwd=lambda: str(cwd))


def test_first_use_creates_one_conversation_on_the_chat_pick(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
    first = svc.lead_session()
    assert first is not None
    assert (first.provider, first.model, first.surface) == ("openai", "m", "jarvis")
    assert svc.lead_session().session_id == first.session_id
    assert svc.store.lead_session_id() == first.session_id
    assert len(svc.store.list_sessions(limit=10, surface="jarvis")) == 1


def test_an_upgrade_adopts_the_newest_existing_chat(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    svc.create_session(provider="openai", model="m", effort="low", surface="jarvis")
    newest = svc.create_session(provider="openai", model="m", effort="low", surface="jarvis")
    svc.store._conn.execute(  # noqa: SLF001 — make "newest" unambiguous
        "UPDATE agent_chat_sessions SET updated_ms = updated_ms + 10000 WHERE session_id = ?",
        (newest.session_id,),
    )
    assert svc.lead_session().session_id == newest.session_id
    # Once chosen, a later chat never takes the lead's place.
    svc.create_session(provider="openai", model="m", effort="low", surface="jarvis")
    assert svc.lead_session().session_id == newest.session_id


def test_the_choice_survives_a_restart(tmp_path: Path) -> None:
    db = str(tmp_path / "agent_chat.db")
    first = _service(tmp_path, db)
    first.store.save_chat_selection(ChatSelection("openai", "m", "low"))
    sid = first.lead_session().session_id
    first.store.close()
    again = _service(tmp_path, db)
    assert again.lead_session().session_id == sid


def test_a_deleted_lead_is_replaced(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
    sid = svc.lead_session().session_id
    svc.store.delete_session(sid)
    replacement = svc.lead_session()
    assert replacement is not None and replacement.session_id != sid
    assert lead.is_lead(svc, replacement.session_id)


def test_create_false_never_writes(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    assert lead.lead_session(svc, create=False) is None
    assert svc.store.list_sessions(limit=10, surface="jarvis") == []


def test_a_new_pick_changes_the_seat_not_the_conversation(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
    sid = svc.lead_session().session_id
    updated = lead.adopt_seat(svc, {"provider": "openai", "model": "other", "effort": None})
    assert updated.session_id == sid
    assert updated.model == "other"
    with pytest.raises(ValueError):
        lead.adopt_seat(svc, {"provider": "no-such-provider"})


def test_voice_history_is_the_conversation_tail(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
        sid = svc.lead_session().session_id
        for i in range(30):
            await svc.import_voice_turn(sid, f"question {i}", f"answer {i}", voice_turn_id=f"v{i}")
        events = svc.store.list_events(sid)
        # More than the old 40-message window; the char budget decides.
        full = lead.voice_history(sid, events)
        assert len(full) == 60
        assert full[-1].content == "answer 29"
        small = lead.voice_history(sid, events, max_chars=200)
        assert 0 < len(small) < 60
        assert small[-1].content == "answer 29"
        # An unbound call starts on the lead's conversation.
        assert [m.content for m in svc.voice_chat_history()][-1] == "answer 29"

    asyncio.run(scenario())


def test_voice_history_keeps_tool_results_short(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
        sid = svc.lead_session().session_id
        await svc.import_voice_turn(
            sid,
            "Send the mail.",
            "The mail is sent.",
            tool_calls=({"name": "gmail", "output": "sent " + "x" * 250},),
        )
        (_, reply) = lead.voice_history(sid, svc.store.list_events(sid))
        # The call knows the mail went out, without the long result body.
        assert "gmail returned: sent" in reply.content
        assert "x" * 100 not in reply.content
        assert reply.content.endswith("The mail is sent.")

    asyncio.run(scenario())


def test_a_live_call_marks_the_conversations_summary() -> None:
    from types import SimpleNamespace

    from dodaios.core.protocols import BrainMessage
    from dodaios.live.session import LiveVoiceSession

    history = (
        BrainMessage(role="user", content=f"{lead.VOICE_SUMMARY_HEADER}\nWe plan a trip."),
        BrainMessage(role="assistant", content="Lisbon it is."),
    )
    call = SimpleNamespace(
        _shares_desktop_voice=True,
        _brain=SimpleNamespace(take_voice_history_seed=lambda: history),
    )
    seed = LiveVoiceSession._take_initial_context(call)  # type: ignore[arg-type]
    assert [bool(entry.get("summary")) for entry in seed] == [True, False]


def test_routes_return_the_one_conversation_and_keep_it(
    tmp_path: Path, monkeypatch, approved_chat_folder
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from dodaios.ui.web import agent_chat_routes

    async def no_live_models() -> dict:
        return {}

    monkeypatch.setattr(agent_chat_routes, "_live_cli_models", no_live_models)
    monkeypatch.setattr(agent_chat_routes, "_cli_installed", lambda runner: False)
    application = FastAPI()
    application.include_router(agent_chat_routes.router)
    application.state.agent_chat = _service(tmp_path, str(tmp_path / "chat.db"))
    with TestClient(application) as client:
        body = {"surface": "jarvis", "provider": "openai", "model": "first", "cwd": str(tmp_path)}
        first = client.post("/api/agent-chat/sessions", json=body)
        assert first.status_code == 201, first.text
        assert first.json()["lead"] is True
        second = client.post("/api/agent-chat/sessions", json={**body, "model": "second"})
        assert second.json()["session_id"] == first.json()["session_id"]
        assert second.json()["model"] == "second"
        sid = first.json()["session_id"]
        refused = client.delete(f"/api/agent-chat/sessions/{sid}")
        assert refused.status_code == 409
        # Coding chats keep their own sessions.
        coding = client.post(
            "/api/agent-chat/sessions", json={**body, "surface": "agent", "provider": "openai"}
        )
        assert coding.json()["session_id"] != sid


def test_memory_search_finds_what_was_said_in_the_conversation(tmp_path: Path) -> None:
    from dodaios.plugins.tool.memory_vault import MemorySearchTool
    from dodaios.society.conversation import ConversationArchive

    class _Runtime:
        def __init__(self, svc: AgentChatService) -> None:
            self.conversations = ConversationArchive(tmp_path / "archive.db")
            self._svc = svc

        def chat_service(self) -> AgentChatService:
            return self._svc

    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
        sid = svc.lead_session().session_id
        await svc.import_voice_turn(
            sid, "My sister's wedding is in Lisbon in June", "Noted, Lisbon in June."
        )
        await svc.import_voice_turn(sid, "What's the weather?", "Sunny.")
        from dodaios.society import runtime as society_runtime

        previous = society_runtime.current_runtime()
        society_runtime.set_current_runtime(_Runtime(svc))  # type: ignore[arg-type]
        try:
            rows = lead.search_conversation("wedding Lisbon")
            assert rows and rows[0]["date"]
            assert any("Lisbon" in r["text"] and r["who"] == "user" for r in rows)
            result = await MemorySearchTool().execute({"query": "wedding Lisbon"}, None)  # type: ignore[arg-type]
            assert result.success
            assert any("Lisbon" in r["text"] for r in result.output["conversation"])
        finally:
            society_runtime.set_current_runtime(previous)

    asyncio.run(scenario())


def test_learned_memories_appear_in_the_conversation(tmp_path: Path) -> None:
    from dodaios.memory.vault import reconcile
    from dodaios.memory.vault.store import MemoryVault

    class _Runtime:
        def __init__(self, svc: AgentChatService) -> None:
            self._svc = svc

        def chat_service(self) -> AgentChatService:
            return self._svc

    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
        sid = svc.lead_session().session_id
        vault = MemoryVault(tmp_path / "vault.db")
        receipts: list[dict[str, str]] = []
        op = reconcile.Op(
            op="add",
            text="Sister's wedding is in Lisbon in June",
            kind="relationship",
            evidence="wedding is in Lisbon",
        )
        anchors = [{"user": "My sister's wedding is in Lisbon in June.", "message_seq": 5}]
        assert (
            reconcile.apply(vault, [op], source={"via": "test"}, receipts=receipts, anchors=anchors)
            == 1
        )
        assert receipts[0]["op"] == "added" and receipts[0]["id"]
        from dodaios.society import runtime as society_runtime

        previous = society_runtime.current_runtime()
        society_runtime.set_current_runtime(_Runtime(svc))  # type: ignore[arg-type]
        try:
            await lead.post_learned(receipts)
        finally:
            society_runtime.set_current_runtime(previous)
        notices = [e for e in svc.store.list_events(sid) if e["kind"] == "notice"]
        assert notices[-1]["payload"]["kind"] == "memory_learned"
        # The notice names the memory and links back to the message it was learned from.
        # It does not say it: a forget does not reach this copy.
        [item] = notices[-1]["payload"]["items"]
        assert item == {"op": "added", "id": receipts[0]["id"], "message_seq": 5}
        assert "Lisbon" not in json.dumps(notices[-1]["payload"])

    asyncio.run(scenario())


def test_fresh_start_drops_earlier_history_but_keeps_the_thread(tmp_path: Path) -> None:
    from dodaios.society.conversation import ConversationArchive

    class _Runtime:
        def __init__(self, svc: AgentChatService) -> None:
            self.conversations = ConversationArchive(tmp_path / "archive.db")
            self._svc = svc

        def chat_service(self) -> AgentChatService:
            return self._svc

    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
        sid = svc.lead_session().session_id
        await svc.import_voice_turn(sid, "old question", "old answer")
        from dodaios.society import runtime as society_runtime

        previous = society_runtime.current_runtime()
        society_runtime.set_current_runtime(_Runtime(svc))  # type: ignore[arg-type]
        try:
            through = lead.fresh_start(svc)
            assert through and through >= 4
            await svc.import_voice_turn(sid, "new question", "new answer")
            history = lead.voice_history(sid, svc.store.list_events(sid))
            texts = [m.content for m in history]
            assert "old question" not in texts
            assert "new question" in texts
            assert lead.FRESH_START_SUMMARY in texts[0]
            # The thread itself still holds everything.
            assert len(svc.store.list_events(sid)) == 8
        finally:
            society_runtime.set_current_runtime(previous)

    asyncio.run(scenario())


def test_answer_in_lead_returns_the_reply_of_its_own_turn(tmp_path: Path, monkeypatch) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
        sid = svc.lead_session().session_id

        async def fake_send(svc_, session_id, text, attachments=None, *, tool_choices=None):
            async def run() -> None:
                from dodaios.agent_chat.events import make_event

                await asyncio.sleep(0.01)
                # The prompt that starts the turn need not equal the typed text.
                await svc._emit(  # noqa: SLF001
                    session_id, make_event("user_message", {"text": text + " [context]"})
                )
                await svc._emit(session_id, make_event("turn_started", {"turn_id": "t9"}))  # noqa: SLF001
                await svc._emit(  # noqa: SLF001
                    session_id,
                    make_event(
                        "notice",
                        {
                            "kind": "message_dequeued",
                            "queue_id": "queued-1",
                            "status": "sent",
                            "turn_id": "t9",
                        },
                    ),
                )
                await svc._emit(  # noqa: SLF001
                    session_id,
                    make_event("assistant_text", {"turn_id": "t9", "text": "Hello back"}),
                )
                await svc._emit(  # noqa: SLF001
                    session_id, make_event("turn_finished", {"turn_id": "t9", "status": "done"})
                )

            asyncio.get_running_loop().create_task(run())
            return "", "queued-1"

        monkeypatch.setattr("dodaios.agent_chat.send_queue.send_or_queue", fake_send)
        answer = await lead.answer_in_lead(svc, "Hello", source="telegram", timeout_s=5)
        assert answer == "Hello back"
        assert sid

    asyncio.run(scenario())


# ---- CLI seat: one conversation for the model too (catch-up, fresh start, summary) -------------


async def _cli_turn(svc: AgentChatService, sid: str, prompt: str, answer: str) -> None:
    from dodaios.agent_chat.events import make_event

    turn = f"cli-{prompt}"
    await svc._emit(sid, make_event("user_message", {"text": prompt}))  # noqa: SLF001
    await svc._emit(  # noqa: SLF001
        sid, make_event("turn_started", {"turn_id": turn, "runner": "claude-cli"})
    )
    await svc._emit(  # noqa: SLF001
        sid, make_event("assistant_text", {"turn_id": turn, "message_id": turn, "text": answer})
    )
    await svc._emit(  # noqa: SLF001
        sid, make_event("turn_finished", {"turn_id": turn, "status": "done"})
    )


def test_a_resumed_cli_turn_sees_what_landed_since_its_last_turn(tmp_path: Path) -> None:
    from dodaios.agent_chat import dodaios_harness
    from dodaios.agent_chat.runner_cli import _with_identity

    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("claude-api", "m", "low"))
        sid = svc.lead_session().session_id
        await _cli_turn(svc, sid, "first typed", "first answer")
        # Nothing new landed: the resumed prompt is untouched.
        quiet = await dodaios_harness.build_identity(
            session_id=sid, turn_id="t", user_text="x",
            history=svc.store.list_events(sid), resume="vendor-1", with_file=False,
        )
        assert _with_identity("next", quiet, "vendor-1") == "next"
        await svc.import_voice_turn(sid, "book the flight I mentioned", "Booked it")
        ident = await dodaios_harness.build_identity(
            session_id=sid, turn_id="t", user_text="x",
            history=svc.store.list_events(sid), resume="vendor-1", with_file=False,
        )
        prompt = _with_identity("do what I just said", ident, "vendor-1")
        assert prompt.startswith("<since_your_last_turn>")
        assert "book the flight I mentioned" in prompt and "Booked it" in prompt
        assert "first typed" not in prompt  # the CLI's own turn is not repeated
        assert prompt.endswith("do what I just said")
        # A fresh conversation carries the transcript instead, never the block.
        fresh = await dodaios_harness.build_identity(
            session_id=sid, turn_id="t", user_text="x",
            history=svc.store.list_events(sid), resume=None, with_file=False,
        )
        assert fresh.catchup == "" and "book the flight I mentioned" in fresh.text

    asyncio.run(scenario())


def test_the_catch_up_keeps_the_newest_entries_and_counts_the_rest() -> None:
    from dodaios.agent_chat import dodaios_harness

    events: list[dict] = [
        {"kind": "turn_started", "payload": {"turn_id": "a", "runner": "claude-cli"}},
        {"kind": "turn_finished", "payload": {"turn_id": "a"}},
    ]
    for n in range(10):
        events.append({"kind": "user_message", "payload": {"text": f"spoken {n} " + "x" * 50}})
    block = dodaios_harness.since_last_turn_block(events, max_chars=200)
    assert "spoken 9" in block and "spoken 0" not in block
    assert "older entries left out" in block


def test_fresh_start_on_a_cli_seat_forgets_the_vendor_session(tmp_path: Path) -> None:
    from dodaios.society.conversation import ConversationArchive

    class _Runtime:
        def __init__(self, svc: AgentChatService) -> None:
            self.conversations = ConversationArchive(tmp_path / "archive.db")

    async def scenario() -> None:
        from dodaios.agent_chat import dodaios_harness
        from dodaios.society import runtime as society_runtime

        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("claude-api", "m", "low"))
        sid = svc.lead_session().session_id
        await _cli_turn(svc, sid, "old typed", "old answer")
        svc.store.update_session(sid, vendor_session="vendor-1")
        previous = society_runtime.current_runtime()
        society_runtime.set_current_runtime(_Runtime(svc))  # type: ignore[arg-type]
        try:
            assert lead.fresh_start(svc)
            assert not svc.store.get_session(sid).vendor_session
            await _cli_turn(svc, sid, "new typed", "new answer")
            # The next fresh CLI identity leads with the checkpoint summary and
            # carries only what came after it.
            ident = await dodaios_harness.build_identity(
                session_id=sid, turn_id="t", user_text="x",
                history=svc.store.list_events(sid), resume=None, with_file=False,
            )
            text = ident.text
            assert lead.FRESH_START_SUMMARY in text
            assert "new typed" in text and "old typed" not in text
            assert text.index(lead.FRESH_START_SUMMARY) < text.index("new typed")
        finally:
            society_runtime.set_current_runtime(previous)

    asyncio.run(scenario())


def _fake_queued_send(svc, notice_first: bool, *, events):
    from dodaios.agent_chat.events import make_event

    async def fake_send(svc_, session_id, text, attachments=None, *, tool_choices=None):
        async def run() -> None:
            await asyncio.sleep(0.01)
            for kind, payload in events:
                await svc._emit(session_id, make_event(kind, payload))  # noqa: SLF001

        asyncio.get_running_loop().create_task(run())
        return "", events[0][1].get("queue_id", "q1") if events else "q1"

    return fake_send


_SENT = (
    "notice",
    {"kind": "message_dequeued", "queue_id": "q1", "status": "sent", "turn_id": "t1"},
)


def test_answer_in_lead_reads_turn_events_that_arrive_before_the_notice(
    tmp_path: Path, monkeypatch
) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
        svc.lead_session()
        events = [
            ("assistant_text", {"turn_id": "t1", "text": "early"}),
            _SENT,
            ("turn_finished", {"turn_id": "t1", "status": "done"}),
        ]
        monkeypatch.setattr(
            "dodaios.agent_chat.send_queue.send_or_queue",
            _fake_queued_send(svc, True, events=events),
        )
        report = lead.LeadReport()
        answer = await lead.answer_in_lead(svc, "hi", source="telegram", timeout_s=5, report=report)
        assert answer == "early"
        assert (report.status, report.turn_id) == ("done", "t1")

    asyncio.run(scenario())


def test_answer_in_lead_reports_why_there_is_no_answer(tmp_path: Path, monkeypatch) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
        svc.lead_session()
        def sent(queue_id: str, turn_id: str) -> tuple[str, dict]:
            return ("notice", {**_SENT[1], "queue_id": queue_id, "turn_id": turn_id})

        cases = {
            "error": [
                sent("qa", "ta"),
                # A CLI hands the provider's error text over as the turn's answer.
                ("assistant_text",
                 {"turn_id": "ta", "text": "API Error: org acct-7731", "from_error": True}),
                ("assistant_text", {"turn_id": "ta", "text": "401  org acct-7731"}),
                ("turn_finished", {"turn_id": "ta", "status": "error", "error": "Refused",
                                   "error_details": "exit 1: 401 org acct-7731"}),
            ],
            "empty": [sent("qb", "tb"), ("turn_finished", {"turn_id": "tb", "status": "done"})],
            "not_sent": [
                ("notice", {"kind": "message_dequeued", "queue_id": "qc", "status": "failed"})
            ],
        }
        for expected, events in cases.items():
            monkeypatch.setattr(
                "dodaios.agent_chat.send_queue.send_or_queue",
                _fake_queued_send(svc, False, events=events),
            )
            report = lead.LeadReport()
            assert (
                await lead.answer_in_lead(svc, "hi", source="x", timeout_s=5, report=report) == ""
            )
            assert report.status == expected
        monkeypatch.setattr(
            "dodaios.agent_chat.send_queue.send_or_queue", _fake_queued_send(svc, False, events=[])
        )
        report = lead.LeadReport()
        await lead.answer_in_lead(svc, "hi", source="x", timeout_s=0.2, report=report)
        assert report.status == "timeout"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ("Your flight is LH123.", "A generated image could not be added to the chat."),
        ("I fixed the error in login.py and all 14 tests pass.", "error"),
        ("The request had a timeout of 5 s, now 30 s.", "timeout"),
        ("Sent.", "codex exited with code 1. Last output: Sent."),
    ],
)
def test_an_answer_that_was_complete_before_the_error_still_reaches_the_owner(
    tmp_path: Path, monkeypatch, answer: str, error: str
) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
        svc.lead_session()
        events = [
            _SENT,
            ("assistant_text", {"turn_id": "t1", "text": answer}),
            ("turn_finished", {"turn_id": "t1", "status": "error", "error": error}),
        ]
        monkeypatch.setattr(
            "dodaios.agent_chat.send_queue.send_or_queue",
            _fake_queued_send(svc, False, events=events),
        )
        report = lead.LeadReport()
        got = await lead.answer_in_lead(svc, "hi", source="x", timeout_s=5, report=report)
        assert (got, report.status) == (answer, "error")

    asyncio.run(scenario())


def test_answer_in_lead_tells_the_caller_about_open_cards(tmp_path: Path, monkeypatch) -> None:
    async def scenario() -> None:
        svc = _service(tmp_path)
        svc.store.save_chat_selection(ChatSelection("openai", "m", "low"))
        svc.lead_session()
        events = [
            _SENT,
            (
                "approval_required",
                {
                    "turn_id": "t1",
                    "approval_id": "a1",
                    "name": "send_mail",
                    "summary": "Send the mail",
                },
            ),
            ("turn_finished", {"turn_id": "t1", "status": "done"}),
        ]
        monkeypatch.setattr(
            "dodaios.agent_chat.send_queue.send_or_queue",
            _fake_queued_send(svc, False, events=events),
        )
        cards: list[lead.LeadCard] = []

        async def on_card(card: lead.LeadCard) -> None:
            cards.append(card)

        await lead.answer_in_lead(svc, "hi", source="x", timeout_s=5, on_card=on_card)
        assert [(c.kind, c.summary) for c in cards] == [("approval", "Send the mail")]

    asyncio.run(scenario())
