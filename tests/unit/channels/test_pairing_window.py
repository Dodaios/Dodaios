"""Who may claim an empty allowlist: the first private message of a short window, once.

The same rules hold for all four channels that pair on first contact.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from dodaios.channels.base import FIRST_CONTACT_PAIRING_WINDOW_S
from dodaios.channels.discord import DiscordChannel
from dodaios.channels.slack import SlackChannel
from dodaios.channels.telegram import TelegramChannel
from dodaios.channels.whatsapp import WhatsAppChannel, WhatsAppConfig, load_whatsapp_config
from dodaios.core import config_writer
from dodaios.core.bus import EventBus
from dodaios.core.config import DiscordConfig, SlackChannelConfig, TelegramConfig


async def _telegram(_tmp):
    ch = TelegramChannel(EventBus(), TelegramConfig(enabled=True))

    async def send(age_s=0.0):
        user = NS(id=666, username="x", full_name="X", language_code="en")
        date = datetime.fromtimestamp(time.time() - age_s, UTC)
        chat = NS(id=666, type="private")
        await ch._on_telegram_msg(
            NS(message=NS(text="hi", chat=chat, from_user=user, date=date)), None
        )

    return send, lambda: ch._cfg.allowed_user_ids


async def _discord(_tmp):
    ch = DiscordChannel(EventBus(), DiscordConfig(enabled=True))

    async def send(age_s=0.0):
        await ch._on_discord_message(
            NS(
                author=NS(id=666, name="x", bot=False),
                guild=None,
                channel=NS(id=5),
                content="hi",
                mentions=[],
                created_at=datetime.fromtimestamp(time.time() - age_s, UTC),
            )
        )

    return send, lambda: ch._cfg.allowed_user_ids


async def _slack(_tmp):
    api = NS(call=AsyncMock(return_value={}))
    ch = SlackChannel(EventBus(), SlackChannelConfig(enabled=True), api=api)

    async def send(age_s=0.0):
        await ch._handle_event(
            {
                "type": "message",
                "channel_type": "im",
                "channel": "D0OTHERDM1",
                "user": "U0OTHER001",
                "text": "hi",
                "ts": f"{time.time() - age_s:.6f}",
            }
        )

    return send, lambda: ch.owner_ids


async def _whatsapp(tmp):
    ch = WhatsAppChannel(EventBus(), WhatsAppConfig(enabled=True), config_path=tmp / "w.json")

    async def send(age_s=0.0):
        await ch._on_bridge_message(
            {
                "from": "stranger@s.whatsapp.net",
                "text": "hi",
                "private": True,
                "ts": int((time.time() - age_s) * 1000),
            }
        )

    return send, lambda: [ch.config.owner_jid] if ch.config.owner_jid else []


CHANNELS = [_telegram, _discord, _slack, _whatsapp]


@pytest.fixture
def toml(tmp_path, monkeypatch):
    path = tmp_path / "jarvis.toml"
    path.write_text("", encoding="utf-8")
    monkeypatch.setenv("JARVIS_CONFIG", str(path))
    return path


@pytest.mark.parametrize("build", CHANNELS)
@pytest.mark.parametrize(
    ("slept_s", "age_s", "claimed"),
    [
        (0.0, 0.0, True),
        # Linux and macOS stop the monotonic clock while the computer sleeps.
        (FIRST_CONTACT_PAIRING_WINDOW_S + 60, 0.0, False),
        # Kept by the chat service from before the channel came up.
        (0.0, 300.0, False),
    ],
    ids=["in time", "after a sleep", "an old message"],
)
async def test_only_a_message_of_the_window_claims(
    build, slept_s, age_s, claimed, tmp_path, monkeypatch, toml
):
    send, owners = await build(tmp_path)
    wall = time.time
    monkeypatch.setattr(time, "time", lambda: wall() + slept_s)
    await send(age_s)
    assert bool(owners()) is claimed


@pytest.mark.parametrize(
    ("build", "name", "owner"),
    [(_telegram, "telegram", 111), (_discord, "discord", 111), (_slack, "slack", "U0OWNER001")],
)
async def test_a_running_channel_cannot_be_claimed_once_an_owner_is_saved(
    build, name, owner, tmp_path, toml
):
    """The connect saves the owner first and reloads the running channel after that."""
    send, owners = await build(tmp_path)
    config_writer._set_integration_values(name, {"allowed_user_ids": [owner]})
    await send()
    assert owners() == []
    assert "666" not in toml.read_text() and "U0OTHER001" not in toml.read_text()


async def test_a_damaged_whatsapp_file_does_not_reopen_the_owners_seat(tmp_path, monkeypatch):
    monkeypatch.setenv("DODAIOS_WHATSAPP_ENABLED", "1")
    path = tmp_path / "whatsapp.json"
    path.write_text('{"enabled": true, "owner_jid": "owner@s.whats', encoding="utf-8")
    ch = WhatsAppChannel(EventBus(), load_whatsapp_config(path), config_path=path)
    await ch._on_bridge_message(
        {"from": "x@s.whatsapp.net", "text": "hi", "private": True, "ts": time.time() * 1000}
    )
    assert ch.config.owner_jid == ""
    assert "owner@s.whats" in path.read_text(encoding="utf-8")
