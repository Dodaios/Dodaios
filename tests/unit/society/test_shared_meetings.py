"""Tests for bounded shared multi-agent meetings with explicit silence."""
from __future__ import annotations

import pytest

from dodaios.society.meetings import MEETING_PASS
from dodaios.society.shared_meetings import (
    DEFAULT_SILENCE_TOKEN,
    MeetingContribution,
    SharedMeetingConfig,
    SharedMeetingSession,
    is_explicit_silence,
)


def test_is_explicit_silence_recognizes_tokens_and_punctuation() -> None:
    cfg = SharedMeetingConfig()
    assert is_explicit_silence(DEFAULT_SILENCE_TOKEN, cfg) is True
    assert is_explicit_silence(f"  {DEFAULT_SILENCE_TOKEN}.  ", cfg) is True
    assert is_explicit_silence(MEETING_PASS, cfg) is True
    assert is_explicit_silence("", cfg) is True
    assert is_explicit_silence("We should pin the schema version.", cfg) is False

    no_silence = SharedMeetingConfig(allow_explicit_silence=False)
    assert is_explicit_silence(DEFAULT_SILENCE_TOKEN, no_silence) is False


@pytest.mark.asyncio
async def test_meeting_terminates_early_when_all_participants_choose_silence() -> None:
    session = SharedMeetingSession(
        meeting_id="mtg-1",
        topic="Release readiness",
        participants=["planner", "reviewer", "qa"],
        config=SharedMeetingConfig(max_rounds=5, max_messages_per_agent=4),
    )

    calls: list[tuple[str, int]] = []

    async def contributor(agent_id: str, round_idx: int, transcript):
        calls.append((agent_id, round_idx))
        if round_idx == 1 and agent_id == "planner":
            return MeetingContribution(agent_id=agent_id, content="Tests are green.")
        if round_idx == 1 and agent_id == "reviewer":
            return DEFAULT_SILENCE_TOKEN
        if round_idx == 1 and agent_id == "qa":
            return MeetingContribution(agent_id=agent_id, content="Smoke check passed.")
        # Round 2: everyone opts for silence -> early termination
        if agent_id == "planner":
            return MeetingContribution(agent_id=agent_id, silent=True)
        if agent_id == "reviewer":
            return DEFAULT_SILENCE_TOKEN
        return MEETING_PASS

    summary = await session.run(contributor)

    assert summary.termination_reason == "all_silent"
    assert summary.rounds_completed == 2
    assert len(summary.transcript) == 2
    assert len(summary.silence_events) == 4
    assert summary.messages_by_agent == {"planner": 1, "reviewer": 0, "qa": 1}
    assert summary.silences_by_agent == {"planner": 1, "reviewer": 2, "qa": 1}
    rendered = summary.render_transcript()
    assert "[R1] planner: Tests are green." in rendered
    assert "[R1] qa: Smoke check passed." in rendered
    assert DEFAULT_SILENCE_TOKEN not in rendered


@pytest.mark.asyncio
async def test_meeting_respects_max_rounds_and_per_agent_message_caps() -> None:
    session = SharedMeetingSession(
        meeting_id="mtg-2",
        topic="Architecture review",
        participants=["alpha", "beta"],
        config=SharedMeetingConfig(max_rounds=4, max_messages_per_agent=2, max_total_messages=10),
    )

    async def talkative(agent_id: str, round_idx: int, _transcript):
        return f"point from {agent_id} in round {round_idx}"

    summary = await session.run(talkative)
    assert summary.termination_reason == "max_messages_exhausted"
    assert summary.rounds_completed == 2
    assert summary.messages_by_agent == {"alpha": 2, "beta": 2}
    assert len(summary.transcript) == 4


@pytest.mark.asyncio
async def test_meeting_stops_at_max_total_messages_and_max_rounds() -> None:
    bounded_total = SharedMeetingSession(
        meeting_id="mtg-3",
        topic="Cap check",
        participants=["a", "b", "c"],
        config=SharedMeetingConfig(max_rounds=3, max_messages_per_agent=3, max_total_messages=2),
    )
    summary_total = await bounded_total.run(lambda agent, r, _t: f"{agent}-{r}")
    assert summary_total.termination_reason == "max_total_messages"
    assert len(summary_total.transcript) == 2

    bounded_rounds = SharedMeetingSession(
        meeting_id="mtg-4",
        topic="Two round check",
        participants=["a", "b"],
        config=SharedMeetingConfig(max_rounds=2, max_messages_per_agent=5, max_total_messages=10),
    )
    summary_rounds = await bounded_rounds.run(lambda agent, r, _t: f"{agent}-{r}")
    assert summary_rounds.termination_reason == "max_rounds"
    assert summary_rounds.rounds_completed == 2
    assert len(summary_rounds.transcript) == 4


def test_build_round_prompt_and_validation() -> None:
    with pytest.raises(ValueError):
        SharedMeetingConfig(max_rounds=0)
    with pytest.raises(ValueError):
        SharedMeetingConfig(silence_token="   ")  # noqa: S106

    session = SharedMeetingSession(
        meeting_id="mtg-prompt",
        topic="API design",
        participants=["lead", "worker"],
    )
    prompt = session.build_round_prompt("worker", 1)
    assert "API design" in prompt
    assert DEFAULT_SILENCE_TOKEN in prompt
