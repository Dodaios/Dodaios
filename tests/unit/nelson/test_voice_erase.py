"""The erase-my-voice command (BL-010 T27, AC-03).

A turn matched to a voice profile that says the command erases that voiceprint,
and only it, with no confirmation. Any turn that is not matched erases nothing.
Memory rows stay for the owner to review.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.core.bus import EventBus
from dodaios.core.events import MessageSent
from dodaios.i18n import SUPPORTED_LOCALES, variants
from dodaios.memory import RecallStore
from dodaios.memory.message_recorder import MessageRecorder
from dodaios.memory.vault.models import Subject, for_turn
from dodaios.speech.speaker_identity import Decision, SpeakerHint
from dodaios.speech.voice_erase import ERASE_PHRASES, handle_erase_command, is_erase_command
from dodaios.speech.voice_profiles import DIMENSIONS, VoiceProfileStore
from tests.fakes.fake_secret_store import FakeSecretStore

MODEL = "wespeaker-en-voxceleb-resnet34-lm"
VECTOR = tuple((i % 17) / 64 + 0.125 for i in range(DIMENSIONS))
COMMAND = variants(ERASE_PHRASES, "en")[0]


@pytest.fixture
def store(tmp_path: Path) -> VoiceProfileStore:
    return VoiceProfileStore(tmp_path / "voice.sqlite3", FakeSecretStore())


def enroll(store: VoiceProfileStore, subject: str, scope: str = "home") -> str:
    return store.enroll(scope=scope, subject_ref=subject, model_version=MODEL,
                        consent_version="v1", vector=VECTOR)


def matched(subject: str, profile_id: str) -> SpeakerHint:
    return SpeakerHint(Decision.MATCHED, subject, profile_id)


def active(store: VoiceProfileStore, scope: str = "home") -> set[str]:
    return {t.profile_id for t in store.templates(scope, MODEL)}


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_the_command_is_recognized_in_every_supported_language(locale: str) -> None:
    for phrase in variants(ERASE_PHRASES, locale):
        assert is_erase_command(phrase), (locale, phrase)
        assert is_erase_command(f"  {phrase.upper()}. "), (locale, phrase)
        assert is_erase_command(f"{phrase}!"), (locale, phrase)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "erase my voice memo",
        "please do not erase my voice",
        "can you erase my voice later today",
        "what does erase my voice do",
        "erase",
        "my voice",
    ],
)
def test_a_sentence_that_only_mentions_the_command_is_not_the_command(text: str) -> None:
    assert not is_erase_command(text)


def test_a_matched_speaker_erases_only_their_own_voiceprint(store: VoiceProfileStore) -> None:
    mine, other = enroll(store, "subj_a1"), enroll(store, "subj_b2")

    outcome = handle_erase_command(COMMAND, matched("subj_a1", mine), store, "home")

    assert (outcome.command, outcome.erased) == (True, True)
    assert active(store) == {other}


@pytest.mark.parametrize(
    "hint",
    [
        None,
        SpeakerHint(Decision.UNKNOWN),
        SpeakerHint(Decision.AMBIGUOUS),
        SpeakerHint(Decision.UNAVAILABLE),
        SpeakerHint(Decision.MATCHED, "subj_a1", None),
    ],
)
def test_a_turn_that_is_not_matched_erases_nothing(
    store: VoiceProfileStore, hint: SpeakerHint | None
) -> None:
    profiles = {enroll(store, "subj_a1"), enroll(store, "subj_b2")}

    outcome = handle_erase_command(COMMAND, hint, store, "home")

    assert (outcome.command, outcome.erased) == (True, False)
    assert active(store) == profiles


@pytest.mark.parametrize("decision", [Decision.UNKNOWN, Decision.AMBIGUOUS, Decision.UNAVAILABLE])
def test_only_a_matched_decision_erases_even_if_a_profile_id_rides_along(
    store: VoiceProfileStore, decision: Decision
) -> None:
    mine = enroll(store, "subj_a1")

    outcome = handle_erase_command(COMMAND, SpeakerHint(decision, "subj_a1", mine), store, "home")

    assert outcome.erased is False
    assert active(store) == {mine}


def test_ordinary_speech_never_erases_even_when_matched(store: VoiceProfileStore) -> None:
    mine = enroll(store, "subj_a1")

    outcome = handle_erase_command("what is the weather", matched("subj_a1", mine), store, "home")

    assert (outcome.command, outcome.erased) == (False, False)
    assert active(store) == {mine}


def test_a_match_from_another_scope_erases_nothing(store: VoiceProfileStore) -> None:
    elsewhere = enroll(store, "subj_a1", scope="cabin")

    outcome = handle_erase_command(COMMAND, matched("subj_a1", elsewhere), store, "home")

    assert outcome.erased is False
    assert active(store, "cabin") == {elsewhere}


def test_saying_it_again_is_harmless_and_the_erasure_stays(store: VoiceProfileStore) -> None:
    mine = enroll(store, "subj_a1")
    hint = matched("subj_a1", mine)

    first = handle_erase_command(COMMAND, hint, store, "home")
    second = handle_erase_command(COMMAND, hint, store, "home")

    assert (first.erased, second.erased) == (True, False)
    assert second.command is True
    assert mine in store.tombstones("home")
    assert active(store) == set()


def test_matching_has_stopped_before_the_erasure_returns(store: VoiceProfileStore) -> None:
    mine = enroll(store, "subj_a1")
    seen: list[set[str]] = []
    store.on_revoke(lambda _pid: seen.append(active(store)))

    handle_erase_command(COMMAND, matched("subj_a1", mine), store, "home")

    assert seen == [set()]


@pytest.mark.asyncio
async def test_the_speakers_personal_memory_stays(tmp_path: Path, store: VoiceProfileStore) -> None:
    member = Subject.member("subj_a1")
    recall = RecallStore(tmp_path / "recall.db")
    await recall.open()
    bus = EventBus()
    MessageRecorder(recall).attach(bus)
    try:
        with for_turn(member):
            await bus.publish(MessageSent(thread_id="t", role="user", text="a private note"))
        mine = enroll(store, "subj_a1")

        handle_erase_command(COMMAND, matched("subj_a1", mine), store, "home")

        rows = await recall.recent_messages(subject=member)
        assert [r["text"] for r in rows] == ["a private note"]
    finally:
        await recall.close()
