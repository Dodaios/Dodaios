"""The language a call opens in, read from the chat it continues."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dodaios.agent_chat import app_service
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore, ChatSelection
from dodaios.core import runtime_refs

GERMAN = "Kannst du mir bitte sagen, wie das Wetter morgen in Berlin wird?"  # i18n-allow
ENGLISH = "Please tell me in detail what the weather will be like in Berlin tomorrow."


def _service(cwd: Path) -> AgentChatService:
    store = AgentChatStore(":memory:")
    svc = AgentChatService(store, assistant_name=lambda: "Dodaios", default_cwd=lambda: str(cwd))
    store.save_chat_selection(ChatSelection("openai", "m", "low"))
    return svc


def _wrote(svc: AgentChatService, session_id: str, text: str, **payload: Any) -> None:
    svc.store.append_event(session_id, make_event("user_message", {"text": text, **payload}))


def test_the_persons_own_sentences_say_which_language_a_call_opens_in(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    sid = svc.lead_session().session_id
    assert svc.voice_chat_language() == ""

    _wrote(svc, sid, GERMAN)

    assert svc.voice_chat_language() == "de"
    assert svc.voice_chat_language("auto") == "de"


def test_what_the_app_or_an_agent_wrote_is_not_the_persons_language(tmp_path: Path) -> None:
    """A result handed back in English turned a German conversation English once."""
    svc = _service(tmp_path)
    sid = svc.lead_session().session_id
    _wrote(svc, sid, GERMAN)

    _wrote(svc, sid, ENGLISH, origin="delegate_result")
    _wrote(svc, sid, ENGLISH, author={"name": "another agent"})
    # With files the prompt carries an English note; ``typed`` is the sentence.
    _wrote(svc, sid, ENGLISH + " Attached files follow.", typed=GERMAN)

    assert svc.voice_chat_language() == "de"


def test_reading_the_language_never_creates_the_leads_conversation(tmp_path: Path) -> None:
    svc = _service(tmp_path)

    assert svc.voice_chat_language() == ""

    assert svc.store.lead_session_id() is None
    assert svc.store.list_sessions(limit=10, surface="jarvis") == []


def test_the_chat_a_call_is_bound_to_decides(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    _wrote(svc, svc.lead_session().session_id, GERMAN)
    other = svc.create_session(provider="openai", model="m", effort="low", surface="jarvis")
    _wrote(svc, other.session_id, ENGLISH)

    svc.bind_voice_chat(other.session_id)

    assert svc.voice_chat_language() == "en"


def test_a_call_asks_the_running_apps_chat(tmp_path: Path, monkeypatch) -> None:
    svc = _service(tmp_path)
    _wrote(svc, svc.lead_session().session_id, GERMAN)
    app = SimpleNamespace(state=SimpleNamespace(agent_chat=svc))
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: app)

    assert app_service.current_voice_language("auto") == "de"


def test_without_a_running_app_nothing_is_known(monkeypatch) -> None:
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: None)

    assert app_service.current_voice_language() == ""
