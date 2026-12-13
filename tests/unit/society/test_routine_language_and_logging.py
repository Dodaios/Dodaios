"""Routine language preservation before English framing and exception logging."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.skills.cron_routines import skill_prompt
from dodaios.society import routine_runner
from dodaios.society.roster import LEAD_AGENT_ID

LEAD_TAGS = ("society", f"agent:{LEAD_AGENT_ID}")


class _RecordingChat:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, dict[str, Any]]] = []
        self._subs: dict[str, list[asyncio.Queue[Any]]] = {}
        self.sessions: dict[str, Any] = {}
        self.store = SimpleNamespace(
            create_session=self._create_session,
            get_session=self.sessions.get,
        )

    def _create_session(self, **kwargs: Any) -> Any:
        session = SimpleNamespace(**kwargs)
        self.sessions[session.session_id] = session
        return session

    def subscribe(self, session_id: str) -> asyncio.Queue[Any]:
        queue: asyncio.Queue[Any] = asyncio.Queue()
        self._subs.setdefault(session_id, []).append(queue)
        return queue

    def unsubscribe(self, session_id: str, queue: asyncio.Queue[Any]) -> None:
        self._subs.get(session_id, []).remove(queue)

    async def send(self, session_id: str, text: str, **kwargs: Any) -> str:
        self.sent.append((session_id, text, dict(kwargs)))
        for queue in self._subs.get(session_id, []):
            queue.put_nowait({"kind": "assistant_text", "payload": {"text": "ok", "turn_id": "t1"}})
            queue.put_nowait(
                {"kind": "turn_finished", "payload": {"status": "done", "turn_id": "t1"}}
            )
        return "t1"


class _Tasks:
    def __init__(self, title: str = "[agent:Jarvis] Routine") -> None:
        self.title = title

    async def get(self, _task_id: str) -> dict[str, Any]:
        return {"title": self.title}

    async def append_step(self, _task_id: str, _kind: str, _payload: dict[str, Any]) -> int:
        return 1


class _Runtime:
    def __init__(
        self, chat: _RecordingChat, tmp_path: Any, *, reply_language: str = "auto"
    ) -> None:
        self.chat = chat
        self.tasks = _Tasks()
        self._cfg = SimpleNamespace(
            brain=SimpleNamespace(reply_language=reply_language),
            memory=SimpleNamespace(data_dir=str(tmp_path)),
        )
        self.agent = SimpleNamespace(
            agent_id=LEAD_AGENT_ID,
            state="active",
            session_id=f"society:{LEAD_AGENT_ID}",
            runtime="jarvis",
            provider="claude-cli",
            account_id="",
            name="Jarvis",
            tier="lead",
            workspace_dir="",
        )

        async def kill_switch() -> bool:
            return False

        async def get(_agent_id: str) -> Any:
            return self.agent

        self.store = SimpleNamespace(kill_switch=kill_switch)
        self.roster = SimpleNamespace(get=get)

    def chat_service(self) -> _RecordingChat:
        return self.chat

    def config(self) -> Any:
        return self._cfg

    def task_services(self) -> tuple[Any, None]:
        return self.tasks, None

    async def post_chat_notice(self, _agent: Any, _payload: dict[str, Any]) -> None:
        return None


@pytest.fixture(autouse=True)
def _stub_seat(monkeypatch: pytest.MonkeyPatch) -> None:
    async def seat_for_run(runtime: Any, agent: Any, task_id: str) -> tuple[str, str, str, str]:
        return "claude-cli", "claude-model", "", ""

    async def passes(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(routine_runner, "_seat_for_run", seat_for_run)
    monkeypatch.setattr(routine_runner, "_hold_unattended_run_off_keys", passes)
    monkeypatch.setattr(routine_runner, "_gate_on_seat_health", passes)


@pytest.mark.parametrize(
    ("prompt", "expected_lang"),
    [
        (
            "Prüfe jeden Morgen die neuen Nachrichten "  # i18n-allow
            "und fasse die wichtigsten Punkte kurz zusammen.",  # i18n-allow
            "de",
        ),
        (
            "Verifica todas as manhãs os novos relatórios "  # i18n-allow
            "e faz um resumo curto das alterações.",  # i18n-allow
            "pt",
        ),
        (
            "Bonjour, vérifie chaque matin les nouvelles actualités "  # i18n-allow
            "et fais un résumé court.",  # i18n-allow
            "fr",
        ),
        (
            "Merhaba, her sabah yeni haberleri kontrol et ve kısa bir özet hazırla.",  # i18n-allow
            "tr",
        ),
    ],
)
async def test_run_owned_routine_preserves_bare_prompt_language_under_auto(
    tmp_path: Any, prompt: str, expected_lang: str
) -> None:
    chat = _RecordingChat()
    rt = _Runtime(chat, tmp_path, reply_language="auto")
    await routine_runner.run_owned_routine(rt, "task-lang", LEAD_TAGS, prompt)
    assert len(chat.sent) == 1
    _sid, sent_text, kwargs = chat.sent[0]
    assert sent_text.startswith("Scheduled routine task-lang.")
    assert kwargs["output_language"] == expected_lang


@pytest.mark.parametrize(
    ("body", "expected_lang"),
    [
        (
            "Prüfe jeden Morgen die offenen Aufgaben "  # i18n-allow
            "und schreibe eine kurze Übersicht.",  # i18n-allow
            "de",
        ),
        (
            "Verifica todas as manhãs as tarefas abertas e escreve um resumo curto.",  # i18n-allow
            "pt",
        ),
    ],
)
async def test_run_owned_routine_strips_cron_skill_wrapper_before_language_detection(
    tmp_path: Any, body: str, expected_lang: str
) -> None:
    chat = _RecordingChat()
    rt = _Runtime(chat, tmp_path, reply_language="auto")
    wrapped = skill_prompt(SimpleNamespace(name="morning-brief", body=body))
    await routine_runner.run_owned_routine(rt, "task-skill", LEAD_TAGS, wrapped)
    assert len(chat.sent) == 1
    assert chat.sent[0][2]["output_language"] == expected_lang


async def test_run_owned_routine_auto_english_leaves_output_language_unset(tmp_path: Any) -> None:
    chat = _RecordingChat()
    rt = _Runtime(chat, tmp_path, reply_language="auto")
    await routine_runner.run_owned_routine(
        rt, "task-en", LEAD_TAGS, "Check the project and report new findings."
    )
    assert chat.sent[0][2] == {"direct_user": False, "routine_run": True}


async def test_run_owned_routine_explicit_reply_language_pin_is_forwarded(tmp_path: Any) -> None:
    chat = _RecordingChat()
    rt = _Runtime(chat, tmp_path, reply_language="en")
    await routine_runner.run_owned_routine(
        rt,
        "task-pin",
        LEAD_TAGS,
        "Prüfe jeden Morgen die neuen Nachrichten und fasse sie zusammen.",  # i18n-allow
    )
    assert chat.sent[0][2]["output_language"] == "en"


async def test_routine_runner_logs_caught_errors_instead_of_swallowing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # _routine_title logs warning when task_store.get raises.
    class _BrokenTasks:
        async def get(self, _task_id: str) -> dict[str, Any]:
            raise RuntimeError("db unavailable")

        async def get_spec(self, _task_id: str) -> Any:
            raise RuntimeError("spec unreadable")

    with caplog.at_level(logging.WARNING, logger="dodaios.society.routine_runner"):
        assert await routine_runner._routine_title(_BrokenTasks(), "t-1") == ""
    assert any("could not read title" in r.getMessage() for r in caplog.records)

    # _seat_for_run logs warning when task_store.get_spec raises before falling back.
    caplog.clear()
    monkeypatch.undo()
    rt = SimpleNamespace(
        config=lambda: None,
        task_services=lambda: (_BrokenTasks(), None),
        chat_service=lambda: None,
    )
    agent = SimpleNamespace(provider="ollama", model="llama", effort="", account_id="")
    with caplog.at_level(logging.WARNING, logger="dodaios.society.routine_runner"):
        seat = await routine_runner._seat_for_run(rt, agent, "t-2")
    assert seat[0] == "ollama"
    assert any("could not read pinned seat" in r.getMessage() for r in caplog.records)

    # _subscription_seat logs warning when worker_selection raises.
    caplog.clear()
    from dodaios.core import model_selection

    def _boom(_cfg: Any) -> Any:
        raise RuntimeError("bad config")

    monkeypatch.setattr(model_selection, "worker_selection", _boom)
    with caplog.at_level(logging.WARNING, logger="dodaios.society.routine_runner"):
        assert await routine_runner._subscription_seat(object()) is None
    assert any("failed to read worker selection" in r.getMessage() for r in caplog.records)
