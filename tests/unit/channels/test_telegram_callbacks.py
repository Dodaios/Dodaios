"""Tests for Telegram callback router, short tokens, reply metadata and commands."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from dodaios.channels.telegram import TelegramChannel
from dodaios.channels.telegram_callbacks import (
    MAX_CALLBACK_BYTES,
    CallbackOutcome,
    ShortTokenStore,
    TelegramCallbackRouter,
    safe_callback_data,
)
from dodaios.core.bus import EventBus
from dodaios.core.config import TelegramConfig


@pytest.fixture(autouse=True)
def _owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DODAIOS_TELEGRAM_OWNER_ID", "42")


def test_short_token_store_ttl_and_eviction() -> None:
    now = [100.0]
    store = ShortTokenStore(ttl_s=10.0, max_entries=2, clock=lambda: now[0])
    t1 = store.issue({"id": 1})
    t2 = store.issue({"id": 2})
    assert store.get(t1) == {"id": 1}
    assert store.update(t1, extra="ok") is True
    assert store.get(t1) == {"id": 1, "extra": "ok"}

    # Evicts oldest when exceeding max_entries.
    t3 = store.issue({"id": 3})
    assert store.get(t1) is None
    assert store.get(t2) == {"id": 2}
    assert store.get(t3) == {"id": 3}

    # Expires after TTL.
    now[0] += 11.0
    assert store.get(t2) is None
    assert len(store) == 0


def test_safe_callback_data_enforces_64_byte_cap() -> None:
    ok = safe_callback_data("lim:", "deadbeef", "m:12")
    assert len(ok.encode("utf-8")) <= MAX_CALLBACK_BYTES
    with pytest.raises(ValueError, match="64 bytes"):
        safe_callback_data("lim:", "a" * 40, "b" * 40)


@pytest.mark.asyncio
async def test_router_dispatches_and_isolates_errors() -> None:
    router = TelegramCallbackRouter()
    seen: list[tuple[str, int | None]] = []

    async def handle_q(data: str, uid: int | None) -> CallbackOutcome:
        seen.append((data, uid))
        return CallbackOutcome(handled=True, toast="Saved")

    async def handle_boom(_data: str, _uid: int | None) -> CallbackOutcome:
        raise RuntimeError("boom")

    router.register("q:", handle_q)
    router.register("lim:", handle_boom)

    out = await router.dispatch("q:abcd1234:o:0", 42)
    assert out.handled and out.toast == "Saved"
    assert seen == [("q:abcd1234:o:0", 42)]

    err = await router.dispatch("lim:abcd1234:w", 42)
    assert err.handled and err.toast == ""

    unknown = await router.dispatch("other:1", 42)
    assert not unknown.handled


@pytest.mark.asyncio
async def test_telegram_channel_captures_reply_id_and_handles_commands() -> None:
    ch = TelegramChannel(bus=EventBus(), config=TelegramConfig(enabled=True))
    bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=77)))
    ch._app = SimpleNamespace(bot=bot)  # noqa: SLF001

    # /start respects pt language_code.
    start_update = SimpleNamespace(
        message=SimpleNamespace(
            text="/start",
            chat=SimpleNamespace(id=42, type="private"),
            from_user=SimpleNamespace(
                id=42, username="g", full_name="Gabriel", language_code="pt-BR"
            ),
        )
    )
    await ch._on_telegram_msg(start_update, None)  # noqa: SLF001
    assert bot.send_message.await_count == 1
    assert "/tokens" in bot.send_message.call_args.kwargs["text"]

    # /tokens invokes on_command hook.
    ch.on_command = AsyncMock(return_value="Anthropic: 100%")
    tokens_update = SimpleNamespace(
        message=SimpleNamespace(
            text="/tokens",
            chat=SimpleNamespace(id=42, type="private"),
            from_user=SimpleNamespace(
                id=42, username="g", full_name="Gabriel", language_code="pt-BR"
            ),
        )
    )
    await ch._on_telegram_msg(tokens_update, None)  # noqa: SLF001
    ch.on_command.assert_awaited_once_with("/tokens", 42, "pt")
    assert "Anthropic: 100%" in bot.send_message.call_args.kwargs["text"]

    # Reply-to message captures telegram_reply_to_message_id.
    reply_update = SimpleNamespace(
        message=SimpleNamespace(
            text="Use option B",
            chat=SimpleNamespace(id=42, type="private"),
            from_user=SimpleNamespace(
                id=42, username="g", full_name="Gabriel", language_code="pt-BR"
            ),
            reply_to_message=SimpleNamespace(message_id=999),
        )
    )
    await ch._on_telegram_msg(reply_update, None)  # noqa: SLF001
    queued = await ch._inbox.get()  # noqa: SLF001
    assert queued.metadata["telegram_reply_to_message_id"] == 999
