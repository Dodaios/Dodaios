"""Build must keep ownership of the approved steps across runner attempts."""

import asyncio

import pytest

from dodaios.agent_chat import service, turn_prompts
from dodaios.agent_chat.events import make_event, plan_update_events
from dodaios.agent_chat.store import AgentChatStore


@pytest.mark.parametrize(
    "case",
    ["progress", "stalled", "complete", "question", "typed", "failed", "cancelled", "limit"],
)
async def test_build_continuation(tmp_path, monkeypatch, case):
    svc = service.AgentChatService(AgentChatStore(":memory:"))
    session = svc.create_session(
        provider="openai-codex",
        cwd=str(tmp_path),
        surface="agent",
        permission_mode="auto" if case == "typed" else "plan",
    )
    sid = session.session_id
    calls = []

    async def run(handle, prompt, *args, **kwargs):
        calls.append(handle.turn_id)
        if len(calls) > 1:
            assert handle.continuation
            assert "existing permissions" in prompt
        done = len(calls) if case in {"progress", "limit"} else 1
        titles = ["Build", "Test", "Verify"]
        if case == "limit":
            titles.extend(["Review", "Document"])
        steps = [
            {"step": title, "status": "completed" if i < done or case == "complete" else "pending"}
            for i, title in enumerate(titles)
        ]
        for event in plan_update_events(handle.turn_id, f"p{len(calls)}", steps):
            await handle.emit(event)
        text = "Which account?" if case == "question" else "Progress recorded."
        await handle.emit(make_event("assistant_text", {"text": text, "turn_id": handle.turn_id}))
        await handle.emit(
            make_event(
                "turn_finished",
                {
                    "turn_id": handle.turn_id,
                    "status": {"failed": "error", "cancelled": "cancelled"}.get(case, "done"),
                    "usage": {"output_tokens": 2},
                },
            )
        )

    monkeypatch.setattr(service, "run_cli_turn", run)
    events = svc.subscribe(sid)
    if case == "typed":
        await svc.send(sid, turn_prompts.PLAN_GO_AHEAD)
    else:
        for kind, data in [
            ("turn_started", {}),
            ("assistant_text", {"text": "1. Build\n2. Test\n3. Verify"}),
            ("turn_finished", {"status": "done"}),
        ]:
            await svc._emit(sid, make_event(kind, {"turn_id": "plan", **data}))
        await svc._open_turn_prompts(sid, "plan", "codex-cli")
        assert await svc.resolve_turn_plan(sid, "plan", "build")
    async with asyncio.timeout(10):
        while True:
            event = await events.get()
            if event["kind"] == "turn_finished" and event["payload"]["turn_id"] != "plan":
                break
    assert len(calls) == {"progress": 3, "stalled": 2, "limit": 4}.get(case, 1)
    assert len(set(calls)) == 1
    (finish,) = [
        e["payload"]
        for e in svc.store.list_events(sid)
        if e["kind"] == "turn_finished" and e["payload"]["turn_id"] == calls[0]
    ]
    expected = "error" if case in {"stalled", "failed", "limit"} else "done"
    assert finish["status"] == ("cancelled" if case == "cancelled" else expected)
    assert finish["usage"]["output_tokens"] == 2 * len(calls)
    if case == "stalled":
        assert "plan" in finish["error"].lower()
