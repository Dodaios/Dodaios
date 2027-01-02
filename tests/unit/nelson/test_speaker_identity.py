"""Who is speaking: a calibrated match, or an honest unknown."""

from __future__ import annotations

import dataclasses
import gc
import math
import weakref
from pathlib import Path

import numpy as np
import pytest

from dodaios.speech import speaker_identity
from dodaios.speech.speaker_embedding import EmbeddingResult, Unavailable
from dodaios.speech.speaker_identity import (
    Decision,
    EnrollmentSession,
    QualityIssue,
    SpeakerScorer,
    Thresholds,
)
from dodaios.speech.voice_profiles import DIMENSIONS, Template, VoiceProfileStore
from tests.fakes.fake_secret_store import FakeSecretStore

POLICY = Thresholds(min_similarity=0.6, min_margin=0.1)
RATE = 16000
MODEL = "wespeaker-en-voxceleb-resnet34-lm"
_rng = np.random.default_rng(7)
_BASES = {name: _rng.normal(size=DIMENSIONS) for name in ("ana", "bia", "caio")}


def voice(name: str, noise: float = 0.0, seed: int = 0) -> tuple[float, ...]:
    jitter = np.random.default_rng(seed).normal(size=DIMENSIONS) * noise
    vector = _BASES[name] + jitter * np.linalg.norm(_BASES[name]) / math.sqrt(DIMENSIONS)
    return tuple(float(v) for v in vector)


def template(name: str, profile_id: str | None = None) -> Template:
    norm = speaker_identity.normalize(voice(name))
    return Template(profile_id or f"p-{name}", name, norm)


def ok(vector: tuple[float, ...]) -> EmbeddingResult:
    return EmbeddingResult(vector)


def test_a_clear_voice_matches_its_speaker() -> None:
    scorer = SpeakerScorer([template("ana"), template("bia")], POLICY)

    hint = scorer.identify(ok(voice("ana", noise=0.3, seed=1)))

    assert hint.decision is Decision.MATCHED
    assert hint.subject_ref == "ana"
    assert hint.profile_id == "p-ana"


def test_a_stranger_is_unknown_not_the_nearest_profile() -> None:
    scorer = SpeakerScorer([template("ana"), template("bia")], POLICY)

    hint = scorer.identify(ok(voice("caio")))

    assert hint.decision is Decision.UNKNOWN
    assert hint.subject_ref is None


def test_a_voice_between_two_profiles_is_ambiguous() -> None:
    a = np.array(speaker_identity.normalize(voice("ana")))
    b = np.array(speaker_identity.normalize(voice("bia")))
    between = tuple(float(v) for v in (a + b))
    scorer = SpeakerScorer(
        [Template("p-a", "ana", tuple(a)), Template("p-b", "bia", tuple(b))],
        Thresholds(min_similarity=0.5, min_margin=0.1),
    )

    assert scorer.identify(ok(between)).decision is Decision.AMBIGUOUS


def test_without_a_release_calibration_nothing_is_identified() -> None:
    assert speaker_identity.RELEASE_THRESHOLDS is None
    scorer = SpeakerScorer([template("ana")], speaker_identity.RELEASE_THRESHOLDS)

    assert scorer.identify(ok(voice("ana"))).decision is Decision.UNAVAILABLE


@pytest.mark.parametrize(
    ("reason", "decision"),
    [
        (Unavailable.TOO_SHORT, Decision.UNKNOWN),
        (Unavailable.INVALID_AUDIO, Decision.UNKNOWN),
        (Unavailable.MODEL_MISSING, Decision.UNAVAILABLE),
        (Unavailable.DEADLINE, Decision.UNAVAILABLE),
        (Unavailable.MALFORMED, Decision.UNAVAILABLE),
        (Unavailable.BUSY, Decision.UNAVAILABLE),
    ],
)
def test_no_embedding_selects_nobody(reason: Unavailable, decision: Decision) -> None:
    scorer = SpeakerScorer([template("ana")], POLICY)

    hint = scorer.identify(EmbeddingResult(None, reason))

    assert hint.decision is decision
    assert hint.subject_ref is None


@pytest.mark.parametrize(
    "vector",
    [(0.1,) * (DIMENSIONS - 1), (float("nan"),) * DIMENSIONS, (0.0,) * DIMENSIONS],
    ids=["short", "nan", "zero"],
)
def test_a_malformed_vector_selects_nobody(vector: tuple[float, ...]) -> None:
    scorer = SpeakerScorer([template("ana")], POLICY)

    assert scorer.identify(ok(vector)).decision is Decision.UNKNOWN


def test_no_profiles_means_unknown() -> None:
    assert SpeakerScorer([], POLICY).identify(ok(voice("ana"))).decision is Decision.UNKNOWN


def test_too_many_profiles_is_unavailable() -> None:
    many = [template("ana", f"p{i}") for i in range(speaker_identity.MAX_PROFILES + 1)]

    assert SpeakerScorer(many, POLICY).identify(ok(voice("ana"))).decision is Decision.UNAVAILABLE


def test_two_profiles_closer_than_the_margin_are_never_matched() -> None:
    twin = Template("p-twin", "twin", speaker_identity.normalize(voice("ana", 0.05, seed=3)))
    scorer = SpeakerScorer([template("ana"), twin, template("bia")], POLICY)

    assert scorer.confusable == {"p-ana", "p-twin"}
    assert scorer.identify(ok(voice("ana"))).decision is Decision.AMBIGUOUS
    assert scorer.identify(ok(voice("bia", 0.3, seed=4))).subject_ref == "bia"


def test_a_hint_never_shows_a_score() -> None:
    hint = SpeakerScorer([template("ana")], POLICY).identify(ok(voice("ana")))

    assert {f.name for f in dataclasses.fields(hint)} == {"decision", "subject_ref", "profile_id"}


# -- enrollment --------------------------------------------------------------


class FakeEmbedder:
    """Answers each recording with a vector chosen by its first sample."""

    def __init__(self, vectors: dict[float, EmbeddingResult]) -> None:
        self.vectors = vectors
        self.calls = 0

    def embed(self, samples: object, sample_rate: int) -> EmbeddingResult:
        self.calls += 1
        return self.vectors[float(np.asarray(samples)[0])]


def speech(tag: float, seconds: float = 2.0, level: float = 0.2) -> np.ndarray:
    count = int(seconds * RATE)
    wave = level * np.sin(np.linspace(0, 440 * 2 * math.pi * seconds, count)).astype(np.float32)
    wave[0] = tag
    return wave


def _embedder(name: str = "ana") -> FakeEmbedder:
    return FakeEmbedder(
        {float(np.float32(i / 100)): ok(voice(name, 0.2, seed=i)) for i in range(1, 6)}
    )


@pytest.fixture
def store(tmp_path: Path) -> VoiceProfileStore:
    return VoiceProfileStore(tmp_path / "voice.sqlite3", FakeSecretStore())


def _session(embedder: FakeEmbedder | None = None, **kw: object) -> EnrollmentSession:
    return EnrollmentSession(
        consent=bool(kw.pop("consent", True)),
        embedder=embedder or _embedder(),
        policy=kw.pop("policy", POLICY),  # type: ignore[arg-type]
    )


def _record(session: EnrollmentSession, count: int = 3) -> None:
    for i in range(1, count + 1):
        assert session.add(f"phrase-{i}", speech(i / 100), RATE) is None


def _confirm(session: EnrollmentSession, store: VoiceProfileStore, subject: str = "ana"):
    return session.confirm(
        store, scope="home", subject_ref=subject, model_version=MODEL, consent_version="v1"
    )


def test_enrollment_needs_the_speakers_consent() -> None:
    with pytest.raises(PermissionError):
        _session(consent=False)


def test_three_distinct_phrases_make_a_profile_after_confirmation(
    store: VoiceProfileStore,
) -> None:
    session = _session()
    _record(session, 2)
    assert not session.ready
    assert session.add("phrase-3", speech(0.03), RATE) is None
    assert session.ready
    assert store.templates("home", MODEL) == []

    result = _confirm(session, store)

    (saved,) = store.templates("home", MODEL)
    assert saved.profile_id == result.profile_id
    assert result.too_close == ()
    assert math.isclose(math.fsum(v * v for v in saved.vector), 1.0, rel_tol=1e-5)


def test_fewer_than_three_recordings_create_nothing(store: VoiceProfileStore) -> None:
    session = _session()
    _record(session, 2)

    with pytest.raises(ValueError):
        _confirm(session, store)

    assert store.templates("home", MODEL) == []


def test_the_same_phrase_twice_counts_once() -> None:
    session = _session()
    assert session.add("phrase-1", speech(0.01), RATE) is None

    assert session.add("phrase-1", speech(0.02), RATE) is QualityIssue.SAME_PHRASE
    assert session.recordings == 1


@pytest.mark.parametrize(
    ("audio", "issue"),
    [
        (speech(0.01, seconds=0.5), QualityIssue.TOO_SHORT),
        (speech(0.01, seconds=16), QualityIssue.TOO_LONG),
        (speech(0.01, level=0.001), QualityIssue.TOO_QUIET),
        (np.clip(speech(0.01, level=3.0), -1, 1), QualityIssue.CLIPPED),
    ],
    ids=["short", "long", "quiet", "clipped"],
)
def test_poor_audio_is_refused_before_it_is_embedded(
    audio: np.ndarray, issue: QualityIssue
) -> None:
    embedder = _embedder()
    session = _session(embedder)

    assert session.add("phrase-1", audio, RATE) is issue
    assert embedder.calls == 0
    assert session.recordings == 0


def test_an_unavailable_model_refuses_the_recording() -> None:
    embedder = FakeEmbedder(
        {float(np.float32(0.01)): EmbeddingResult(None, Unavailable.MODEL_MISSING)}
    )
    session = _session(embedder)

    assert session.add("phrase-1", speech(0.01), RATE) is QualityIssue.UNAVAILABLE
    assert session.recordings == 0


def test_recordings_of_different_voices_are_inconsistent(store: VoiceProfileStore) -> None:
    embedder = FakeEmbedder({
        float(np.float32(0.01)): ok(voice("ana")),
        float(np.float32(0.02)): ok(voice("bia")),
        float(np.float32(0.03)): ok(voice("caio")),
    })
    session = _session(embedder)
    _record(session, 3)

    with pytest.raises(ValueError, match=QualityIssue.INCONSISTENT.value):
        _confirm(session, store)

    assert store.templates("home", MODEL) == []


def test_cancel_keeps_nothing(store: VoiceProfileStore) -> None:
    session = _session()
    _record(session, 3)

    session.cancel()

    assert session.recordings == 0
    with pytest.raises(ValueError):
        _confirm(session, store)
    assert store.templates("home", MODEL) == []


def test_no_raw_audio_is_kept() -> None:
    session = _session()
    audio = speech(0.01)
    kept = weakref.ref(audio)

    assert session.add("phrase-1", audio, RATE) is None
    del audio
    gc.collect()

    assert kept() is None


def test_a_voice_too_close_to_another_is_saved_and_named(store: VoiceProfileStore) -> None:
    _confirm_with(_embedder("ana"), store, "ana")
    twin = FakeEmbedder(
        {float(np.float32(i / 100)): ok(voice("ana", 0.05, seed=10 + i)) for i in range(1, 4)}
    )

    result = _confirm_with(twin, store, "twin")

    assert len(result.too_close) == 1
    assert len(store.templates("home", MODEL)) == 2


def test_without_a_calibration_enrollment_is_refused() -> None:
    with pytest.raises(PermissionError):
        _session(policy=None)


def _confirm_with(embedder: FakeEmbedder, store: VoiceProfileStore, subject: str):
    session = _session(embedder)
    _record(session, 3)
    return _confirm(session, store, subject)
