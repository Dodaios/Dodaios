"""Tests for multilingual natural hangup phrases and guaranteed telephony socket cleanup."""

from __future__ import annotations

from typing import Any

import pytest

from dodaios.speech.hangup import (
    HangupConfirmation,
    hangup_cancelled_reply,
    hangup_confirmation_question,
    user_asked_to_hang_up,
)
from dodaios.telephony.call import PhoneCall
from dodaios.telephony.constants import (
    CALL_COMPLETED,
    CALL_FAILED,
    CALL_IN_PROGRESS,
    CALL_NO_AUDIO,
)
from dodaios.telephony.status import TelephonyManager
from dodaios.ui.web.telephony_routes import _settle_media_call


@pytest.mark.parametrize(
    "phrase",
    [
        # English
        "that'll be all",
        "That'll be all, thanks.",
        "disconnect",
        "Please disconnect.",
        "hang up",
        # Portuguese
        "por hoje é só",
        "Por hoje é só, obrigado.",
        "pode desligar",
        "encerrar chamada",
        "encerrar a chamada",
        # German
        "das war alles",  # i18n-allow
        "auflegen",
        # Spanish
        "eso es todo",
        "colgar",
        "puedes colgar",
        # Chinese
        "就这样",
        "就这样吧。",
        "挂断",
        "挂断电话",
        "结束通话",
    ],
)
def test_multilingual_natural_hangup_phrases_recognized(phrase: str) -> None:
    assert user_asked_to_hang_up(phrase) is True


@pytest.mark.parametrize(
    "phrase",
    [
        "can you explain how to disconnect a USB drive?",
        "please tell me when the call started",
        "o que significa encerrar chamada no sistema?",
        "wie funktioniert das mit dem auflegen am telefon?",  # i18n-allow
        "我想知道怎么挂断蓝牙耳机",
    ],
)
def test_normal_questions_containing_hangup_words_do_not_trigger(phrase: str) -> None:
    assert user_asked_to_hang_up(phrase) is False


def test_chinese_hangup_confirmation_flow() -> None:
    confirm = HangupConfirmation()
    assert confirm.observe("就这样吧", turn=1) == "request"
    assert "挂断" in hangup_confirmation_question("zh-CN")
    confirm.arm(turn=1)
    assert confirm.observe("是的", turn=2) == "confirmed"

    confirm.arm(turn=3)
    assert confirm.observe("不用", turn=4) == "cancelled"
    assert "在线" in hangup_cancelled_reply("zh")


class _FakeSession:
    def __init__(self, *, fail_on_end: bool = False) -> None:
        self.fail_on_end = fail_on_end
        self.end_calls = 0

    async def handle_control(self, _msg: dict[str, Any]) -> None:
        return None

    async def end(self, *, reason: str = "") -> None:
        self.end_calls += 1
        if self.fail_on_end:
            raise RuntimeError(f"session end boom ({reason})")


class _FakeWebSocket:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def _make_call(*, any_audio: bool = False, fail_on_end: bool = False) -> PhoneCall:
    async def _send(_msg: dict[str, Any]) -> None:
        return None

    async def _hang_up() -> None:
        return None

    session = _FakeSession(fail_on_end=fail_on_end)
    call = PhoneCall(
        call_sid="CA_TEST_123",
        stream_sid="MZ_TEST_123",
        send=_send,
        hang_up=_hang_up,
        build_session=lambda **_kw: session,
    )
    call.session = session
    call._any_audio = any_audio
    return call


@pytest.mark.asyncio
async def test_phone_call_end_never_leaves_in_progress() -> None:
    call = _make_call(any_audio=True)
    await call.end(reason="unexpected", status=CALL_IN_PROGRESS)
    assert call.ended is True
    assert call.status == CALL_COMPLETED


@pytest.mark.asyncio
async def test_phone_call_on_socket_closed_recovers_if_end_raises() -> None:
    call = _make_call(any_audio=True)

    async def _broken_end(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("teardown explosion")

    call.end = _broken_end  # type: ignore[method-assign]
    await call.on_socket_closed(crashed=False)

    assert call.ended is True
    assert call.status == CALL_COMPLETED
    assert call.status != CALL_IN_PROGRESS


@pytest.mark.asyncio
async def test_settle_media_call_always_leaves_in_progress_and_unregisters() -> None:
    mgr = TelephonyManager()
    ws = _FakeWebSocket()
    call = _make_call(any_audio=True, fail_on_end=True)
    mgr.register_active(call.call_sid, call)

    await _settle_media_call(
        ws,  # type: ignore[arg-type]
        mgr,
        call,
        call_sid=call.call_sid,
        started_at=100.0,
        record_status=CALL_IN_PROGRESS,
        crashed=False,
    )

    assert call.ended is True
    assert call.status == CALL_COMPLETED
    assert mgr.active_session(call.call_sid) is None
    recent = mgr.recent_calls(limit=5)
    assert len(recent) == 1
    assert recent[0]["status"] == CALL_COMPLETED
    assert ws.closed is True


@pytest.mark.asyncio
async def test_settle_media_call_with_none_call_never_records_in_progress() -> None:
    mgr = TelephonyManager()
    ws = _FakeWebSocket()

    await _settle_media_call(
        ws,  # type: ignore[arg-type]
        mgr,
        None,
        call_sid="CA_EARLY_DROP",
        started_at=100.0,
        record_status=CALL_IN_PROGRESS,
        crashed=False,
    )

    recent = mgr.recent_calls(limit=5)
    assert len(recent) == 1
    assert recent[0]["status"] == CALL_NO_AUDIO
    assert ws.closed is True

    ws2 = _FakeWebSocket()
    await _settle_media_call(
        ws2,  # type: ignore[arg-type]
        mgr,
        None,
        call_sid="CA_CRASH_DROP",
        started_at=100.0,
        record_status=CALL_IN_PROGRESS,
        crashed=True,
    )
    statuses = {r["call_sid"]: r["status"] for r in mgr.recent_calls(limit=5)}
    assert statuses["CA_CRASH_DROP"] == CALL_FAILED
