"""Archived requests remain available without masquerading as the current turn."""

import json
from types import SimpleNamespace

import pytest

from dodaios.core.live_config import LiveConfig
from dodaios.core.live_limits import (
    BRIEF_TOKENS,
    HISTORY_TOKENS,
    START_TOKENS,
    clip_middle,
    estimated_tokens,
)
from dodaios.live.recovery import (
    HISTORY_CONTEXT_RULE,
    REASONING_HISTORY_TOKENS,
    seed_messages,
)
from dodaios.live.subscription import SubscriptionLiveVoiceSession
from dodaios.plugins.realtime.openai_subscription_live import (
    MAX_HISTORY_BYTES,
    _session_config,
)
from dodaios.live.config import build_backend_config, build_session_config


def transcript(messages):
    assert len(messages) == 1
    assert messages[0]["role"] == "assistant"
    assert messages[0]["content"][0]["type"] == "output_text"
    header, data = messages[0]["content"][0]["text"].split("\n", 1)
    assert "not new requests" in header
    return json.loads(data)


def test_unanswered_agent_request_is_not_replayed_as_a_user_turn():
    previous = "Prompt the Codex agent in the Computer Use workspace."
    seed = seed_messages([
        {"role": "user", "delta": "When should I post?"},
        {"role": "assistant", "delta": "Try the afternoon."},
        {"role": "user", "delta": previous},
    ], [])
    assert transcript(seed)[-1] == {"role": "user", "text": previous}
    current = {"role": "user", "content": [{"type": "input_text", "text": "What's up?"}]}
    assert [message for message in [*seed, current] if message["role"] == "user"] == [current]


def test_explicit_followup_keeps_previous_facts_speakers_and_tool_receipts():
    seed = seed_messages([
        {"role": "user", "delta": "Use the blue "},
        {"role": "user", "delta": "folder."},
        {"role": "assistant", "delta": "The folder is ready."},
    ], [{"tool": "create_folder", "result": {"success": True}}])
    history = transcript(seed)
    assert history[:2] == [
        {"role": "user", "text": "Use the blue folder."},
        {"role": "assistant", "text": "The folder is ready."},
    ]
    assert "create_folder" in history[-1]["text"]
    assert '"success": true' in history[-1]["text"]


@pytest.mark.parametrize("text", ["x", '\\"\n\t', "\U0001f419\u00e9\u4e2d"])
def test_large_history_preserves_framing_valid_json_and_token_budget(text):
    fragments = [
        {"role": "user" if i % 2 else "assistant", "delta": text * 4000 + f" end-{i}"}
        for i in range(40)
    ]
    seed = seed_messages(fragments, [])
    history = transcript(seed)
    assert estimated_tokens(seed[0]["content"][0]["text"]) <= HISTORY_TOKENS
    assert history[-1]["text"].endswith("end-39")
    assert all(message["role"] in {"user", "assistant"} for message in history)


@pytest.mark.parametrize("text", ["word ", '\\"\n\t', "\U0001f419\u00e9\u4e2d"])
def test_the_subscription_call_receives_the_whole_seed(text):
    """The call route cut the one history item to its first 800 characters.

    Only the oldest lines were left, so a call never knew what the chat had
    just been about (live 2026-11-30).
    """
    fragments = [
        {"role": "user" if i % 2 else "assistant", "delta": text * 400 + f" end-{i}"}
        for i in range(40)
    ]
    seed = seed_messages(fragments, [])
    wire = _session_config({"input": seed})["initial_items"]
    assert wire == seed
    assert transcript(wire)[-1]["text"].endswith("end-39")


def test_an_oversized_history_item_keeps_its_newest_text():
    item = {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "old " * MAX_HISTORY_BYTES + "newest"}],
    }
    (kept,) = _session_config({"input": [item]})["initial_items"]
    assert kept["content"][0]["text"].endswith("newest")
    assert len(kept["content"][0]["text"].encode("utf-8")) <= MAX_HISTORY_BYTES


@pytest.mark.parametrize("text", ["word ", '\\"\n\t', "\U0001f419\u00e9\u4e2d"])
@pytest.mark.parametrize("length", [10, 20_000])
def test_the_subscription_call_is_told_who_it_is_within_the_start_limit(
    text, length
):
    """The route does not follow ``instructions``; the model said it was ChatGPT."""
    brief = "YOUR NAME IS GEORGE. " + text * length + " Delegate what needs tools."
    call = SimpleNamespace(_base_session_config={"instructions": brief})
    room = SubscriptionLiveVoiceSession._history_tokens(call)  # type: ignore[arg-type]
    fragments = [
        {"role": "user" if i % 2 else "assistant", "delta": text * 400 + f" end-{i}"}
        for i in range(200)
    ]
    history = seed_messages(fragments, [], max_tokens=room)
    developer, *rest = _session_config(
        {"instructions": brief, "input": history}
    )["initial_items"]
    assert developer["role"] == "developer"
    told = developer["content"][0]["text"]
    assert told.startswith("YOUR NAME IS GEORGE.")
    assert "Delegate what needs tools." in told[-300:]
    assert "ChatGPT" in told[-100:]
    assert rest == history
    sizes = [estimated_tokens(item["content"][0]["text"]) for item in (developer, *rest)]
    assert sum(sizes) <= START_TOKENS


def test_a_first_call_without_history_is_still_told_who_it_is():
    (developer,) = _session_config({"instructions": "YOUR NAME IS GEORGE."})["initial_items"]
    assert developer["role"] == "developer"
    assert developer["content"][0]["type"] == "input_text"
    assert developer["content"][0]["text"].startswith("YOUR NAME IS GEORGE.")
    assert "initial_items" not in _session_config({})


def test_a_short_brief_is_not_changed():
    assert clip_middle("short", BRIEF_TOKENS) == "short"


def test_one_long_answer_leaves_room_for_the_messages_around_it():
    history = transcript(seed_messages([
        {"role": "user", "delta": "The trip goes to Lisbon."},
        {"role": "assistant", "delta": "long answer " * 5000},
        {"role": "user", "delta": "Thanks."},
    ], []))
    assert [message["role"] for message in history] == ["user", "assistant", "user"]
    assert history[0]["text"] == "The trip goes to Lisbon."


def test_the_summary_survives_a_long_tail_and_comes_first():
    history = transcript(seed_messages([
        {"role": "user", "delta": "Summary: we plan a trip. " + "x" * 9000, "summary": True},
        *(
            {"role": "user" if i % 2 else "assistant", "delta": "talk " * 300 + f"end-{i}"}
            for i in range(60)
        ),
    ], []))
    assert history[0]["text"].startswith("Summary: we plan a trip.")
    assert history[-1]["text"].endswith("end-59")


def test_the_reasoning_model_sees_further_back_than_the_speaking_model():
    fragments = [
        {"role": "user" if i % 2 else "assistant", "delta": "talk " * 100 + f"end-{i}"}
        for i in range(80)
    ]
    spoken = transcript(seed_messages(fragments, []))
    reasoning = transcript(seed_messages(fragments, [], max_tokens=REASONING_HISTORY_TOKENS))
    assert len(reasoning) > len(spoken) > 10


def test_empty_history_adds_no_synthetic_turn():
    assert seed_messages([], []) == []


@pytest.mark.parametrize("auth_mode", ["api_key", "chatgpt_subscription"])
def test_voice_and_reasoning_share_current_request_priority(auth_mode):
    config = LiveConfig(
        configured=True, backend_model="test-model", auth_mode=auth_mode,
        subscription_backend_model="test-model",
    )
    voice = build_session_config(config, language="auto", tools=[])
    backend = build_backend_config(config, language="auto", tools=[])
    assert HISTORY_CONTEXT_RULE in voice["instructions"]
    assert HISTORY_CONTEXT_RULE in backend["instructions"]
