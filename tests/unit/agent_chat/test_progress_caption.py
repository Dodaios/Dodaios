"""The model's public activity caption must be separate from any transcript."""

from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.lead_turn_contract import LeadPreTurn
from dodaios.agent_chat.progress_caption import GUIDE, ProgressCaption
from dodaios.agent_chat.turn_completion import TurnCompletion


def event(kind: str, **payload: Any) -> dict[str, Any]:
    return make_event(kind, {"turn_id": "t", "message_id": "m", **payload})


def action() -> dict[str, Any]:
    return event("tool_call", name="read", input={"path": "private"}, call_id="a")


def test_guide_only_frames_normal_cli_turns() -> None:
    assert GUIDE in LeadPreTurn("task").apply("task")
    assert LeadPreTurn("/help").apply("/help") == "/help"


@pytest.mark.parametrize(
    "caption", ["Mails durchsuchen", "Check schedule", "Zugpreise vergleichen", "予定を確認"]
)
def test_all_token_boundaries_and_finished_snapshot(caption: str) -> None:
    raw = f"[[progress:{caption}]]\nHere is a public message."
    for split in range(len(raw) + 1):
        progress = ProgressCaption()
        shown = ""
        for chunk in (raw[:split], raw[split:]):
            result = progress.filter_event(event("text_delta", text=chunk))
            if result:
                shown += result["payload"]["text"]
        assert shown.strip() == "Here is a public message."
        call = progress.filter_event(action())
        assert call and call["payload"]["progress_caption"] == caption
        assert call["payload"]["input"] == {"path": "private"}
        snapshot = progress.filter_event(event("assistant_text", text=raw))
        assert snapshot and snapshot["payload"]["text"] == shown.strip()
        other = action()
        assert progress.filter_event(other) is other


@pytest.mark.parametrize(
    "invalid",
    [
        "an example of a long explanation",
        "read_file",
        "https://example.test",
        "password=secret",
        "file.txt",
        "[credential SECRET]",
        "user@example.org",
        "abc123",
        "ABCDEFSECRET",
        "search\u202e files",
        "a" * 300,
    ],
)
def test_invalid_metadata_never_falls_back_to_tool_data(invalid: str) -> None:
    progress = ProgressCaption()
    raw = f"[[progress:{invalid}]]\nVisible"
    result = progress.filter_event(event("assistant_text", text=raw))
    assert result and result["payload"]["text"] == "Visible"
    call = action()
    assert progress.filter_event(call) is call


def test_only_public_lead_prefix_can_prime_a_tool() -> None:
    progress = ProgressCaption()
    raw = "[[progress:Check fares]]"
    for other in (
        event("reasoning_delta", text=raw),
        event("reasoning", text=raw),
        event("assistant_text", text=raw, fast_ack=True),
        event("assistant_text", text=raw, agent_id="child"),
        event("assistant_text", text="Example: " + raw),
        event("tool_result", output=raw),
    ):
        assert progress.filter_event(other) is other
    call = action()
    assert progress.filter_event(call) is call
    assert progress.filter_event(event("assistant_text", text=raw)) is None
    progress.filter_event(event("turn_finished"))
    assert progress.filter_event(call) is call


def test_malformed_header_preserves_the_following_reply() -> None:
    progress = ProgressCaption()
    raw = "[[progress:broken\nThe answer."
    result = progress.filter_event(event("assistant_text", text=raw))
    assert result and result["payload"]["text"] == "The answer."
    call = action()
    assert progress.filter_event(call) is call


async def test_lead_completion_separates_public_copy_before_the_normal_event_sink() -> None:
    events: list[dict[str, Any]] = []

    async def emit(ev: dict[str, Any]) -> None:
        events.append(ev)

    handle = SimpleNamespace(emit=emit, progress_guide="", output_language="en")
    gate = TurnCompletion(None, handle, "Find the fares", lead=True, allow_correction=False)
    assert handle.progress_guide == GUIDE
    await gate.emit(event("assistant_text", text="[[progress:Compare fares]]\nOn it."))
    await gate.emit(action())
    assert gate.last_text == events[0]["payload"]["text"] == "On it."
    assert events[0]["payload"]["progress_caption"] == "Compare fares"
    assert events[1]["payload"]["progress_caption"] == "Compare fares"
    assert len(events) == 2
