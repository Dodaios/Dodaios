"""Exact content goes on screen; the voice keeps the takeaway."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from dodaios.core.events import VoiceContentShown
from dodaios.live import runtime
from dodaios.plugins.tool import show_on_screen
from dodaios.plugins.tool.show_on_screen import MAX_MARKDOWN_CHARS, ShowOnScreenTool

_TABLE = "| file | lines |\n|---|---|\n| app.py | 12 |"


class RecordingBus:
    def __init__(self) -> None:
        self.events: list[object] = []

    async def publish(self, event: object) -> None:
        self.events.append(event)


def _ctx(session_id: str = "") -> SimpleNamespace:
    config = {"live_session_id": session_id} if session_id else {}
    return SimpleNamespace(trace_id=uuid4(), user_utterance="show me", config=config)


@pytest.mark.asyncio
async def test_in_a_live_call_the_content_is_handed_to_that_call(monkeypatch) -> None:
    shown = []
    delivered = []

    async def show(session_id: str, *, title: str, markdown: str, delivery_id: str = "") -> bool:
        shown.append((session_id, title, markdown))
        return True

    async def deliver(call_id: str, *, title: str = "", markdown: str = "", delivery_id: str = ""):
        delivered.append((call_id, title, markdown, delivery_id))
        return {"ok": True, "shown": True, "in_chat": True, "chat_id": "chat-1"}

    monkeypatch.setattr(runtime, "show_content", show)
    monkeypatch.setattr(show_on_screen, "dispatch_voice_markdown", deliver)
    monkeypatch.setattr(show_on_screen, "_app_bus", lambda: pytest.fail("the call owns it"))
    res = await ShowOnScreenTool().execute(
        {"markdown": f"  {_TABLE}\n", "title": "  Changed   files "}, _ctx("call-1")
    )
    assert res.success
    assert res.output["shown"] is True
    assert res.output["in_chat"] is True
    assert res.output["chat_id"] == "chat-1"
    assert res.output["kept_in_call"] is True
    assert res.output["card_kind"] == "message"
    assert "chat" in res.output["spoken_hint"].lower()
    assert shown == [("call-1", "Changed files", _TABLE)]
    assert len(delivered) == 1 and delivered[0][:3] == ("call-1", "Changed files", _TABLE)


@pytest.mark.asyncio
@pytest.mark.parametrize("session_id", ["", "ended-call"])
async def test_without_a_running_call_it_is_still_shown(monkeypatch, session_id) -> None:
    bus = RecordingBus()

    async def gone(session_id: str, *, title: str, markdown: str) -> bool:
        return False

    monkeypatch.setattr(runtime, "show_content", gone)
    monkeypatch.setattr(show_on_screen, "_app_bus", lambda: bus)
    res = await ShowOnScreenTool().execute({"markdown": _TABLE}, _ctx(session_id))
    assert res.success and res.output["kept_in_call"] is False
    (event,) = bus.events
    assert isinstance(event, VoiceContentShown)
    assert (event.session_id, event.title, event.markdown) == ("", "", _TABLE)


@pytest.mark.asyncio
async def test_nothing_to_show_or_nowhere_to_show_it_is_an_error(monkeypatch) -> None:
    monkeypatch.setattr(show_on_screen, "_app_bus", lambda: None)
    tool = ShowOnScreenTool()
    assert (await tool.execute({"markdown": "   "}, _ctx())).error == "markdown is missing"
    too_long = await tool.execute({"markdown": "x" * (MAX_MARKDOWN_CHARS + 1)}, _ctx())
    assert too_long.success is False and "Too long to show" in too_long.error
    nowhere = await tool.execute({"markdown": _TABLE}, _ctx())
    assert nowhere.success is False and "No screen" in nowhere.error


@pytest.mark.asyncio
async def test_the_runtime_reports_a_call_that_is_not_running() -> None:
    assert await runtime.show_content("no-such-call", title="", markdown=_TABLE) is False


# --- inside the call: kept in its record, announced to the screen ------------------


@pytest.mark.asyncio
async def test_a_call_keeps_shown_content_in_its_record_after_the_last_words(tmp_path) -> None:
    from dodaios.live.session import LiveVoiceSession
    from dodaios.live.state import LiveLedger, TranscriptFragment

    ledger = LiveLedger(tmp_path / "live.sqlite3")
    bus = RecordingBus()
    call = SimpleNamespace(session_id="call-1", _ledger=ledger, _bus=bus)
    try:
        ledger.append(TranscriptFragment("call-1", "e1", "user", "Which files changed?", 100, 900))
        await LiveVoiceSession.show_content(call, title="Changed files", markdown=_TABLE)
        rows = ledger.transcript("call-1")
    finally:
        ledger.close()
    assert [row["role"] for row in rows] == ["user", "assistant"]
    assert rows[1]["start_ms"] == 901  # right after what was said last
    assert rows[1]["delta"] == f"\n\n**Changed files**\n\n{_TABLE}\n\n"
    (event,) = bus.events
    assert isinstance(event, VoiceContentShown)
    assert (event.session_id, event.title, event.markdown) == ("call-1", "Changed files", _TABLE)


@pytest.mark.asyncio
async def test_a_title_or_id_finds_one_conversation(monkeypatch) -> None:
    from dodaios.core import runtime_refs
    from dodaios.plugins.tool import navigate

    class Store:
        def list_sessions(self, limit: int, *, surface: str):
            assert surface == "jarvis"
            return [
                SimpleNamespace(session_id="s-2", title="Trip to Lisbon"),
                SimpleNamespace(session_id="s-1", title="Trip to Lisbon"),
                SimpleNamespace(session_id="s-0", title="Tax  questions"),
            ]

    app = SimpleNamespace(state=SimpleNamespace(agent_chat=SimpleNamespace(store=Store())))
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: app)
    newest = await navigate._find_chat("trip to lisbon")
    assert newest == {"status": "found", "id": "s-2", "name": "Trip to Lisbon"}
    assert (await navigate._find_chat("s-0"))["id"] == "s-0"
    assert (await navigate._find_chat("tax questions"))["id"] == "s-0"
    assert (await navigate._find_chat("t"))["status"] == "ask"
    unknown = await navigate._find_chat("no such chat")
    assert unknown["status"] == "unknown" and "Trip to Lisbon" in unknown["available"]
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: None)
    assert (await navigate._find_chat("anything"))["status"] == "unavailable"


@pytest.mark.asyncio
async def test_classic_call_tools_address_their_chat_without_borrowing_a_later_call(monkeypatch):
    from dodaios.core.voice_tool_context import voice_tool_scope

    bus = RecordingBus()
    monkeypatch.setattr(show_on_screen, "_app_bus", lambda: bus)
    tool = ShowOnScreenTool()
    with voice_tool_scope("classic"):
        await tool.execute({"markdown": _TABLE}, _ctx())
    await tool.execute({"markdown": _TABLE}, _ctx())
    assert [e.session_id for e in bus.events if isinstance(e, VoiceContentShown)] == ["classic", ""]


@pytest.mark.asyncio
async def test_visual_markdown_sets_visual_card_kind_and_spoken_hint(monkeypatch) -> None:
    shown = []

    async def show(session_id: str, *, title: str, markdown: str, delivery_id: str = "") -> bool:
        shown.append((session_id, title, markdown))
        return True

    async def deliver(call_id: str, *, title: str = "", markdown: str = "", delivery_id: str = ""):
        return {"ok": True, "shown": True, "in_chat": True, "chat_id": "chat-2"}

    monkeypatch.setattr(runtime, "show_content", show)
    monkeypatch.setattr(show_on_screen, "dispatch_voice_markdown", deliver)
    diagram = "```mermaid\nflowchart LR\n  A --> B\n```"
    res = await ShowOnScreenTool().execute({"title": "Flow", "markdown": diagram}, _ctx("call-2"))
    assert res.success
    assert res.output["card_kind"] == "visual"
    assert res.output["in_chat"] is True
    assert "visual" in res.output["spoken_hint"].lower()
    assert shown == [("call-2", "Flow", diagram)]


@pytest.mark.asyncio
async def test_unconnected_or_failed_chat_never_returns_false_chat_acknowledgment(
    monkeypatch,
) -> None:
    async def show(session_id: str, *, title: str, markdown: str, delivery_id: str = "") -> bool:
        return True

    async def no_chat(call_id: str, *, title: str = "", markdown: str = "", delivery_id: str = ""):
        return {"ok": False, "shown": False, "in_chat": False, "status": "no_chat", "error": "none"}

    async def broken(call_id: str, *, title: str = "", markdown: str = "", delivery_id: str = ""):
        return {
            "ok": False,
            "shown": False,
            "in_chat": False,
            "status": "delivery_failed",
            "error": "db locked",
        }

    monkeypatch.setattr(runtime, "show_content", show)
    monkeypatch.setattr(show_on_screen, "dispatch_voice_markdown", no_chat)
    screen_only = await ShowOnScreenTool().execute({"markdown": _TABLE}, _ctx("call-no-chat"))
    assert screen_only.success is True
    assert screen_only.output["in_chat"] is False
    assert "do not claim" in screen_only.output["spoken_hint"].lower()

    monkeypatch.setattr(show_on_screen, "dispatch_voice_markdown", broken)
    failed = await ShowOnScreenTool().execute({"markdown": _TABLE}, _ctx("call-fail"))
    assert failed.success is False
    assert failed.output["in_chat"] is False
    assert "do not claim" in failed.output["spoken_hint"].lower()
    assert "db locked" in (failed.error or "")


@pytest.mark.asyncio
async def test_native_live_session_keeps_shown_content_in_record(tmp_path) -> None:
    from dodaios.live.native import NativeLiveVoiceSession
    from dodaios.live.state import LiveLedger, TranscriptFragment

    ledger = LiveLedger(tmp_path / "native.sqlite3")
    bus = RecordingBus()
    call = SimpleNamespace(session_id="native-1", _ledger=ledger, _bus=bus)
    try:
        ledger.append(TranscriptFragment("native-1", "e1", "user", "Show diagram", 10, 50))
        await NativeLiveVoiceSession.show_content(call, title="Arch", markdown=_TABLE)
        rows = ledger.transcript("native-1")
    finally:
        ledger.close()
    assert [row["role"] for row in rows] == ["user", "assistant"]
    assert rows[1]["start_ms"] == 51
    (event,) = bus.events
    assert isinstance(event, VoiceContentShown)
    assert (event.session_id, event.title, event.markdown) == ("native-1", "Arch", _TABLE)
