"""Seat-health bookkeeping for runner-reported provider fallback."""

from __future__ import annotations

from types import SimpleNamespace

from dodaios.agent_chat.seat_outcomes import observe_turn_finished
from dodaios.agent_chat.store import AgentChatStore
from dodaios.brain import seat_health as sh


def test_a_fallback_win_does_not_clear_the_spent_original_seat(monkeypatch) -> None:
    health = sh.SeatHealth()
    monkeypatch.setattr(sh, "get_seat_health", lambda: health)
    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(
            provider="openai", model="gpt", effort="", account_id="api-key", cwd="."
        )
        health.record_failure("openai", "", "insufficient_quota", model="gpt")
        health.record_failure("gemini", "", "transient quota", model="gemini-default")
        observe_turn_finished(
            SimpleNamespace(store=store),
            session.session_id,
            {
                "payload": {
                    "status": "done",
                    "provider": "gemini",
                    "model": "gemini-default",
                }
            },
        )
    finally:
        store.close()

    assert health.verdict("openai", "") is not None
    assert health.verdict("gemini", "") is None
