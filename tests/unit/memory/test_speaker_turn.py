"""A turn follows the speaker end to end (BL-010 T06 part 4, ADR 0006).

The voice match only chooses whose personal memory the turn uses: the recorder
logs under the turn's subject, the prompt history keeps only that speaker's
turns, and an unknown voice reaches nobody's personal memory.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio

from dodaios.brain.history_speakers import SpokenMessage, keep_current_speaker, speaker_of_turn
from dodaios.core.bus import EventBus
from dodaios.core.events import MessageSent, ResponseGenerated
from dodaios.memory import RecallStore
from dodaios.memory.message_recorder import MessageRecorder
from dodaios.memory.vault.models import (
    EVERYONE,
    NO_PERSONAL,
    OWNER,
    OWNER_REF,
    Subject,
    for_turn,
)
from dodaios.speech.speaker_identity import Decision, SpeakerHint, subject_for_hint

MEMBER = Subject.member("subj_a1b2c3d4")
OTHER = Subject.member("subj_ffffffff")


@pytest_asyncio.fixture
async def wired(tmp_path: Path):
    store = RecallStore(tmp_path / "recall.db")
    await store.open()
    bus = EventBus()
    MessageRecorder(store).attach(bus)
    yield store, bus
    await store.close()


async def _texts(store: RecallStore, subject: Subject) -> list[str]:
    return sorted(r["text"] for r in await store.recent_messages(subject=subject))


@pytest.mark.asyncio
async def test_events_published_in_a_members_turn_are_logged_as_the_member(wired) -> None:
    store, bus = wired
    with for_turn(MEMBER):
        await bus.publish(MessageSent(thread_id="t", role="user", text="member asks"))
        await bus.publish(ResponseGenerated(text="answer for the member"))
    await bus.publish(MessageSent(thread_id="t", role="user", text="owner asks"))

    assert await _texts(store, MEMBER) == ["answer for the member", "member asks"]
    assert await _texts(store, OWNER) == ["owner asks"]


@pytest.mark.asyncio
async def test_an_unknown_speakers_turn_is_not_logged_anywhere(wired) -> None:
    store, bus = wired
    with for_turn(NO_PERSONAL):
        await bus.publish(MessageSent(thread_id="t", role="user", text="a guest talks"))
        await bus.publish(ResponseGenerated(text="reply to the guest"))

    assert await _texts(store, EVERYONE) == []


@pytest.mark.parametrize(
    ("hint", "expected"),
    [
        (SpeakerHint(Decision.MATCHED, subject_ref="subj_a1b2c3d4"), MEMBER),
        (SpeakerHint(Decision.UNKNOWN), NO_PERSONAL),
        (SpeakerHint(Decision.AMBIGUOUS), NO_PERSONAL),
        (SpeakerHint(Decision.UNAVAILABLE), NO_PERSONAL),
        (SpeakerHint(Decision.MATCHED), NO_PERSONAL),
        (SpeakerHint(Decision.MATCHED, subject_ref="x" * 65), NO_PERSONAL),
    ],
)
def test_only_a_matched_voice_with_a_subject_selects_a_members_memory(hint, expected) -> None:
    assert subject_for_hint(hint) == expected


def test_the_owners_enrolled_voice_selects_the_owners_own_memory() -> None:
    hint = SpeakerHint(Decision.MATCHED, OWNER_REF, "profile-owner")

    assert subject_for_hint(hint) == OWNER
    assert subject_for_hint(hint, device=MEMBER) == OWNER


def test_a_household_member_can_never_be_named_owner() -> None:
    with pytest.raises(ValueError):
        Subject.member(OWNER_REF)


def test_no_hint_means_a_typed_or_unidentified_turn_keeps_the_devices_subject() -> None:
    assert subject_for_hint(None) == OWNER
    assert subject_for_hint(None, device=MEMBER) == MEMBER


def _turn(text: str, role: str, speaker: str | None) -> SpokenMessage:
    return SpokenMessage(role=role, content=text, speaker=speaker)  # type: ignore[arg-type]


def test_history_tags_tell_owner_member_and_unknown_apart() -> None:
    assert speaker_of_turn() is None
    with for_turn(MEMBER):
        assert speaker_of_turn() == "subj_a1b2c3d4"
    with for_turn(NO_PERSONAL):
        tag = speaker_of_turn()
    assert tag is not None and tag != "subj_a1b2c3d4"


def test_a_speaker_change_drops_the_other_speakers_turns_from_the_history() -> None:
    history = [
        _turn("owner q", "user", None),
        _turn("owner a", "assistant", None),
        _turn("member q", "user", "subj_a1b2c3d4"),
        _turn("member a", "assistant", "subj_a1b2c3d4"),
        _turn("owner q2", "user", None),
    ]
    with for_turn(MEMBER):
        assert [m.content for m in keep_current_speaker(history)] == ["member q", "member a"]
    assert [m.content for m in keep_current_speaker(history)] == ["owner q", "owner a", "owner q2"]
    with for_turn(OTHER):
        assert keep_current_speaker(history) == []


def test_an_unknown_speaker_never_sees_the_owners_or_a_members_history() -> None:
    history = [_turn("owner q", "user", None), _turn("member q", "user", "subj_a1b2c3d4")]
    with for_turn(NO_PERSONAL):
        assert keep_current_speaker(history) == []


def test_with_no_speaker_in_play_the_history_is_returned_unchanged() -> None:
    history = [_turn("a", "user", None), _turn("b", "assistant", None)]
    assert keep_current_speaker(history) is history


def _bare_manager():
    from dodaios.brain.manager import BrainManager
    from dodaios.core.config import JarvisConfig

    cfg = JarvisConfig()
    cfg.brain.primary = "fake"
    return BrainManager(config=cfg, bus=EventBus(), tools={})


@pytest.mark.asyncio
async def test_the_brain_tags_each_turn_and_the_next_speaker_does_not_inherit_it() -> None:
    manager = _bare_manager()
    with for_turn(MEMBER):
        await manager._record_response_side_effects(
            user_text="my private question", response_text="my private answer", use_history=True
        )
    await manager._record_response_side_effects(
        user_text="owner question", response_text="owner answer", use_history=True
    )

    assert [(m.content, getattr(m, "speaker", None)) for m in manager._history] == [
        ("my private question", "subj_a1b2c3d4"),
        ("my private answer", "subj_a1b2c3d4"),
        ("owner question", None),
        ("owner answer", None),
    ]
    with for_turn(MEMBER):
        assert [m.content for m in keep_current_speaker(manager._history)] == [
            "my private question",
            "my private answer",
        ]
    with for_turn(NO_PERSONAL):
        assert keep_current_speaker(manager._history) == []


def test_a_stored_reference_names_the_subject_and_the_owner_reference_is_the_owner() -> None:
    assert Subject.of(None) == OWNER
    assert Subject.of("") == OWNER
    assert Subject.of(OWNER_REF) == OWNER
    assert Subject.of(MEMBER.ref) == MEMBER
