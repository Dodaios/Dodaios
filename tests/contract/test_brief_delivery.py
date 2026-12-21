"""A checked work order stays whole through the chat service, queue and restart."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from dodaios.agent_chat import send_queue
from tests.contract.test_brief_pipeline_handoff import SAID, STRONG, _create
from tests.contract.test_workspace_chat_threads import Rig, rig  # noqa: F401


@pytest.mark.parametrize("computer", ["cloud", "another-computer"])
async def test_remote_target_cannot_contribute_local_folder_evidence(
    rig: Rig, computer: str,  # noqa: F811
):
    folder = rig.workspace.folder
    service = rig.service
    session = service.store.create_session(
        provider="openai-codex", model="", effort="", cwd=folder, surface="agent",
        computer_id=computer,
    )
    threads = rig.orchestrator.threads
    assert threads.recipient(session.session_id).folder == ""
    assert threads._policy_for(session, "Inspect this project", "job") == ({}, "")
    pane = rig.workspace.terminals[0]
    place = {"workspace_id": rig.workspace.id, "folder": folder}
    assert rig.registry.local_brief_folder(place, pane) == folder
    pane.computer_id = computer
    assert rig.registry.local_brief_folder(place, pane) == ""
    assert rig.registry.local_brief_folder(place) == ""


@pytest.mark.parametrize("route", ["steer", "queue-steer", "restart", "edit-restart"])
async def test_checked_order_matches_the_recipient_message(
    rig: Rig, briefs_on, monkeypatch, route: str,  # noqa: F811
):
    service = rig.service
    service.hold = asyncio.Event()
    monkeypatch.setattr(send_queue, "_POLL_S", 0.005)
    first = await _create(rig, STRONG)
    await asyncio.wait_for(service.runner_started.wait(), timeout=5)
    target = first["agents"][0]["terminal_id"]
    sid = target.removeprefix("thread:")
    steered: list[str] = []

    async def accept(text: str) -> bool:
        steered.append(text)
        return True

    service._set_steerer(sid, service._running[sid].turn_id, accept)
    shown = "Also test the slow connection with a large file."
    try:
        response = await rig.orchestrator.run({
            "action": "send", "terminal_id": target, "prompt": shown,
            "request_id": uuid4().hex, "_person_words": SAID,
            "while_busy": "steer" if route == "steer" else "queue",
        })
        assert response.get("brief"), response
        if route == "steer":
            assert response["status"] == "accepted"
        else:
            assert response["status"] == "queued", response
            queue_id = response["queue_id"]
            assert send_queue.queue_state(service, sid)["items"] == [
                {"queue_id": queue_id, "text": shown}
            ]
            if route == "queue-steer":
                assert await send_queue.steer_waiting(service, sid, queue_id)
                assert not await send_queue.steer_waiting(service, sid, queue_id)
            else:
                if route == "edit-restart":
                    shown = "Only check the timeout."
                    assert await send_queue.edit_waiting(service, sid, queue_id, shown)
                assert await send_queue.detach_all(service) == 1
                assert await send_queue.recover_waiting(service) == 1
                assert await send_queue.recover_waiting(service) == 0
    finally:
        service.hold.set()
        await rig.settle()

    delivered = steered + [text for _, text in service.prompts[1:]]
    [sent] = delivered
    messages = [
        event["payload"] for event in service.store.list_events(sid)
        if event["kind"] == "user_message"
    ]
    assert len(messages) == 2
    assert messages[-1]["text"] == sent
    assert messages[-1]["author"]
    if route == "edit-restart":
        assert sent == shown
    else:
        assert messages[-1]["typed"] == shown
        assert sent.count(shown) == sent.count(SAID) == 1
