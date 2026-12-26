"""A tool-less utterance must not execute a guessed action."""

from __future__ import annotations

import pytest

from tests.fakes.fake_native_voice import FakeToolGateway, local_voice_like_provider
from tests.unit.live.test_background_tasks import _catalog, _in_call


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["Can you take care of that for me", "No", "Wait", "Tell me more"])
async def test_toolless_input_reaches_the_model_without_dispatch(tmp_path, text):
    gateway = FakeToolGateway(_catalog())
    session, wire = _in_call(local_voice_like_provider(), tmp_path, gateway)
    try:
        revision = session._tools.revision
        await session.handle_control({"type": "text_input", "text": text})
        assert session._tools.revision == revision + 1
        assert wire.calls == [("send_text", text)]
        assert gateway.calls == []
    finally:
        session._ledger.close()
