"""Tests for 30 s unanswered question escalation and mobile reply on Telegram."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.questions import MULTI, QuestionOption, QuestionSpec
from dodaios.agent_chat.service import AgentChatService, _Running
from dodaios.agent_chat.store import AgentChatStore
from dodaios.channels.telegram_callbacks import TelegramCallbackRouter
from dodaios.channels.telegram_questions import TelegramQuestionBridge
from dodaios.core.config import TelegramConfig
from dodaios.notify.settings import NotifySettings


@pytest.fixture(autouse=True)
def _owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DODAIOS_TELEGRAM_OWNER_ID", "42")


def _cfg() -> Any:
    return SimpleNamespace(
        integrations=SimpleNamespace(telegram=TelegramConfig(owner_user_id="42"))
    )


class _FakeChannel:
    def __init__(self) -> None:
        self.owner_language = "pt-BR"
        self.on_callback_router: Any = None
        self.sent: list[dict[str, Any]] = []
        self.edited: list[dict[str, Any]] = []
        self.plain_edited: list[tuple[int, int, str]] = []

    async def send_interactive(
        self, chat_id: int, text: str, buttons: Any = None, *, html_mode: bool = True
    ) -> int:
        mid = 100 + len(self.sent)
        self.sent.append({"id": mid, "chat_id": chat_id, "text": text, "buttons": buttons})
        return mid

    async def edit_interactive(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        buttons: Any = None,
        *,
        html_mode: bool = True,
    ) -> bool:
        self.edited.append({"id": message_id, "text": text, "buttons": buttons})
        return True

    async def edit_message(self, chat_id: int, message_id: int, text: str) -> None:
        self.plain_edited.append((chat_id, message_id, text))


def _svc(
    tmp_path: Path, *, surface: str = "agent", title: str = "Fix auth"
) -> tuple[AgentChatService, str]:
    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "Nelson")
    sess = svc.store.create_session(
        surface=surface, provider="p", model="m", effort="", cwd=str(tmp_path), title=title
    )
    return svc, sess.session_id


def _start_fake_run(svc: AgentChatService, sid: str, turn_id: str = "t1") -> None:
    run = _Running(turn_id, asyncio.Event())
    run.task = asyncio.ensure_future(asyncio.sleep(3600))
    svc._running[sid] = run  # noqa: SLF001


def _stop_fake_run(svc: AgentChatService, sid: str) -> None:
    run = svc._running.pop(sid, None)  # noqa: SLF001
    if run is not None and run.task is not None:
        run.task.cancel()


@pytest.mark.asyncio
async def test_desktop_question_escalates_after_delay_and_cancels_when_answered_early(
    tmp_path: Path,
) -> None:
    svc, sid = _svc(tmp_path)
    _start_fake_run(svc, sid)
    ch = _FakeChannel()
    router = TelegramCallbackRouter()
    settings = NotifySettings(telegram_questions=True, telegram_question_delay_s=1)
    bridge = TelegramQuestionBridge(
        svc, channel=lambda: ch, config=_cfg, router=router, settings=lambda: settings
    )
    bridge.install()

    try:
        ask_task = asyncio.create_task(
            svc.ask_questions(
                sid,
                (
                    QuestionSpec(
                        question="Deploy now?",
                        options=(QuestionOption("Yes"), QuestionOption("No")),
                    ),
                ),
            )
        )
        for _ in range(20):
            await asyncio.sleep(0.01)
            if svc.pending_questions(sid):
                break
        qid = svc.pending_questions(sid)[0]
        # Touching the card on desktop extends the deadline cleanly.
        assert svc.touch_question(sid, qid) is True
        assert svc.resolve_question(sid, qid, option_index=0) is True
        await ask_task
        await asyncio.sleep(0.05)
        assert ch.sent == []
    finally:
        _stop_fake_run(svc, sid)
        await bridge.stop()


@pytest.mark.asyncio
async def test_single_choice_and_multi_select_and_wizard_via_telegram_buttons(
    tmp_path: Path,
) -> None:
    svc, sid = _svc(tmp_path)
    _start_fake_run(svc, sid)
    ch = _FakeChannel()
    router = TelegramCallbackRouter()
    bridge = TelegramQuestionBridge(
        svc,
        channel=lambda: ch,
        config=_cfg,
        router=router,
        settings=lambda: NotifySettings(telegram_questions=True, telegram_question_delay_s=0),
    )
    bridge.install()

    specs = (
        QuestionSpec(
            question="Pick targets",
            options=(
                QuestionOption("Web"),
                QuestionOption("Mobile"),
                QuestionOption("CLI"),
            ),
            kind=MULTI,
        ),
        QuestionSpec(
            question="Run tests?",
            options=(QuestionOption("Yes"), QuestionOption("No")),
        ),
    )
    try:
        ask_task = asyncio.create_task(svc.ask_questions(sid, specs))
        for _ in range(30):
            await asyncio.sleep(0.01)
            if ch.sent:
                break
        assert len(ch.sent) == 1
        first = ch.sent[0]
        assert "(1/2)" in first["text"]
        # Multi-select buttons: toggle 0 and 2, then confirm.
        opt0_cb = first["buttons"][0][0][1]
        opt2_cb = first["buttons"][2][0][1]
        confirm_cb = first["buttons"][3][0][1]
        assert len(opt0_cb.encode("utf-8")) <= 64

        toggled1 = await router.dispatch(opt0_cb, 42)
        assert toggled1.handled and toggled1.edit_buttons is not None
        assert "☑" in toggled1.edit_buttons[0][0][0]
        assert not ask_task.done()

        toggled2 = await router.dispatch(opt2_cb, 42)
        assert toggled2.handled and "☑" in toggled2.edit_buttons[2][0][0]  # type: ignore[index]

        confirmed = await router.dispatch(confirm_cb, 42)
        assert confirmed.handled and "(2/2)" in (confirmed.edit_text or "")
        assert confirmed.edit_buttons is not None

        # Step 2: single-choice button resolves the whole card.
        step2_yes_cb = confirmed.edit_buttons[0][0][1]
        final = await router.dispatch(step2_yes_cb, 42)
        assert final.handled and final.edit_buttons is None
        assert "✅" in (final.edit_text or "")

        answers = await asyncio.wait_for(ask_task, timeout=2.0)
        assert answers[0].option_indices == (0, 2)
        assert answers[1].option_index == 0
    finally:
        _stop_fake_run(svc, sid)
        await bridge.stop()


@pytest.mark.asyncio
async def test_reply_to_answers_coding_agent_deferred_question_and_rejects_non_owner(
    tmp_path: Path,
) -> None:
    svc, sid = _svc(tmp_path, surface="agent", title="Refactor API")
    ch = _FakeChannel()
    router = TelegramCallbackRouter()
    bridge = TelegramQuestionBridge(
        svc,
        channel=lambda: ch,
        config=_cfg,
        router=router,
        settings=lambda: NotifySettings(telegram_questions=True, telegram_question_delay_s=0),
    )
    bridge.install()

    # Emit a deferred jarvis-ask question_required on a coding agent session.
    sent_messages: list[str] = []

    async def fake_send(session_id: str, text: str, **_kw: Any) -> str:
        sent_messages.append(text)
        return "t2"

    svc.send = fake_send  # type: ignore[method-assign]
    await svc._emit(  # noqa: SLF001
        sid,
        make_event(
            "question_required",
            {
                "turn_id": "t1",
                "question_id": "q-def-1",
                "asker": "",
                "deferred": True,
                "questions": [
                    {
                        "question": "Which branch name?",
                        "options": [{"label": "feat/api"}, {"label": "fix/api"}],
                        "allow_custom": True,
                    }
                ],
            },
        ),
    )
    for _ in range(30):
        await asyncio.sleep(0.01)
        if ch.sent:
            break
    assert len(ch.sent) == 1
    msg_id = ch.sent[0]["id"]
    opt_cb = ch.sent[0]["buttons"][0][0][1]

    # Non-owner callback is rejected.
    rejected = await router.dispatch(opt_cb, 999)
    assert rejected.handled and rejected.edit_text is None
    assert bridge.open_questions() == ["q-def-1"]

    # Reply-to free text routes to the exact coding thread's deferred question!
    consumed = await bridge.try_answer_reply(msg_id, "feat/custom-branch")
    assert consumed is True
    assert bridge.open_questions() == []
    assert sent_messages and "feat/custom-branch" in sent_messages[0]
    assert ch.edited and "✅" in ch.edited[-1]["text"]
    await bridge.stop()


@pytest.mark.asyncio
async def test_desktop_answer_settles_already_sent_telegram_message(tmp_path: Path) -> None:
    svc, sid = _svc(tmp_path)
    _start_fake_run(svc, sid)
    ch = _FakeChannel()
    bridge = TelegramQuestionBridge(
        svc,
        channel=lambda: ch,
        config=_cfg,
        router=TelegramCallbackRouter(),
        settings=lambda: NotifySettings(telegram_questions=True, telegram_question_delay_s=0),
    )
    bridge.install()

    try:
        ask_task = asyncio.create_task(
            svc.ask_questions(
                sid,
                (
                    QuestionSpec(
                        question="Continue?",
                        options=(QuestionOption("Yes"), QuestionOption("No")),
                    ),
                ),
            )
        )
        for _ in range(30):
            await asyncio.sleep(0.01)
            if ch.sent:
                break
        qid = svc.pending_questions(sid)[0]
        assert svc.resolve_question(sid, qid, option_index=0) is True
        await ask_task
        for _ in range(30):
            await asyncio.sleep(0.01)
            if ch.plain_edited:
                break
        assert len(ch.plain_edited) == 1
        assert ch.plain_edited[0][1] == ch.sent[0]["id"]
    finally:
        _stop_fake_run(svc, sid)
        await bridge.stop()
