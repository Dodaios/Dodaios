"""The release calibration of speaker matching (BL-010 T08, NFR-03).

Synthetic voiceprints stand in for a consented dataset: the tool's job is the
arithmetic (thresholds, error rates with intervals, coverage, verdict) and that
it agrees with the production scorer. No audio or real person is involved.
"""

from __future__ import annotations

import json
import math
import wave
import zlib
from pathlib import Path

import numpy as np
import pytest

from dodaios.speech.speaker_embedding import EmbeddingResult
from dodaios.speech.speaker_identity import Decision, SpeakerScorer, Thresholds, normalize
from dodaios.speech.voice_profiles import DIMENSIONS
from scripts import voice_calibration as cal

RNG = np.random.default_rng(11)


def base(name: str) -> np.ndarray:
    return np.random.default_rng(zlib.crc32(name.encode())).normal(size=DIMENSIONS)


def utterance(
    speaker: str, *, noise: float, seed: int, like: str | None = None, mix: float = 0.0
) -> tuple[float, ...]:
    voice = base(speaker) if like is None else (1 - mix) * base(speaker) + mix * base(like)
    jitter = np.random.default_rng(seed).normal(size=DIMENSIONS) * noise
    vector = voice + jitter * np.linalg.norm(voice) / math.sqrt(DIMENSIONS)
    return tuple(float(v) for v in vector)


def clips_for(
    speakers: list[str],
    *,
    locale: str = "pt",
    noise: float = 0.5,
    per_session: int = 12,
    conditions: tuple[str, ...] = ("quiet", "noisy"),
    like: dict[str, tuple[str, float]] | None = None,
) -> list[cal.Clip]:
    out: list[cal.Clip] = []
    seed = 0
    for speaker in speakers:
        near, mix = (like or {}).get(speaker, (None, 0.0))
        for session, count in (("enroll", 4), ("calibrate", per_session), ("holdout", per_session)):
            for i in range(count):
                seed += 1
                condition = conditions[i % len(conditions)]
                out.append(cal.Clip(
                    speaker, session, locale, condition,
                    utterance(speaker, noise=noise, seed=seed, like=near, mix=mix),
                ))
    return out


# -- arithmetic ---------------------------------------------------------------


def test_wilson_interval_brackets_the_rate_and_never_leaves_zero_to_one() -> None:
    low, high = cal.wilson(0, 100)
    assert low == 0.0 and 0.03 < high < 0.04
    low, high = cal.wilson(50, 100)
    assert 0.39 < low < 0.41 and 0.59 < high < 0.61
    assert cal.wilson(0, 0) == (0.0, 1.0)
    assert cal.wilson(100, 100)[1] == 1.0


def test_enrollment_templates_are_the_mean_of_the_enrollment_session_only() -> None:
    clips = clips_for(["ana", "bia"])
    templates = cal.enroll(clips)
    assert {t.subject_ref for t in templates} == {"ana", "bia"}
    ana = next(t for t in templates if t.subject_ref == "ana")
    enrolled = [normalize(c.vector) for c in clips if c.speaker == "ana" and c.session == "enroll"]
    expected = normalize(tuple(np.mean(enrolled, axis=0)))
    assert np.allclose(ana.vector, expected)


# -- selection and evaluation -----------------------------------------------------


def test_clearly_separated_voices_get_thresholds_that_meet_the_targets() -> None:
    clips = clips_for(["ana", "bia", "caio", "dora", "eli"])
    chosen = cal.select_thresholds(cal.make_trials(clips, "calibrate"), far_target=0.005)
    assert chosen is not None

    metrics = cal.evaluate(cal.make_trials(clips, "holdout"), chosen)

    assert metrics.far_open.rate <= 0.01 and metrics.misid.rate <= 0.01
    assert metrics.frr.rate <= 0.10
    assert metrics.closed > 0 and metrics.open > 0


def test_two_voices_that_cannot_be_told_apart_leave_no_safe_thresholds() -> None:
    clips = clips_for(["ana", "bia", "twin"], like={"twin": ("ana", 0.97)}, noise=0.9)
    assert cal.select_thresholds(cal.make_trials(clips, "calibrate"), far_target=0.005) is None


def test_an_unenrolled_lookalike_counts_as_an_open_set_false_accept() -> None:
    clips = clips_for(["ana", "bia", "caio"])
    guest = clips_for(["guest"], like={"guest": ("ana", 0.9)})
    loose = Thresholds(min_similarity=0.2, min_margin=0.01)

    trials = cal.make_trials(clips + guest, "holdout", enrolled=["ana", "bia", "caio"])
    strict = cal.evaluate(trials, loose)

    assert strict.open > 0
    assert strict.far_open.k > 0  # a guest that sounds like ana is accepted at a loose threshold


def test_replayed_audio_is_reported_apart_and_never_counts_as_a_false_accept() -> None:
    clips = clips_for(["ana", "bia", "caio"])
    replays = [
        cal.Clip("ana", "holdout", "pt", "replay", utterance("ana", noise=0.6, seed=900 + i))
        for i in range(10)
    ]
    chosen = Thresholds(min_similarity=0.5, min_margin=0.1)

    metrics = cal.evaluate(cal.make_trials(clips + replays, "holdout"), chosen)

    assert metrics.replay == 10
    assert metrics.replay_accepts.k == 10  # a faithful replay is accepted: that is the finding
    assert metrics.open == cal.evaluate(cal.make_trials(clips, "holdout"), chosen).open


def test_the_fast_evaluation_agrees_with_the_production_scorer_on_every_trial() -> None:
    # Two close voices make profiles the scorer calls confusable, so that rule is exercised too.
    clips = clips_for(
        ["ana", "bia", "caio", "twin"], noise=0.8, per_session=40,
        like={"twin": ("ana", 0.85)},
    )
    trials = cal.make_trials(clips, "holdout")
    confusable_seen = False

    for sim, margin in ((0.35, 0.08), (0.2, 0.02), (0.5, 0.2), (0.3, 0.01), (0.6, 0.05)):
        chosen = Thresholds(min_similarity=sim, min_margin=margin)
        fast = cal.decide(trials, chosen)
        for trial, got in zip(trials, fast, strict=True):
            templates = cal.enroll(clips, exclude=trial.speaker if trial.kind == "open" else None)
            scorer = SpeakerScorer(templates, chosen)
            confusable_seen |= bool(scorer.confusable)
            hint = scorer.identify(EmbeddingResult(trial.vector))
            expected = hint.subject_ref if hint.decision is Decision.MATCHED else None
            assert got == expected, (sim, margin, trial.kind, trial.speaker)
    assert confusable_seen


def test_a_pair_of_profiles_closer_than_the_margin_is_never_matched() -> None:
    def vec(x: float, y: float) -> tuple[float, ...]:
        return (x, y) + (0.0,) * (DIMENSIONS - 2)

    theta, phi = 0.14, 0.5  # profiles 0.14 rad apart; a voice 0.5 rad off, away from the other one
    clips = [
        cal.Clip("a", "enroll", "pt", "quiet", vec(1.0, 0.0)),
        cal.Clip("b", "enroll", "pt", "quiet", vec(math.cos(theta), math.sin(theta))),
        cal.Clip("a", "holdout", "pt", "quiet", vec(math.cos(phi), -math.sin(phi))),
    ]
    chosen = Thresholds(min_similarity=0.5, min_margin=0.05)
    (closed, *_rest) = [t for t in cal.make_trials(clips, "holdout") if t.kind == "closed"]

    assert closed.best - closed.second >= 0.05  # the top-two margin alone would let it through
    assert closed.gap < 0.05
    assert cal.decide([closed], chosen) == [None]
    hint = SpeakerScorer(cal.enroll(clips), chosen).identify(EmbeddingResult(closed.vector))
    assert hint.decision is Decision.AMBIGUOUS


# -- coverage and verdict ------------------------------------------------------------


def test_a_small_household_meets_the_numbers_but_not_the_release_coverage() -> None:
    clips = clips_for(["ana", "bia", "caio"])
    report = cal.build_report(clips, far_target=0.005)

    assert report["thresholds"] is not None
    assert report["verdict"] == "TARGET_MET_COVERAGE_UNMET"
    unmet = " ".join(report["coverage"]["unmet"])
    assert "pt" in unmet and "5" in unmet
    assert "replay" in unmet and "tv" in unmet


def test_a_dataset_that_meets_every_requirement_passes() -> None:
    conditions = ("quiet", "noisy", "tv", "near", "far", "phone")
    clips: list[cal.Clip] = []
    for locale in cal.LOCALES:
        speakers = [f"{locale}-s{i}" for i in range(5)]
        clips += clips_for(speakers, locale=locale, per_session=24, conditions=conditions)
        clips += [
            cal.Clip(s, "holdout", locale, "replay", utterance(s, noise=0.5, seed=5000 + i))
            for i, s in enumerate(speakers)
        ]
    report = cal.build_report(clips, far_target=0.005)

    assert report["coverage"]["unmet"] == []
    assert report["verdict"] == "PASS"


def test_unmet_targets_fail_and_offer_no_thresholds() -> None:
    clips = clips_for(["ana", "bia", "twin"], like={"twin": ("ana", 0.97)}, noise=0.9)
    report = cal.build_report(clips, far_target=0.005)

    assert report["thresholds"] is None
    assert report["verdict"] == "FAIL"


def test_the_report_names_no_speaker_and_holds_no_vector() -> None:
    clips = clips_for(["Maria Silva", "Joao Souza"])
    text = json.dumps(cal.build_report(clips, far_target=0.005))

    assert "Maria" not in text and "Joao" not in text
    assert "vector" not in text


# -- files and the consent gate -------------------------------------------------------


def _wav(path: Path, seconds: float = 1.5, rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tone = (np.sin(np.linspace(0, 440 * seconds, int(rate * seconds))) * 8000).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(tone.tobytes())


class FakeEmbedder:
    def __init__(self) -> None:
        self.calls = 0

    def embed(self, samples, sample_rate) -> EmbeddingResult:  # noqa: ANN001
        self.calls += 1
        return EmbeddingResult(utterance("ana", noise=0.3, seed=self.calls))

    def close(self) -> None:
        pass


def test_the_dataset_folder_is_read_by_session_locale_and_condition(tmp_path: Path) -> None:
    _wav(tmp_path / "spk1" / "enroll" / "pt-BR" / "quiet" / "a.wav")
    _wav(tmp_path / "spk1" / "holdout" / "en" / "phone" / "b.wav")
    (tmp_path / "spk1" / "notes.txt").parent.mkdir(exist_ok=True)
    (tmp_path / "spk1" / "notes.txt").write_text("not audio")
    _wav(tmp_path / "spk1" / "scratch" / "pt-BR" / "quiet" / "c.wav")  # unknown session

    clips, skipped = cal.load_dataset(tmp_path, FakeEmbedder())

    assert sorted((c.session, c.locale, c.condition) for c in clips) == [
        ("enroll", "pt", "quiet"), ("holdout", "en", "phone"),  # pt-BR folds to pt
    ]
    assert skipped == 1 and all(c.speaker == "spk1" for c in clips)


def test_a_clip_the_model_cannot_embed_is_skipped_and_counted(tmp_path: Path) -> None:
    class Failing:
        def embed(self, samples, sample_rate) -> EmbeddingResult:  # noqa: ANN001
            return EmbeddingResult(None, None)

    _wav(tmp_path / "spk1" / "enroll" / "pt-BR" / "quiet" / "a.wav")
    clips, skipped = cal.load_dataset(tmp_path, Failing())

    assert clips == [] and skipped == 1


def test_recording_refuses_without_the_speakers_consent(tmp_path: Path, capsys) -> None:  # noqa: ANN001
    code = cal.main([
        "record", "--root", str(tmp_path), "--speaker", "spk1", "--locale", "pt",
        "--session", "enroll", "--condition", "quiet", "--count", "1",
    ])

    assert code == 2
    assert "consent" in capsys.readouterr().err.lower()
    assert list(tmp_path.iterdir()) == []


def test_the_model_is_not_downloaded_until_the_notice_is_accepted(capsys) -> None:  # noqa: ANN001
    assert cal.main(["install-model"]) == 2
    assert "CC BY 4.0" in capsys.readouterr().err


def test_analysis_prints_the_release_verdict_and_writes_only_aggregates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clips = clips_for(["ana", "bia", "caio"])
    monkeypatch.setattr(cal, "load_dataset", lambda root, embedder: (clips, 0))
    monkeypatch.setattr(cal, "SpeakerEmbedder", lambda **_kw: FakeEmbedder())
    out = tmp_path / "report.json"

    code = cal.main(["analyze", "--root", str(tmp_path), "--out", str(out)])

    assert code == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["verdict"] == "TARGET_MET_COVERAGE_UNMET"
    assert "vector" not in out.read_text(encoding="utf-8")


# -- microphones ---------------------------------------------------------------------------

DEVICES = [
    {"name": "Speakers", "max_input_channels": 0, "hostapi": 0},
    {"name": "Headset Mic (USB)", "max_input_channels": 1, "hostapi": 0},
    {"name": "Headset Mic (USB)", "max_input_channels": 2, "hostapi": 1},
    {"name": "Realtek Mic input", "max_input_channels": 2, "hostapi": 0},
]
APIS = [{"name": "MME"}, {"name": "WASAPI"}]


def test_only_devices_that_can_record_are_offered_as_microphones() -> None:
    inputs = cal.list_inputs(DEVICES, APIS)

    assert [(m["index"], m["api"]) for m in inputs] == [(1, "MME"), (2, "WASAPI"), (3, "MME")]


def test_a_microphone_is_chosen_by_index_or_by_a_unique_piece_of_its_name() -> None:
    inputs = cal.list_inputs(DEVICES, APIS)

    assert cal.resolve_device(None, inputs) is None  # the system default
    assert cal.resolve_device("3", inputs) == 3
    assert cal.resolve_device("realtek", inputs) == 3
    for bad in ("0", "9", "headset", "nothing"):  # not an input, unknown, ambiguous, absent
        with pytest.raises(ValueError):
            cal.resolve_device(bad, inputs)


def test_the_level_of_a_recording_is_reported_in_decibels_below_full_scale() -> None:
    loud = np.full(1600, 0.1, dtype=np.float32)

    assert cal.level_dbfs(loud) == pytest.approx(-20.0, abs=0.1)
    assert cal.level_dbfs(np.zeros(1600, dtype=np.float32)) == -120.0
    assert cal.level_dbfs(np.zeros(0, dtype=np.float32)) == -120.0
