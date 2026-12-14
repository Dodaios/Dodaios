"""Self-echo TEXT guard shared by every voice surface (BUG-084, BUG-089).

Last line of defense behind the acoustic gates (barge-in energy floor,
post-TTS suppression window): when a "user" utterance that arrives during or
right after the assistant's own playback consists — fuzzily, STT garbles
echo — of nothing but words the assistant itself just spoke, it is the
speaker echo that slipped every acoustic gate, never a turn to answer.
Without this, ONE missed false barge loops forever: reply → echo transcribed
→ brain answers itself → new reply → new echo (the Mac test machine's
multi-turn self-conversation, 2026-07-18). Conservative by design:
total fuzzy containment in the assistant's own recent words is required, so a
genuine user answer that ADDS anything is always kept (fail-open).

The logic originated as pipeline-private methods (BUG-084); it lives here so
the classic pipeline and the realtime session (BUG-089) share ONE
implementation instead of drifting copies. Deliberately dependency-light
(``re``/``difflib``/``deque``/``time`` only) so the optional realtime stack
imports it without touching the pipeline module.
"""

from __future__ import annotations

import difflib
import logging
import math
import re
import time
from collections import deque
from typing import Any, Final

log = logging.getLogger(__name__)

DEFAULT_OUTPUT_LATENCY_CAP_S: Final[float] = 1.5
DEFAULT_HEADLESS_OUTPUT_LATENCY_FALLBACK_S: Final[float] = 0.0

__all__ = [
    "DEFAULT_HEADLESS_OUTPUT_LATENCY_FALLBACK_S",
    "DEFAULT_OUTPUT_LATENCY_CAP_S",
    "SelfEchoGuard",
    "compute_post_speech_suppression_s",
    "resolve_output_latency_s",
]


class SelfEchoGuard:
    """Remembers recently voiced assistant text and judges suspected echoes."""

    WINDOW_S = 6.0
    REF_TTL_S = 30.0
    MIN_TOKENS = 3
    # 0.8, not lower: at 0.75 near-misses like "gut"→"guten" (ratio exactly
    # 0.75) count as contained and a genuine short user answer built from the
    # assistant's own words plus one inflected token would be eaten. Real STT
    # echo garble sits above 0.8:
    # "misch"→"mich" 0.89, "hörn"→"hören" 0.89.  # i18n-allow: garble anchors
    FUZZY_CUTOFF = 0.8
    # BUG-101: utterances below MIN_TOKENS used to be exempt entirely — and
    # the observed during-playback echo phantoms are exactly that short (the
    # barge capture window truncates the echo: a lone "Thanksgiving", a cut
    # "Voraus, wo" of the assistant's own "voraus, wofür ...").  # i18n-allow: forensic quotes
    # Short utterances are therefore judged on explicit caller opt-in
    # (``judge_short=True``, barge-capture context only), and STRICTLY:
    # exact token containment (no fuzzy matching — a garbled token fails open), a
    # single-token utterance must be a substantial word (length floor below)
    # so interjections ("ja", "ok") always reach their handlers, and only the
    # FINAL token of a multi-token utterance may match as a word prefix
    # (the capture cuts mid-word). Exactness is also what keeps command words
    # safe: "stopp" never strictly matches a spoken "stoppen".  # i18n-allow: command anchors
    SHORT_SINGLE_TOKEN_MIN_LEN = 4
    SHORT_PREFIX_MIN_LEN = 2

    def __init__(self) -> None:
        # (slot, tokens, registered_ns); slot=None entries are append-only.
        self._refs: deque[tuple[str | None, list[str], int]] = deque(maxlen=8)
        self.activity_ns: int = 0

    @staticmethod
    def tokens(text: str) -> list[str]:
        return re.findall(r"\w+", text.lower())

    def register(self, text: str, *, slot: str | None = None) -> None:
        """Remember text the assistant is about to voice as an echo reference.

        ``slot`` makes a reference replaceable: re-registering the same slot
        removes the previous snapshot and appends the new one, so a cumulative
        per-turn transcript occupies ONE deque entry instead of evicting every
        other reference with its own growing prefixes.
        """
        tokens = self.tokens(text)
        if not tokens:
            return
        if slot is not None:
            for index, (ref_slot, _tokens, _ns) in enumerate(self._refs):
                if ref_slot == slot:
                    del self._refs[index]
                    break
        self._refs.append((slot, tokens, time.time_ns()))
        self.touch()

    def touch(self, activity_ns: int | None = None, *, force: bool = False) -> None:
        """Stamp "assistant audio is active around ``activity_ns``".

        Accepts a FUTURE stamp: the realtime session dates activity forward to
        the estimated physical playback drain, because provider audio arrives
        faster than realtime and the surface never reports the drain back. By
        default the stamp only ever advances, so a plain touch cannot pull an
        armed horizon back; ``force=True`` overwrites (barge-in/cancel resets
        the horizon to "now", tests set a synthetic past).
        """
        stamp = int(time.time_ns() if activity_ns is None else activity_ns)
        if force:
            self.activity_ns = stamp
        else:
            self.activity_ns = max(self.activity_ns, stamp)

    def is_echo(self, text: str, *, judge_short: bool = False) -> bool:
        """True when ``text`` is (fuzzily) contained in recent assistant speech.

        Only consulted while playback activity is recent (``WINDOW_S``);
        outside that window a user may echo the assistant verbatim all they
        want. Tokens match fuzzily (``difflib``-ratio ≥ ``FUZZY_CUTOFF``)
        because STT garbles echo (see the ratio anchors at ``FUZZY_CUTOFF``
        above), but every utterance token must still match. One genuinely novel
        token can change the meaning of a short follow-up and therefore fails
        open. Utterances shorter than ``MIN_TOKENS`` are by default never
        judged — a short user ANSWER is legitimately built from the
        assistant's own words, e.g. answering a yes/no offer with the
        offer's own verb, and
        must always reach its handler. Only a caller that KNOWS the input
        originated from a local barge capture during active playback (the
        echo path, BUG-101) opts in via ``judge_short=True``, which applies
        the STRICT rules of ``_strictly_contained``. References are
        checked per spoken phrase plus the concatenation of the two newest
        phrases, so an echo spanning a sentence boundary still matches without
        building a large session-wide vocabulary union.
        """
        if self.activity_ns <= 0:
            return False
        now_ns = time.time_ns()
        if now_ns - self.activity_ns > int(self.WINDOW_S * 1e9):
            return False
        utterance = self.tokens(text)
        if not utterance:
            return False
        strict_short = len(utterance) < self.MIN_TOKENS
        if strict_short and not judge_short:
            return False
        if (
            strict_short
            and len(utterance) == 1
            and len(utterance[0]) < self.SHORT_SINGLE_TOKEN_MIN_LEN
        ):
            # Interjections and command words ("ja", "ok") are never judged.
            return False
        ttl_ns = int(self.REF_TTL_S * 1e9)
        fresh = [tokens for _slot, tokens, ref_ns in self._refs if now_ns - ref_ns <= ttl_ns]
        if not fresh:
            return False
        candidates = list(fresh)
        if len(fresh) >= 2:
            candidates.append(fresh[-2] + fresh[-1])
        for reference in candidates:
            if strict_short:
                if self._strictly_contained(utterance, reference):
                    return True
            elif all(
                token in reference
                or difflib.get_close_matches(
                    token,
                    reference,
                    n=1,
                    cutoff=self.FUZZY_CUTOFF,
                )
                for token in utterance
            ):
                return True
        return False

    @classmethod
    def _strictly_contained(
        cls, utterance: list[str], reference: list[str]
    ) -> bool:
        """Exact-containment judgment for sub-``MIN_TOKENS`` utterances.

        Every token must appear verbatim in the reference; only the FINAL
        token of a multi-token utterance may instead be a prefix of a
        reference word, because the barge capture window cuts echo mid-word
        ("wo" ← "wofür"). No fuzzy matching: one  # i18n-allow: forensic quote
        garbled or novel token means this is not provably our echo, and the
        guard fails open.
        """
        for index, token in enumerate(utterance):
            if token in reference:
                continue
            is_final_of_many = len(utterance) > 1 and index == len(utterance) - 1
            if (
                is_final_of_many
                and len(token) >= cls.SHORT_PREFIX_MIN_LEN
                and any(word.startswith(token) for word in reference)
            ):
                continue
            return False
        return True


def _coerce_bounded_seconds(value: object, *, cap_s: float) -> float:
    """Parse a latency-like value into a finite non-negative float <= ``cap_s``."""
    raw = value
    if isinstance(raw, (tuple, list)):
        raw = raw[-1] if raw else 0.0
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return 0.0
    try:
        seconds = float(raw)
    except ValueError as exc:
        log.debug("echo_guard: ignoring non-numeric latency value %r (%s)", raw, exc)
        return 0.0
    if not math.isfinite(seconds) or seconds <= 0.0:
        return 0.0
    return min(seconds, cap_s)


def _probe_default_output_latency_s(*, cap_s: float, device: object = None) -> float:
    """Best-effort PortAudio output-device latency probe (headless-safe).

    Returns ``0.0`` whenever ``sounddevice``/PortAudio is absent or no output
    device is available, so headless servers and test runners never fail.
    """
    try:
        import sounddevice as sd  # noqa: PLC0415 - optional audio backend
    except Exception as exc:  # noqa: BLE001  # broad-except: headless hosts omit PortAudio
        log.debug("echo_guard: sounddevice unavailable; skipping output latency probe: %s", exc)
        return 0.0
    try:
        info = (
            sd.query_devices(device, kind="output")
            if device is not None
            else sd.query_devices(kind="output")
        )
    except Exception as exc:  # noqa: BLE001  # broad-except: no output hardware on headless hosts
        log.debug("echo_guard: PortAudio output latency query skipped: %s", exc)
        return 0.0
    if not isinstance(info, dict):
        return 0.0
    for key in ("default_high_output_latency", "default_low_output_latency"):
        latency = _coerce_bounded_seconds(info.get(key), cap_s=cap_s)
        if latency > 0.0:
            return latency
    return 0.0


def resolve_output_latency_s(
    player: Any = None,
    *,
    max_latency_s: float = DEFAULT_OUTPUT_LATENCY_CAP_S,
    fallback_s: float = DEFAULT_HEADLESS_OUTPUT_LATENCY_FALLBACK_S,
    probe_device: bool = False,
) -> float:
    """Return bounded speaker output latency in seconds for anti-echo gating.

    Reads ``player.output_latency_s`` first (the active PortAudio stream's
    reported latency). When no active stream reports a positive figure and
    ``probe_device=True``, falls back to a headless-safe PortAudio device
    query. Missing, malformed, non-finite, or unavailable hardware values
    degrade cleanly to ``fallback_s`` clamped into ``[0.0, max_latency_s]``.
    """
    cap_s = _coerce_bounded_seconds(max_latency_s, cap_s=10.0)
    if cap_s <= 0.0:
        return 0.0
    if player is not None:
        try:
            reported = getattr(player, "output_latency_s", None)
        except Exception as exc:  # noqa: BLE001  # broad-except: broken audio backend degrades to fallback
            log.debug("echo_guard: failed reading player.output_latency_s; using fallback: %s", exc)
            reported = None
        latency = _coerce_bounded_seconds(reported, cap_s=cap_s)
        if latency > 0.0:
            return latency
    if probe_device:
        device = getattr(player, "_device", None) if player is not None else None
        probed = _probe_default_output_latency_s(cap_s=cap_s, device=device)
        if probed > 0.0:
            return probed
    return _coerce_bounded_seconds(fallback_s, cap_s=cap_s)


def compute_post_speech_suppression_s(
    base_s: float,
    *,
    player: Any = None,
    max_latency_s: float = DEFAULT_OUTPUT_LATENCY_CAP_S,
    fallback_s: float = DEFAULT_HEADLESS_OUTPUT_LATENCY_FALLBACK_S,
    probe_device: bool = False,
) -> tuple[float, float]:
    """Return ``(total_suppression_s, output_latency_s)`` after assistant speech.

    When ``base_s <= 0`` (caller explicitly disabled post-speech suppression),
    returns ``(0.0, 0.0)`` so the disable switch stays authoritative. Otherwise
    extends the base cooldown by the active output device's bounded latency so
    speaker buffer drain cannot leak back into the microphone as self-echo.
    """
    try:
        base = float(base_s)
    except (TypeError, ValueError) as exc:
        log.debug("echo_guard: ignoring invalid post-speech base_s=%r (%s)", base_s, exc)
        return 0.0, 0.0
    if not math.isfinite(base) or base <= 0.0:
        return 0.0, 0.0
    latency_s = resolve_output_latency_s(
        player,
        max_latency_s=max_latency_s,
        fallback_s=fallback_s,
        probe_device=probe_device,
    )
    return base + latency_s, latency_s
