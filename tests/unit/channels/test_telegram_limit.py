"""Tests for two-step LLM picker in Telegram on token exhaustion and reply delivery."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from dodaios.agent_chat import lead, limit_resume
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.channels.base import ChannelMessage
from dodaios.channels.chat_bridge import ChannelChatBridge
from dodaios.channels.telegram_callbacks import TelegramCallbackRouter
from dodaios.channels.telegram_limit import TelegramLimitBridge
from dodaios.core.bus import EventBus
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
        self.plain_edited: list[tuple[int, int, str]] = []

    async def send_interactive(
        self, chat_id: int, text: str, buttons: Any = None, *, html_mode: bool = True
    ) -> int:
        mid = 200 + len(self.sent)
        self.sent.append({"id": mid, "chat_id": chat_id, "text": text, "buttons": buttons})
        return mid

    async def edit_message(self, chat_id: int, message_id: int, text: str) -> None:
        self.plain_edited.append((chat_id, message_id, text))


@pytest.mark.asyncio
async def test_two_step_provider_then_model_switch_and_resumed_reply_delivery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "Nelson")
    sess = svc.store.create_session(
        surface="jarvis",
        provider="claude-api",
        model="claude-opus-4-6",
        effort="",
        cwd=str(tmp_path),
    )
    sid = sess.session_id
    svc.store.save_pending_resume(
        {
            "id": "pend-1",
            "session_id": sid,
            "turn_id": "t-orig",
            "provider": "claude-api",
            "runner": "claude-cli",
            "seat": "",
            "model": "claude-opus-4-6",
            "resets_at": 1999999999.0,
            "decision": "wait",
            "status": "waiting",
            "question_id": "q-lim-1",
            "options": [],
        }
    )

    ch = _FakeChannel()
    router = TelegramCallbackRouter()
    bridge = TelegramLimitBridge(
        svc,
        channel=lambda: ch,
        config=_cfg,
        router=router,
        settings=lambda: NotifySettings(telegram_limit_picker=True, telegram_question_delay_s=30),
    )
    bridge.install()
    # Telegram-originated turn -> immediate Step 1 (0 s wait).
    bridge.mark_telegram_turn(sid, "t-orig", chat_id=42, language="pt")

    picker_payload = {
        "version": 1,
        "spent_provider": "claude-api",
        "other_account": {
            "account_id": "claude:second",
            "account_label": "Conta 2",
            "short": {"left_pct": 85, "resets_at": None, "severity": "normal"},
        },
        "providers": [
            {
                "provider": "claude-api",
                "label": "Claude",
                "current": True,
                "spent": True,
                "pickable": False,
            },
            {
                "provider": "openai-codex",
                "label": "OpenAI Codex",
                "account_id": "codex:default",
                "billing": "plan",
                "reading": "live",
                "short": {"left_pct": 90, "resets_at": None, "severity": "normal"},
                "weekly": {"left_pct": 65, "resets_at": None, "severity": "normal"},
                "spent": False,
                "pickable": True,
            },
            {
                "provider": "openai",
                "label": "OpenAI API",
                "account_id": "",
                "billing": "metered",
                "rate": {"input": 2.5, "output": 10.0},
                "reading": "unavailable",
                "spent": False,
                "pickable": True,
            },
        ],
    }
    await svc._emit(  # noqa: SLF001
        sid,
        make_event(
            "question_required",
            {
                "turn_id": "t-orig",
                "question_id": "q-lim-1",
                "deferred": True,
                "template": limit_resume.TEMPLATE,
                "questions": [{"question": "Limit reached", "options": []}],
                "limit_resume": {
                    "pending_id": "pend-1",
                    "provider": "claude-api",
                    "provider_label": "Claude",
                    "model": "claude-opus-4-6",
                    "model_label": "Opus 4.6",
                    "resets_at": "",
                    "picker": picker_payload,
                    "retry": False,
                },
            },
        ),
    )
    for _ in range(30):
        await asyncio.sleep(0.01)
        if ch.sent:
            break
    assert len(ch.sent) == 1
    step1 = ch.sent[0]
    assert "OpenAI Codex" in step1["text"] and "90%" in step1["text"]
    assert "Pago por uso" in step1["text"]
    all_cbs = [btn[1] for row in step1["buttons"] for btn in row]
    assert all(len(cb.encode("utf-8")) <= 64 for cb in all_cbs)

    # Step 2: tap OpenAI Codex provider button.
    codex_cb = next(cb for cb in all_cbs if cb.endswith(":p:1"))
    monkeypatch.setattr(
        limit_resume,
        "preview_decision",
        lambda *_a, **_k: _async_val(
            {
                "ok": True,
                "provider": "openai-codex",
                "provider_label": "OpenAI Codex",
                "account_id": "codex:default",
                "account_label": "Principal",
                "reading": "live",
                "short": {"left_pct": 90, "resets_at": None, "severity": "normal"},
                "weekly": {"left_pct": 65, "resets_at": None, "severity": "normal"},
                "models": [
                    {
                        "id": "gpt-5.3-codex",
                        "label": "GPT-5.3 Codex",
                        "suggested": True,
                        "limited": False,
                        "billing": "included",
                    },
                    {
                        "id": "gpt-5.2-codex",
                        "label": "GPT-5.2 Codex",
                        "suggested": False,
                        "limited": False,
                        "billing": "included",
                    },
                ],
            }
        ),
    )
    step2 = await router.dispatch(codex_cb, 42)
    assert step2.handled and step2.edit_buttons is not None
    assert "OpenAI Codex" in (step2.edit_text or "")
    assert "⭐ GPT-5.3 Codex" in step2.edit_buttons[0][0][0]

    # Confirm model switch.
    applied: list[dict[str, Any]] = []

    async def fake_answer(
        _s: Any, _sid: str, _pid: str, decision: dict[str, Any]
    ) -> dict[str, Any]:
        applied.append(decision)
        return {"ok": True, "decision": "switch"}

    monkeypatch.setattr(limit_resume, "answer_decision", fake_answer)
    model_cb = step2.edit_buttons[0][0][1]
    switched = await router.dispatch(model_cb, 42)
    assert switched.handled and switched.edit_buttons is None
    assert "✅" in (switched.edit_text or "")
    assert applied == [
        {
            "kind": "switch",
            "provider": "openai-codex",
            "model": "gpt-5.3-codex",
            "account_id": "codex:default",
        }
    ]

    # Continuation turn fires and delivers its answer back to Telegram!
    await svc._emit(  # noqa: SLF001
        sid, make_event("notice", {"kind": limit_resume.NOTICE_KIND, "turn_id": "t-resumed"})
    )
    await svc._emit(  # noqa: SLF001
        sid,
        make_event("assistant_text", {"turn_id": "t-resumed", "text": "Aqui está sua resposta."}),
    )
    await svc._emit(  # noqa: SLF001
        sid, make_event("turn_finished", {"turn_id": "t-resumed", "status": "done"})
    )
    for _ in range(30):
        await asyncio.sleep(0.01)
        if len(ch.sent) == 2:
            break
    assert len(ch.sent) == 2
    assert ch.sent[1]["chat_id"] == 42
    assert "Aqui está sua resposta." in ch.sent[1]["text"]
    await bridge.stop()


@pytest.mark.asyncio
async def test_chat_bridge_suppresses_generic_error_on_usage_limit_and_duplicate_cards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[ChannelMessage] = []

    class _Ch:
        name = "telegram"

        def __init__(self) -> None:
            self.q: asyncio.Queue[ChannelMessage] = asyncio.Queue()

        async def messages(self):
            while True:
                yield await self.q.get()

        async def send_message(self, msg: ChannelMessage) -> None:
            sent.append(msg)

    class _Mgr:
        def __init__(self, ch: _Ch) -> None:
            self._ch = ch

        def started(self) -> list[str]:
            return ["telegram"]

        def get(self, _name: str) -> _Ch:
            return self._ch

    async def fake_answer(
        _svc: Any, _text: str, *, report: Any = None, on_card: Any = None, **_kw: Any
    ) -> str:
        await on_card(lead.LeadCard("approval", "Run ls", []))
        report.status = "error"
        report.usage_limited = True
        return ""

    monkeypatch.setattr(lead, "answer_in_lead", fake_answer)
    ch = _Ch()
    bridge = ChannelChatBridge(
        bus=EventBus(),
        manager=_Mgr(ch),  # type: ignore[arg-type]
        get_chat_service=lambda: SimpleNamespace(
            pending_approvals=lambda _s: [], pending_questions=lambda _s: []
        ),
    )
    bridge.attach_telegram_bridges(
        handles_card=lambda kind: kind in ("approval", "question"),
        handles_limit=lambda: True,
    )
    bridge.start()
    await ch.q.put(
        ChannelMessage(
            session_id=uuid4(),
            kind="text",
            content="oi",
            metadata={"telegram_chat_id": 42, "friend_id": None},
        )
    )
    await asyncio.sleep(0.1)
    await bridge.stop()
    assert sent == []  # neither duplicate approval nor generic error was sent


async def _async_val(val: Any) -> Any:
    return val
