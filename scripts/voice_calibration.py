"""Release calibration of speaker matching (BL-010 T08, NFR-03).

Records consented speech, or reads a folder of it, and reports how the speaker
matcher behaves on it: the thresholds that meet the targets, the error rates
with confidence intervals per locale and the coverage the release gate still
lacks. The dataset never enters the repository and never leaves this computer;
reports hold counts and rates only, no names, audio or voiceprints.

    python scripts/voice_calibration.py install-model --accept-notice
    python scripts/voice_calibration.py record --root D:/voice-data --speaker s1 \
        --locale pt --session enroll --condition quiet --count 5 --consent
    python scripts/voice_calibration.py analyze --root D:/voice-data

Dataset layout: ``<root>/<speaker>/<session>/<locale>/<condition>/<name>.wav``
with sessions ``enroll`` (three or more prompted recordings), ``calibrate``
(picks the thresholds) and ``holdout`` (measures them). The condition
``replay`` marks a genuine voice played back through a speaker; it is reported
apart and never counts as a false accept. Phone audio goes in the condition
``phone``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import re
import statistics
import sys
import time
import wave
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from dodaios.i18n.locales import SUPPORTED_LOCALES  # noqa: E402
from dodaios.speech.speaker_embedding import (  # noqa: E402
    SPEAKER_MODEL_NOTICE,
    EmbeddingResult,
    SpeakerEmbedder,
    install_speaker_model,
)
from dodaios.speech.speaker_identity import MIN_RECORDINGS, Thresholds, normalize  # noqa: E402
from dodaios.speech.voice_profiles import Template  # noqa: E402

LOCALES: tuple[str, ...] = SUPPORTED_LOCALES
SESSIONS = ("enroll", "calibrate", "holdout")
REQUIRED_CONDITIONS = ("quiet", "noisy", "tv", "near", "far", "phone")
MIN_SPEAKERS = 5
MIN_TRIALS = 100
TARGET_FAR = 0.01
TARGET_FRR = 0.10
RATE = 16000
PROMPTS = (
    "Describe what you did this morning.",
    "Explain how you would make your favourite meal.",
    "Tell a short story about a trip you took.",
    "Describe the room you are in right now.",
    "Explain what you plan to do tomorrow.",
    "Talk about a film, book or game you like.",
    "Describe your way home from work or school.",
    "Give directions from your door to the nearest shop.",
)
_NAME = re.compile(r"[A-Za-z0-9_-]{1,32}")
_SILENT = -math.inf


@dataclass(frozen=True, slots=True)
class Clip:
    """One utterance reduced to its voiceprint; the audio is not kept."""

    speaker: str
    session: str
    locale: str
    condition: str
    vector: tuple[float, ...]
    embed_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class Trial:
    """One utterance scored against a set of profiles."""

    kind: str  # closed: enrolled speaker, open: not enrolled, replay: played-back voice
    speaker: str
    locale: str
    condition: str
    vector: tuple[float, ...]
    best: float
    second: float
    winner: str
    gap: float  # distance from the winner to its nearest other profile


@dataclass(frozen=True, slots=True)
class Rate:
    k: int
    n: int

    @property
    def rate(self) -> float:
        return self.k / self.n if self.n else 0.0

    @property
    def ci(self) -> tuple[float, float]:
        return wilson(self.k, self.n)

    def public(self) -> dict[str, Any]:
        low, high = self.ci
        return {"k": self.k, "n": self.n, "rate": round(self.rate, 4),
                "ci95": [round(low, 4), round(high, 4)]}


@dataclass(frozen=True, slots=True)
class Metrics:
    closed: int
    open: int
    replay: int
    frr: Rate  # an enrolled speaker not matched to themselves
    misid: Rate  # an enrolled speaker matched to someone else
    far_open: Rate  # a voice nobody enrolled matched to a profile
    replay_accepts: Rate  # a played-back voice matched to its speaker
    unknown: int
    ambiguous: int

    def public(self) -> dict[str, Any]:
        return {
            "closed_trials": self.closed, "open_trials": self.open, "replay_trials": self.replay,
            "frr": self.frr.public(), "misidentified": self.misid.public(),
            "false_accept_unenrolled": self.far_open.public(),
            "replay_accepted": self.replay_accepts.public(),
            "unknown": self.unknown, "ambiguous": self.ambiguous,
        }


class Embedder(Protocol):
    def embed(self, samples: Sequence[float], sample_rate: int) -> EmbeddingResult: ...


# -- arithmetic ---------------------------------------------------------------


def wilson(k: int, n: int) -> tuple[float, float]:
    """95% Wilson score interval; 0 to 1 when there is nothing to measure."""
    if n <= 0:
        return 0.0, 1.0
    z = 1.96
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (0.0 if k == 0 else max(0.0, centre - half), 1.0 if k == n else min(1.0, centre + half))


def enroll(
    clips: Sequence[Clip], *, exclude: str | None = None, only: Sequence[str] | None = None
) -> list[Template]:
    """Each speaker's profile, made as the app makes it: the mean of their enrollment prints."""
    grouped: dict[str, list[tuple[float, ...]]] = {}
    for clip in clips:
        if clip.session != "enroll" or clip.speaker == exclude:
            continue
        if only is not None and clip.speaker not in only:
            continue
        grouped.setdefault(clip.speaker, []).append(normalize(clip.vector))
    return [
        Template(speaker, speaker, normalize(tuple(float(v) for v in np.mean(vectors, axis=0))))
        for speaker, vectors in sorted(grouped.items())
        if len(vectors) >= 1
    ]


def _trial(kind: str, clip: Clip, templates: Sequence[Template]) -> Trial:
    matrix = np.array([t.vector for t in templates], dtype=np.float64)
    scores = matrix @ np.array(normalize(clip.vector), dtype=np.float64)
    order = np.argsort(scores)[::-1]
    winner = int(order[0])
    second = float(scores[order[1]]) if len(order) > 1 else _SILENT
    gap = math.inf
    if len(templates) > 1:
        distances = 1.0 - matrix @ matrix[winner]
        distances[winner] = math.inf
        gap = float(distances.min())
    return Trial(
        kind, clip.speaker, clip.locale, clip.condition, clip.vector,
        float(scores[winner]), second, templates[winner].subject_ref, gap,
    )


def make_trials(
    clips: Sequence[Clip], session: str, *, enrolled: Sequence[str] | None = None
) -> list[Trial]:
    """Score every utterance of ``session`` against the profiles the release would hold.

    An enrolled speaker gives a closed trial against every profile and an open
    one against every profile but their own, so each utterance also stands in
    for a voice nobody enrolled. A speaker who is not enrolled gives an open
    trial. A replay is scored against every profile and kept apart.
    """
    names = sorted({c.speaker for c in clips if c.session == "enroll"}) if enrolled is None \
        else sorted(enrolled)
    everyone = enroll(clips, only=names)
    trials: list[Trial] = []
    for clip in clips:
        if clip.session != session or not everyone:
            continue
        member = clip.speaker in names
        if clip.condition == "replay":
            if member:
                trials.append(_trial("replay", clip, everyone))
            continue
        if member:
            trials.append(_trial("closed", clip, everyone))
            rest = [t for t in everyone if t.subject_ref != clip.speaker]
            if rest:
                trials.append(_trial("open", clip, rest))
        else:
            trials.append(_trial("open", clip, everyone))
    return trials


def decide(trials: Sequence[Trial], th: Thresholds) -> list[str | None]:
    """The matched profile of each trial, by the same rule as the production scorer."""
    return [
        t.winner
        if t.best >= th.min_similarity
        and t.best - t.second >= th.min_margin
        and t.gap >= th.min_margin
        else None
        for t in trials
    ]


def evaluate(trials: Sequence[Trial], th: Thresholds) -> Metrics:
    matched = decide(trials, th)
    closed = opened = replay = correct = misid = far = replay_ok = unknown = ambiguous = 0
    for trial, got in zip(trials, matched, strict=True):
        if trial.kind == "closed":
            closed += 1
            if got == trial.speaker:
                correct += 1
            elif got is not None:
                misid += 1
            elif trial.best < th.min_similarity:
                unknown += 1
            else:
                ambiguous += 1
        elif trial.kind == "open":
            opened += 1
            far += got is not None
        else:
            replay += 1
            replay_ok += got == trial.speaker
    return Metrics(
        closed, opened, replay, Rate(closed - correct, closed), Rate(misid, closed),
        Rate(far, opened), Rate(replay_ok, replay), unknown, ambiguous,
    )


def select_thresholds(
    trials: Sequence[Trial], *, far_target: float, frr_target: float = TARGET_FRR
) -> Thresholds | None:
    """The grid point with the fewest rejections that keeps both false-accept rates in target.

    ``None`` when no point meets both targets, or when there is nothing to measure.
    """
    scored = [t for t in trials if t.kind in {"closed", "open"}]
    closed = np.array([t.kind == "closed" for t in scored])
    if not closed.any() or closed.all():
        return None
    best = np.array([t.best for t in scored])
    second = np.array([t.second for t in scored])
    gap = np.array([t.gap for t in scored])
    own = np.array([t.winner == t.speaker for t in scored])
    chosen: tuple[float, int, int] | None = None
    for sim in range(20, 96):
        for margin in range(1, 41):
            matched = (best >= sim / 100) & (best - second >= margin / 100) & (gap >= margin / 100)
            frr = 1.0 - float((matched & own & closed).sum()) / float(closed.sum())
            misid = float((matched & ~own & closed).sum()) / float(closed.sum())
            far = float((matched & ~closed).sum()) / float((~closed).sum())
            if misid > far_target or far > far_target or frr > frr_target:
                continue
            if chosen is None or (frr, -(sim + margin)) < (chosen[0], -(chosen[1] + chosen[2])):
                chosen = (frr, sim, margin)
    return None if chosen is None else Thresholds(chosen[1] / 100, chosen[2] / 100)


# -- coverage and report ------------------------------------------------------------


def _locale(value: str) -> str:
    return re.split(r"[-_]", value.strip().lower())[0]


def coverage(clips: Sequence[Clip]) -> dict[str, Any]:
    """What NFR-03 still lacks: speakers, trials and conditions per locale, and replay audio."""
    unmet: list[str] = []
    per_locale: dict[str, Any] = {}
    for locale in LOCALES:
        held = [c for c in clips if c.session == "holdout" and c.locale == locale
                and c.condition != "replay"]
        speakers = {c.speaker for c in held}
        conditions = {c.condition for c in held}
        per_locale[locale] = {
            "speakers": len(speakers), "holdout_trials": len(held),
            "conditions": sorted(conditions),
        }
        if not held:
            unmet.append(f"{locale}: no holdout data")
            continue
        if len(speakers) < MIN_SPEAKERS:
            unmet.append(f"{locale}: {len(speakers)} of {MIN_SPEAKERS} speakers")
        if len(held) < MIN_TRIALS:
            unmet.append(f"{locale}: {len(held)} of {MIN_TRIALS} genuine and impostor trials")
        unmet += [f"{locale}: no {c} audio" for c in REQUIRED_CONDITIONS if c not in conditions]
    enrolments: dict[str, int] = {}
    for clip in clips:
        if clip.session == "enroll":
            enrolments[clip.speaker] = enrolments.get(clip.speaker, 0) + 1
    short = sum(1 for n in enrolments.values() if n < MIN_RECORDINGS)
    if short:
        unmet.append(f"{short} speaker(s) with fewer than {MIN_RECORDINGS} enrollment recordings")
    if not any(c.condition == "replay" and c.session == "holdout" for c in clips):
        unmet.append("replay: no replayed-voice trials")
    return {"unmet": unmet, "per_locale": per_locale}


def _meets(metrics: Metrics) -> bool:
    return (
        metrics.closed > 0 and metrics.open > 0
        and metrics.far_open.rate <= TARGET_FAR and metrics.misid.rate <= TARGET_FAR
        and metrics.frr.rate <= TARGET_FRR
    )


def _latency(clips: Sequence[Clip]) -> dict[str, Any] | None:
    times = sorted(c.embed_ms for c in clips if c.embed_ms > 0)
    if not times:
        return None
    return {
        "clips": len(times),
        "embed_ms_p50": round(statistics.median(times), 1),
        "embed_ms_p95": round(times[min(len(times) - 1, int(len(times) * 0.95))], 1),
    }


def build_report(
    clips: Sequence[Clip], *, far_target: float = 0.005, revision: str = ""
) -> dict[str, Any]:
    chosen = select_thresholds(make_trials(clips, "calibrate"), far_target=far_target)
    report: dict[str, Any] = {
        "schema": 1,
        "revision": revision,
        "targets": {"far": TARGET_FAR, "frr": TARGET_FRR, "calibration_far": far_target},
        "speakers": len({c.speaker for c in clips if c.session == "enroll"}),
        "coverage": coverage(clips),
        "latency": _latency(clips),
        "thresholds": None,
        "holdout": None,
        "per_locale": {},
    }
    if chosen is None:
        report["verdict"] = "FAIL"
        return report
    holdout = make_trials(clips, "holdout")
    overall = evaluate(holdout, chosen)
    by_locale = {
        locale: evaluate([t for t in holdout if t.locale == locale], chosen)
        for locale in LOCALES if any(t.locale == locale for t in holdout)
    }
    report["thresholds"] = {"min_similarity": chosen.min_similarity,
                            "min_margin": chosen.min_margin}
    report["holdout"] = overall.public()
    report["per_locale"] = {loc: m.public() for loc, m in by_locale.items()}
    meets = _meets(overall) and all(_meets(m) for m in by_locale.values())
    if not meets:
        report["verdict"] = "FAIL"
    elif report["coverage"]["unmet"]:
        report["verdict"] = "TARGET_MET_COVERAGE_UNMET"
    else:
        report["verdict"] = "PASS"
    return report


# -- files --------------------------------------------------------------------------------


def _read_wav(path: Path) -> tuple[list[float], int] | None:
    try:
        with wave.open(str(path), "rb") as src:
            if src.getsampwidth() != 2:
                return None
            channels, rate = src.getnchannels(), src.getframerate()
            raw = np.frombuffer(src.readframes(src.getnframes()), dtype="<i2")
    except (wave.Error, EOFError, OSError):
        return None
    audio = raw.reshape(-1, channels).mean(axis=1) if channels > 1 else raw
    return (audio.astype(np.float32) / 32768.0).tolist(), rate


def load_dataset(root: Path, embedder: Embedder) -> tuple[list[Clip], int]:
    """Embed every recording in the layout; the second value counts skipped files."""
    clips: list[Clip] = []
    skipped = 0
    for path in sorted(root.glob("*/*/*/*/*.wav")):
        speaker, session, locale, condition = path.relative_to(root).parts[:4]
        locale = _locale(locale)
        if session not in SESSIONS or locale not in LOCALES:
            skipped += 1
            continue
        audio = _read_wav(path)
        if audio is None:
            skipped += 1
            continue
        started = time.perf_counter()
        result = embedder.embed(*audio)
        elapsed = (time.perf_counter() - started) * 1000
        if result.vector is None:
            skipped += 1
            continue
        clips.append(Clip(speaker, session, locale, condition.lower(), result.vector, elapsed))
    return clips, skipped


# -- microphones -------------------------------------------------------------------------


def list_inputs(devices: Sequence[Any], apis: Sequence[Any]) -> list[dict[str, Any]]:
    """The devices that can record, with the audio API each one is reached through."""
    return [
        {"index": i, "name": str(d["name"]), "api": str(apis[d["hostapi"]]["name"]),
         "channels": int(d["max_input_channels"])}
        for i, d in enumerate(devices) if int(d["max_input_channels"]) > 0
    ]


def resolve_device(spec: str | None, inputs: Sequence[dict[str, Any]]) -> int | None:
    """None for the system default, else the index of the one input the text names."""
    if spec is None:
        return None
    if spec.isdigit():
        if int(spec) in {m["index"] for m in inputs}:
            return int(spec)
        raise ValueError(f"device {spec} is not a microphone; run the 'mics' command to list them")
    found = [m["index"] for m in inputs if spec.lower() in m["name"].lower()]
    if len(found) != 1:
        raise ValueError(
            f"'{spec}' matches {len(found)} microphones; use the number from the 'mics' command")
    return int(found[0])


def level_dbfs(audio: Any) -> float:
    """Loudness of a float recording in dB below full scale (-120 for silence)."""
    samples = np.asarray(audio, dtype=np.float32)
    if samples.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(samples**2)))
    return max(-120.0, 20.0 * math.log10(rms)) if rms > 0 else -120.0


def _mics(args: argparse.Namespace) -> int:
    import sounddevice as sd

    inputs = list_inputs(sd.query_devices(), sd.query_hostapis())
    default = sd.default.device[0]
    for m in inputs:
        mark = "   <- default" if m["index"] == default else ""
        print(f"{m['index']:>3}  {m['name']}  [{m['api']}]{mark}")
    if not args.check:
        print("\nRun again with --check and speak while it listens to see each level.")
        return 0
    print("\nSpeak normally until the list ends (about 2 s per microphone).")
    print("A good level is above -35 dB.")
    for m in inputs:
        try:
            audio = sd.rec(int(2 * RATE), samplerate=RATE, channels=1, device=m["index"],
                           dtype="float32")
            sd.wait()
        except sd.PortAudioError as error:
            print(f"{m['index']:>3}  cannot record here: {error}")
            continue
        db = level_dbfs(audio)
        print(f"{m['index']:>3}  {db:6.1f} dB  {'#' * max(0, int((db + 70) / 2))}")
    return 0


# -- commands ----------------------------------------------------------------------------


def _record(args: argparse.Namespace) -> int:
    if not args.consent:
        print("Recording needs --consent: the speaker must agree to being recorded for "
              "calibration (the audio stays on this computer).", file=sys.stderr)
        return 2
    locale = _locale(args.locale)
    if not _NAME.fullmatch(args.speaker) or locale not in LOCALES or args.session not in SESSIONS \
            or not _NAME.fullmatch(args.condition):
        print("Use a short id for --speaker, a supported --locale "
              f"({', '.join(LOCALES)}), --session {'/'.join(SESSIONS)} and a --condition word.",
              file=sys.stderr)
        return 2
    import sounddevice as sd

    try:
        device = resolve_device(args.device, list_inputs(sd.query_devices(), sd.query_hostapis()))
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    folder = args.root / args.speaker / args.session / locale / args.condition.lower()
    folder.mkdir(parents=True, exist_ok=True)
    note = args.root / args.speaker / "consent.json"
    if not note.exists():
        note.write_text(json.dumps({
            "consent": True, "recorded_at": datetime.now(UTC).isoformat(),
            "purpose": "local voice calibration of speaker matching",
        }), encoding="utf-8")
    existing = len(list(folder.glob("*.wav")))
    for i in range(args.count):
        number = existing + i
        print(f"\n[{i + 1}/{args.count}] {PROMPTS[number % len(PROMPTS)]}")
        input(f"Press Enter, then speak in '{locale}' for about {args.seconds:.0f} s... ")
        audio = sd.rec(int(args.seconds * RATE), samplerate=RATE, channels=1, device=device,
                       dtype="int16")
        sd.wait()
        target = folder / f"{number:03d}.wav"
        with wave.open(str(target), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(audio.tobytes())
        db = level_dbfs(audio.astype(np.float32) / 32768.0)
        print(f"saved  ({db:.0f} dB)" + ("  very quiet: check the microphone with the 'mics' "
                                         "command and record it again" if db < -40 else ""))
    return 0


def _install_model(args: argparse.Namespace) -> int:
    if not args.accept_notice:
        print(SPEAKER_MODEL_NOTICE, file=sys.stderr)
        print("Re-run with --accept-notice to download the model.", file=sys.stderr)
        return 2
    path = install_speaker_model(notice_accepted=True, progress=print)
    print(f"Speaker model installed at {path}")
    return 0


def _analyze(args: argparse.Namespace) -> int:
    embedder = SpeakerEmbedder(deadline_s=30.0)
    try:
        clips, skipped = load_dataset(args.root, embedder)
    finally:
        embedder.close()
    if not clips:
        print(f"No usable recordings under {args.root} ({skipped} skipped). "
              "Is the speaker model installed (install-model --accept-notice)?", file=sys.stderr)
        return 3
    report = build_report(clips, far_target=args.far_target, revision=args.revision)
    report["skipped_files"] = skipped
    out = args.out or args.root / "calibration-report.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    _summary(report)
    print(f"\nReport: {out}")
    return 1 if report["verdict"] == "FAIL" else 0


def _summary(report: dict[str, Any]) -> None:
    print(f"\nVerdict: {report['verdict']}   speakers: {report['speakers']}")
    if report["thresholds"]:
        print(f"Thresholds: similarity {report['thresholds']['min_similarity']}, "
              f"margin {report['thresholds']['min_margin']}")
        hold = report["holdout"]
        for key in ("frr", "misidentified", "false_accept_unenrolled", "replay_accepted"):
            rate = hold[key]
            print(f"  {key}: {rate['k']}/{rate['n']} = {rate['rate']:.2%}  95% CI {rate['ci95']}")
    else:
        print("No thresholds meet the targets on this dataset.")
    if report["coverage"]["unmet"]:
        print("Release coverage still missing:")
        for item in report["coverage"]["unmet"]:
            print(f"  - {item}")
    if report["latency"]:
        print(f"Embedding latency: {report['latency']}")


def main(argv: Sequence[str] | None = None) -> int:
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)

    model = commands.add_parser("install-model", help="download the pinned speaker model")
    model.add_argument("--accept-notice", action="store_true",
                       help="accept the model notice (CC BY 4.0) and download")
    model.set_defaults(run=_install_model)

    rec = commands.add_parser("record", help="record consented speech into the dataset layout")
    rec.add_argument("--root", type=Path, required=True)
    rec.add_argument("--speaker", required=True, help="a short id, not a name")
    rec.add_argument("--locale", required=True)
    rec.add_argument("--session", required=True, choices=SESSIONS)
    rec.add_argument("--condition", required=True,
                     help="quiet, noisy, tv, near, far, phone or replay")
    rec.add_argument("--count", type=int, default=5)
    rec.add_argument("--seconds", type=float, default=6.0)
    rec.add_argument("--consent", action="store_true", help="the speaker agreed to be recorded")
    rec.add_argument("--device", help="microphone number or part of its name (see 'mics')")
    rec.set_defaults(run=_record)

    mics = commands.add_parser("mics", help="list the microphones, optionally with a level check")
    mics.add_argument("--check", action="store_true",
                      help="listen 2 s on each one and show its level")
    mics.set_defaults(run=_mics)

    ana = commands.add_parser("analyze", help="measure the matcher on the dataset")
    ana.add_argument("--root", type=Path, required=True)
    ana.add_argument("--out", type=Path)
    ana.add_argument("--far-target", type=float, default=0.005,
                     help="false-accept rate to choose thresholds for (default 0.5%%)")
    ana.add_argument("--revision", default="", help="the commit this evidence belongs to")
    ana.set_defaults(run=_analyze)

    args = parser.parse_args(argv)
    return int(args.run(args))


if __name__ == "__main__":
    raise SystemExit(main())
