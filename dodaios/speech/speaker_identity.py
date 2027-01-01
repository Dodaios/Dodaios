"""Who is speaking (BL-010): enrollment and a calibrated multi-speaker match.

A match only selects whose memory a turn may use; it is never authentication.
Without the release calibration (``RELEASE_THRESHOLDS``) nothing is matched
and nothing can be enrolled. A voice is matched only above the threshold and
ahead of the runner-up by the margin; otherwise the answer is unknown or
ambiguous, never the nearest profile. Two profiles closer to each other than
the margin are never matched at all, so personalization stays off for both.

Enrollment keeps one embedding per recording and never the audio. No score,
embedding or audio is logged here.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import numpy as np

from dodaios.memory.vault.models import NO_PERSONAL, OWNER, SUBJECT_REF_MAX, Subject
from dodaios.speech.speaker_embedding import EmbeddingResult, Unavailable
from dodaios.speech.voice_profiles import DIMENSIONS, Template, VoiceProfileStore

MAX_PROFILES = 64
MIN_RECORDINGS = 3
MIN_SECONDS = 1.0
MAX_SECONDS = 15.0
#: RMS below this (about -40 dBFS) is too quiet to characterise a voice.
MIN_RMS = 0.01
#: More than this share of samples at full scale is a clipped recording.
MAX_CLIPPED = 0.01


class Decision(StrEnum):
    MATCHED = "matched"
    UNKNOWN = "unknown"
    AMBIGUOUS = "ambiguous"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class Thresholds:
    min_similarity: float
    min_margin: float

    def __post_init__(self) -> None:
        if not 0 < self.min_similarity <= 1 or not 0 < self.min_margin <= 2:
            raise ValueError("invalid_thresholds")


#: Set from the release calibration over every supported locale (T08). Until
#: then identification is unavailable and enrollment is refused.
RELEASE_THRESHOLDS: Thresholds | None = None


@dataclass(frozen=True, slots=True)
class SpeakerHint:
    decision: Decision
    subject_ref: str | None = None
    profile_id: str | None = None


def subject_for_hint(hint: SpeakerHint | None, *, device: Subject = OWNER) -> Subject:
    """Whose personal memory a turn may use (AC-07).

    Only a matched voice that carries a valid subject reference selects a
    member. Unknown, ambiguous, unavailable or malformed results select nobody's
    personal memory, the owner's included. With no hint (a typed turn) the
    device's subject stands: the owner on the desktop, the paired subject on a
    phone. A hint never widens access; it only narrows the memory a turn reads.
    """
    if hint is None:
        return device
    if hint.decision is Decision.MATCHED and hint.subject_ref:
        if len(hint.subject_ref) <= SUBJECT_REF_MAX:
            return Subject.member(hint.subject_ref)
    return NO_PERSONAL


def normalize(values: Sequence[float]) -> tuple[float, ...]:
    if len(values) != DIMENSIONS or not all(math.isfinite(v) for v in values):
        raise ValueError("invalid_embedding")
    norm = math.sqrt(math.fsum(v * v for v in values))
    if not math.isfinite(norm) or norm <= 1e-12:
        raise ValueError("invalid_embedding")
    return tuple(float(v) / norm for v in values)


_UNKNOWN = SpeakerHint(Decision.UNKNOWN)
_UNAVAILABLE = SpeakerHint(Decision.UNAVAILABLE)
_AMBIGUOUS = SpeakerHint(Decision.AMBIGUOUS)
#: Reasons that describe the utterance, not the system: the speaker is unknown.
_UTTERANCE_REASONS = frozenset({Unavailable.TOO_SHORT, Unavailable.INVALID_AUDIO})


class SpeakerScorer:
    """Built once per set of active templates; rebuild it when a profile changes."""

    def __init__(self, templates: Sequence[Template], policy: Thresholds | None) -> None:
        self._policy = policy
        self._templates = list(templates)
        self._usable = policy is not None and len(self._templates) <= MAX_PROFILES
        self._matrix = np.array(
            [normalize(t.vector) for t in self._templates], dtype=np.float64
        ).reshape(len(self._templates), DIMENSIONS)
        self.confusable: set[str] = set()
        if self._usable and policy is not None and len(self._templates) > 1:
            gram = self._matrix @ self._matrix.T
            for i, j in zip(*np.triu_indices(len(self._templates), k=1), strict=True):
                if 1.0 - gram[i, j] < policy.min_margin:
                    self.confusable.update(
                        (self._templates[i].profile_id, self._templates[j].profile_id)
                    )

    def identify(self, embedding: EmbeddingResult) -> SpeakerHint:
        policy = self._policy
        if not self._usable or policy is None:
            return _UNAVAILABLE
        if embedding.vector is None:
            return _UNKNOWN if embedding.unavailable in _UTTERANCE_REASONS else _UNAVAILABLE
        try:
            query = np.array(normalize(embedding.vector))
        except ValueError:  # a malformed vector identifies nobody; the answer says so
            return _UNKNOWN
        if not self._templates:
            return _UNKNOWN
        scores = self._matrix @ query
        order = np.argsort(scores)[::-1]
        best = float(scores[order[0]])
        if best < policy.min_similarity:
            return _UNKNOWN
        if len(order) > 1 and best - float(scores[order[1]]) < policy.min_margin:
            return _AMBIGUOUS
        winner = self._templates[int(order[0])]
        if winner.profile_id in self.confusable:
            return _AMBIGUOUS
        return SpeakerHint(Decision.MATCHED, winner.subject_ref, winner.profile_id)


class QualityIssue(StrEnum):
    TOO_SHORT = "too_short"
    TOO_LONG = "too_long"
    TOO_QUIET = "too_quiet"
    CLIPPED = "clipped"
    SAME_PHRASE = "same_phrase"
    UNAVAILABLE = "unavailable"
    INCONSISTENT = "inconsistent"


class Embedder(Protocol):
    def embed(self, samples: Sequence[float], sample_rate: int) -> EmbeddingResult: ...


@dataclass(frozen=True, slots=True)
class EnrollmentResult:
    profile_id: str
    #: Speakers whose profiles are closer than the margin; personalization is
    #: off for them and for this one, and the settings say why.
    too_close: tuple[str, ...]


def _audio_issue(samples: Sequence[float], sample_rate: int) -> QualityIssue | None:
    audio = np.asarray(samples, dtype=np.float32)
    seconds = audio.size / sample_rate if sample_rate > 0 else 0.0
    if seconds < MIN_SECONDS:
        return QualityIssue.TOO_SHORT
    if seconds > MAX_SECONDS:
        return QualityIssue.TOO_LONG
    if float(np.mean(np.abs(audio) >= 0.99)) > MAX_CLIPPED:
        return QualityIssue.CLIPPED
    if math.sqrt(float(np.mean(np.square(audio, dtype=np.float64)))) < MIN_RMS:
        return QualityIssue.TOO_QUIET
    return None


class EnrollmentSession:
    """One speaker's prompted recordings, held as embeddings until confirmed."""

    def __init__(self, *, consent: bool, embedder: Embedder, policy: Thresholds | None) -> None:
        if not consent:
            raise PermissionError("The speaker has not agreed to voice enrollment.")
        if policy is None:
            raise PermissionError("Speaker recognition is not calibrated for this release.")
        self._embedder = embedder
        self._policy = policy
        self._vectors: dict[str, tuple[float, ...]] = {}

    @property
    def recordings(self) -> int:
        return len(self._vectors)

    @property
    def ready(self) -> bool:
        return len(self._vectors) >= MIN_RECORDINGS

    def add(
        self, phrase_id: str, samples: Sequence[float], sample_rate: int
    ) -> QualityIssue | None:
        """Check and embed one recording; the audio itself is not kept."""
        if phrase_id in self._vectors:
            return QualityIssue.SAME_PHRASE
        issue = _audio_issue(samples, sample_rate)
        if issue is not None:
            return issue
        result = self._embedder.embed(samples, sample_rate)
        if result.vector is None:
            return QualityIssue.UNAVAILABLE
        try:
            self._vectors[phrase_id] = normalize(result.vector)
        except ValueError:  # the model gave no usable vector; the caller shows the issue
            return QualityIssue.UNAVAILABLE
        return None

    def cancel(self) -> None:
        self._vectors.clear()

    def confirm(
        self,
        store: VoiceProfileStore,
        *,
        scope: str,
        subject_ref: str,
        model_version: str,
        consent_version: str,
    ) -> EnrollmentResult:
        if not self.ready:
            raise ValueError(f"Enrollment needs {MIN_RECORDINGS} recordings of distinct phrases.")
        vectors = np.array(list(self._vectors.values()))
        gram = vectors @ vectors.T
        if float(gram.min()) < self._policy.min_similarity:
            raise ValueError(QualityIssue.INCONSISTENT.value)
        profile = normalize(tuple(float(v) for v in vectors.mean(axis=0)))
        others = [t for t in store.templates(scope, model_version) if t.subject_ref != subject_ref]
        too_close = tuple(
            t.subject_ref
            for t in others
            if 1.0 - float(np.dot(normalize(t.vector), profile)) < self._policy.min_margin
        )
        profile_id = store.enroll(
            scope=scope,
            subject_ref=subject_ref,
            model_version=model_version,
            consent_version=consent_version,
            vector=profile,
        )
        self._vectors.clear()
        return EnrollmentResult(profile_id, too_close)


__all__ = [
    "MAX_PROFILES",
    "MIN_RECORDINGS",
    "RELEASE_THRESHOLDS",
    "Decision",
    "EnrollmentResult",
    "EnrollmentSession",
    "QualityIssue",
    "SpeakerHint",
    "SpeakerScorer",
    "Thresholds",
    "normalize",
]
