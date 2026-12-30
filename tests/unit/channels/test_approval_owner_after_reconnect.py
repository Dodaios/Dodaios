"""After a live reconnect the approval buttons follow the channel's new owner."""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

import dodaios.core.config as config_module
from dodaios.channels.manager import ChannelContext, ChannelManager
from dodaios.channels.telegram import TelegramChannel
from dodaios.core.bus import EventBus
from dodaios.marketplace.channel_runtime import apply_channel_live
from dodaios.notify import wiring
from tests.unit.channels.test_telegram_approvals import _close, _open_card, _service


@pytest.mark.parametrize("before", ["allowed_user_ids = [111]", ""], ids=["changed", "first"])
async def test_only_the_new_owner_gets_and_answers_the_request(monkeypatch, tmp_path, before):
    toml = tmp_path / "jarvis.toml"
    monkeypatch.setattr(config_module, "resolve_config_path", lambda *_a, **_kw: toml)
    toml.write_text(f"[integrations.telegram]\n{before}\n", encoding="utf-8")
    at_start = config_module.load_config()

    async def start(self):
        self._app = NS(bot=NS(send_message=AsyncMock(return_value=NS(message_id=5))))

    monkeypatch.setattr(TelegramChannel, "start", start)
    monkeypatch.setattr(TelegramChannel, "stop", AsyncMock())
    manager = ChannelManager(
        ChannelContext(bus=EventBus(), config={"telegram_config": at_start.integrations.telegram})
    )
    manager._loaded = True
    manager._classes["telegram"] = TelegramChannel
    await manager.start("telegram")
    state = NS(channel_manager=manager, channel_chat_bridge=None)
    svc, sid = _service(tmp_path)
    monkeypatch.setattr(wiring, "_telegram_bridge", None)
    monkeypatch.setattr(wiring, "_attach_urgent_calls", lambda *_a: None)
    wiring.attach_chat_service(svc, app_state=state, cfg=at_start)

    toml.write_text("[integrations.telegram]\nallowed_user_ids = [222]  # new owner\n",
                    encoding="utf-8")
    assert await apply_channel_live(state, "telegram")
    channel = manager.get("telegram")

    def press(uid):
        return NS(callback_query=NS(
            data=f"apr:a:{approval_id}", from_user=NS(id=uid), message=None,
            answer=AsyncMock(), edit_message_text=AsyncMock(),
        ))

    waiting, approval_id = await _open_card(svc, sid)
    try:
        await asyncio.sleep(0.1)
        sent = [c.kwargs["chat_id"] for c in channel._app.bot.send_message.await_args_list]
        assert sent == [222]
        await channel._on_callback_query(press(111), None)
        await asyncio.sleep(0.05)
        assert not waiting.done(), "the former owner approved a command"
        await channel._on_callback_query(press(222), None)
        assert await asyncio.wait_for(waiting, 2) == "allow"
    finally:
        waiting.cancel()
        _close(svc, sid)
