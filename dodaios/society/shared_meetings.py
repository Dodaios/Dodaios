"""Bounded multi-agent shared meetings with explicit silence support.

Orchestrates deterministic, token-bounded multi-round discussions where
participants explicitly opt for silence (``silent=True`` or ``[SILENT]`` /
``[[MEETING_PASS]]``) when they have no new signal to add. Terminates early as
soon as every participant in a round chooses silence, or when ``max_rounds`` /
message caps are reached, producing a concise transcript and participation
summary without verbose agreement loops.
"""
from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from .meetings import MEETING_PASS

log = logging.getLogger(__name__)

DEFAULT_SILENCE_TOKEN: Final[str] = "[SILENT]"  # noqa: S105 — silence marker, not a secret

TerminationReason = Literal[
    "all_silent",
    "max_rounds",
    "max_total_messages",
    "max_messages_exhausted",
    "no_participants",
]


@dataclass(frozen=True, slots=True)
class SharedMeetingConfig:
    """Bounds and silence rules for a shared multi-agent meeting."""

    max_rounds: int = 3
    max_messages_per_agent: int = 3
    max_total_messages: int = 12
    allow_explicit_silence: bool = True
    silence_token: str = DEFAULT_SILENCE_TOKEN
    extra_silence_tokens: tuple[str, ...] = (MEETING_PASS,)

    def __post_init__(self) -> None:
        if self.max_rounds < 1:
            raise ValueError("max_rounds must be >= 1")
        if self.max_messages_per_agent < 1:
            raise ValueError("max_messages_per_agent must be >= 1")
        if self.max_total_messages < 1:
            raise ValueError("max_total_messages must be >= 1")
        if not self.silence_token.strip():
            raise ValueError("silence_token must be non-empty")


@dataclass(frozen=True, slots=True)
class MeetingContribution:
    """Structured turn contribution produced by a meeting participant."""

    agent_id: str
    content: str = ""
    silent: bool = False
    round_index: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MeetingTranscriptEntry:
    """Recorded spoken message or explicit silence event in a meeting."""

    round_index: int
    agent_id: str
    content: str
    silent: bool = False


@dataclass(frozen=True, slots=True)
class MeetingSummary:
    """Concise outcome, spoken transcript, and participation metrics of a meeting."""

    meeting_id: str
    topic: str
    rounds_completed: int
    termination_reason: TerminationReason
    transcript: tuple[MeetingTranscriptEntry, ...]
    silence_events: tuple[MeetingTranscriptEntry, ...]
    messages_by_agent: dict[str, int]
    silences_by_agent: dict[str, int]

    def render_transcript(self) -> str:
        """Render the spoken transcript as readable lines (omitting silent turns)."""
        if not self.transcript:
            return ""
        return "\n".join(
            f"[R{entry.round_index}] {entry.agent_id}: {entry.content}"
            for entry in self.transcript
        )


MeetingContributor = Callable[
    [str, int, tuple[MeetingTranscriptEntry, ...]],
    Awaitable[MeetingContribution | str] | MeetingContribution | str,
]


def is_explicit_silence(text: str, config: SharedMeetingConfig) -> bool:
    """Return True when ``text`` represents an explicit opt-out / silence."""
    if not config.allow_explicit_silence:
        return False
    stripped = (text or "").strip().rstrip(".!").rstrip()
    if not stripped:
        return True
    tokens = {config.silence_token.strip(), *(t.strip() for t in config.extra_silence_tokens if t)}
    return stripped in tokens


def _normalize_contribution(
    agent_id: str,
    round_index: int,
    raw: MeetingContribution | str,
    config: SharedMeetingConfig,
) -> MeetingContribution:
    if isinstance(raw, MeetingContribution):
        text = (raw.content or "").strip()
        silent = bool(raw.silent) or is_explicit_silence(text, config)
        if not config.allow_explicit_silence:
            silent = False
        return MeetingContribution(
            agent_id=raw.agent_id or agent_id,
            content="" if silent else text,
            silent=silent,
            round_index=round_index,
            metadata=dict(raw.metadata),
        )
    text = (raw or "").strip()
    silent = is_explicit_silence(text, config)
    return MeetingContribution(
        agent_id=agent_id,
        content="" if silent else text,
        silent=silent,
        round_index=round_index,
    )


class SharedMeetingSession:
    """Bounded multi-round discussion orchestrator with explicit silence."""

    def __init__(
        self,
        *,
        meeting_id: str,
        topic: str,
        participants: Sequence[str],
        config: SharedMeetingConfig | None = None,
        initial_context: Sequence[MeetingTranscriptEntry] = (),
    ) -> None:
        self.meeting_id = meeting_id.strip() or "meeting"
        self.topic = topic.strip()
        self.participants: tuple[str, ...] = tuple(
            dict.fromkeys(p.strip() for p in participants if p and p.strip())
        )
        self.config = config or SharedMeetingConfig()
        self._transcript: list[MeetingTranscriptEntry] = list(initial_context)
        self._silence_events: list[MeetingTranscriptEntry] = []
        self._messages_by_agent: dict[str, int] = {p: 0 for p in self.participants}
        self._silences_by_agent: dict[str, int] = {p: 0 for p in self.participants}
        self._rounds_completed: int = 0

    @property
    def transcript(self) -> tuple[MeetingTranscriptEntry, ...]:
        return tuple(self._transcript)

    @property
    def silence_events(self) -> tuple[MeetingTranscriptEntry, ...]:
        return tuple(self._silence_events)

    def remaining_quota(self, agent_id: str) -> int:
        """How many more spoken messages ``agent_id`` may emit in this meeting."""
        spoken = self._messages_by_agent.get(agent_id, 0)
        return max(0, self.config.max_messages_per_agent - spoken)

    def build_round_prompt(self, agent_id: str, round_index: int) -> str:
        """Build a concise prompt instructing participants to pass silently when no new signal."""
        roster = ", ".join(self.participants)
        silence_clause = (
            f"If you have no new signal, correction, or decision to add, reply with "
            f"exactly {self.config.silence_token} and nothing else."
            if self.config.allow_explicit_silence
            else "Provide one concise contribution."
        )
        lines = [
            f"Shared meeting '{self.topic}' (round {round_index}/{self.config.max_rounds}).",
            f"Participants: {roster}. You are {agent_id}.",
            silence_clause,
        ]
        if self._transcript:
            lines.append("Transcript so far:")
            lines.extend(
                f"- [R{entry.round_index}] {entry.agent_id}: {entry.content}"
                for entry in self._transcript
            )
        return "\n".join(lines)

    def record_contribution(self, contribution: MeetingContribution) -> MeetingTranscriptEntry:
        """Record one normalized contribution (spoken or silent) into the session."""
        entry = MeetingTranscriptEntry(
            round_index=contribution.round_index,
            agent_id=contribution.agent_id,
            content="" if contribution.silent else contribution.content.strip(),
            silent=contribution.silent,
        )
        if entry.silent:
            self._silence_events.append(entry)
            self._silences_by_agent[entry.agent_id] = (
                self._silences_by_agent.get(entry.agent_id, 0) + 1
            )
            return entry
        if entry.content:
            self._transcript.append(entry)
            self._messages_by_agent[entry.agent_id] = (
                self._messages_by_agent.get(entry.agent_id, 0) + 1
            )
        return entry

    def summary(self, termination_reason: TerminationReason) -> MeetingSummary:
        """Snapshot the meeting transcript and participation counts."""
        return MeetingSummary(
            meeting_id=self.meeting_id,
            topic=self.topic,
            rounds_completed=self._rounds_completed,
            termination_reason=termination_reason,
            transcript=tuple(self._transcript),
            silence_events=tuple(self._silence_events),
            messages_by_agent=dict(self._messages_by_agent),
            silences_by_agent=dict(self._silences_by_agent),
        )

    async def run(self, contributor: MeetingContributor) -> MeetingSummary:
        """Run bounded discussion rounds until silence convergence or cap."""
        if not self.participants:
            return self.summary("no_participants")

        total_spoken_start = len(self._transcript)
        for round_index in range(1, self.config.max_rounds + 1):
            eligible = [p for p in self.participants if self.remaining_quota(p) > 0]
            if not eligible:
                return self.summary("max_messages_exhausted")

            spoke_in_round = 0
            for agent_id in eligible:
                if (len(self._transcript) - total_spoken_start) >= self.config.max_total_messages:
                    self._rounds_completed = round_index
                    return self.summary("max_total_messages")

                raw = contributor(agent_id, round_index, tuple(self._transcript))
                resolved = await raw if inspect.isawaitable(raw) else raw
                contribution = _normalize_contribution(
                    agent_id, round_index, resolved, self.config
                )
                entry = self.record_contribution(contribution)
                if not entry.silent and entry.content:
                    spoke_in_round += 1

                if (len(self._transcript) - total_spoken_start) >= self.config.max_total_messages:
                    self._rounds_completed = round_index
                    return self.summary("max_total_messages")

            self._rounds_completed = round_index
            if self.config.allow_explicit_silence and spoke_in_round == 0:
                log.debug(
                    "shared_meeting %s converged to silence on round %d",
                    self.meeting_id,
                    round_index,
                )
                return self.summary("all_silent")

        return self.summary("max_rounds")


__all__ = [
    "DEFAULT_SILENCE_TOKEN",
    "MeetingContribution",
    "MeetingContributor",
    "MeetingSummary",
    "MeetingTranscriptEntry",
    "SharedMeetingConfig",
    "SharedMeetingSession",
    "TerminationReason",
    "is_explicit_silence",
]
