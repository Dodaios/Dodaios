"""Seat health: real call outcomes, parsed reset times, TTL verdicts, streaks."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from dodaios.brain import provider_health_ledger as ledger
from dodaios.brain import seat_health as sh
from dodaios.brain.background_policy import BackgroundDeferred

NOW = datetime(2026, 11, 10, 12, 0, 0).timestamp()


class Clock:
    def __init__(self, now: float = NOW) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def make(path: Path | None = None) -> tuple[sh.SeatHealth, Clock]:
    clock = Clock()
    return sh.SeatHealth(path, clock=clock), clock


# -- reset-time parsing ------------------------------------------------------
@pytest.mark.parametrize(
    ("message", "seconds"),
    [
        ("Rate limited. Try again in 2h 30m.", 9000),
        ("usage limit reached, resets in 45 minutes", 2700),
        ("Please retry after 120 seconds", 120),
        ("retry-after: 90", 90),
        ("You've hit your limit - resets 3pm", 3 * 3600),
        ("limit reached, resets at 15:30", 3.5 * 3600),
        ("resets 9am", 21 * 3600),  # already past today: tomorrow 09:00
        (
            "You've hit your usage limit. Visit https://chatgpt.com/codex/settings/usage "
            "or try again at Nov 17th, 2026 9:57 AM.",
            (datetime(2026, 11, 17, 9, 57, 0).timestamp() - NOW),
        ),
        (
            "You've hit your limit · resets Nov 15 at 12am (UTC)",
            (datetime.fromisoformat("2026-11-15T00:00:00+00:00").timestamp() - NOW),
        ),
        (
            "The usage limit for this model is used up. It resets at 2026-11-12T15:30:00Z.",
            (datetime.fromisoformat("2026-11-12T15:30:00+00:00").timestamp() - NOW),
        ),
    ],
)
def test_reset_time_is_read_from_the_message(message: str, seconds: float) -> None:
    got = sh.parse_reset_time(message, now=NOW)
    assert got is not None
    assert got - NOW == pytest.approx(seconds, abs=1)


@pytest.mark.parametrize("message", ["", "something broke", "resets 3", "try again in 400 days"])
def test_unparseable_or_absurd_reset_is_none(message: str) -> None:
    assert sh.parse_reset_time(message, now=NOW) is None


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("You've hit your usage limit. Try again at 9:57 PM.", datetime(2026, 11, 10, 21, 57)),
        ("You’ve hit your usage limit. Try again at 12:05 PM.", datetime(2026, 11, 10, 12, 5)),
        ("You've hit your limit · resets 12am", datetime(2026, 11, 11)),
        ("Your quota will reset after 46h35m3s.", datetime(2026, 11, 12, 10, 35, 3)),
    ],
)
def test_reset_clock_and_compact_duration(message: str, expected: datetime) -> None:
    assert sh.parse_reset_time(message, now=NOW) == expected.timestamp()


def test_legacy_limit_epoch_is_bounded() -> None:
    message = "Claude AI usage limit reached|1749924000"
    assert sh.parse_reset_time(message, now=1749923000) == 1749924000
    assert sh.parse_reset_time(message, now=1749924000) is None
    assert sh.parse_reset_time(message, now=1748924000) is None


@pytest.mark.parametrize(
    "text",
    [
        "Last request at 9:57 PM.",
        "Try again at 9",
        "Try again at 9:57:30 PM.",
        "Try again at 9:573 PM.",
        "Try again at 9:57 PM UTC.",
        "Try again at 9:57 PM tomorrow.",
        "Try again at 9:57 PM. Try again at 11:00 PM.",
        "Try again at 13:57 PM.",
        "Try again at 9:77 PM.",
        "Try again at 9:57 AM.",  # a past same-day retry, not tomorrow
        "resets 3pm (Invalid/Zone)",
        "resets 12:99 pm",
        "resets 3:000pm",
        "reset after 1h2bad",
        "reset after 1h 2bad",
        "reset after 46h35m-3s",
        "resets at 2026-11-11T12:15:00+00:99",
        "resets at 2026-11-11T12:15:00Z. Resets at 2026-11-12T12:15:00Z.",
        "Try again at Nov 11th, 2026 9:57 PM. Try again at Nov 12th, 2026 9:57 PM.",
        "Try again in 1h. Try again in 3h.",
        "Retry-After: 120. Retry-After: 240.",
        "Your limit will reset at 2026-11-10 15:26:14",  # provider timezone unspecified
        "Your usage limits will reset when your monthly cycle ends on 11/11/2026.",
    ],
)
def test_a_partial_or_ambiguous_time_is_not_a_deadline(text: str) -> None:
    assert sh.parse_reset_time(f"Usage limit reached. {text}", now=NOW) is None


def test_midnight_and_a_dated_retry_across_new_year() -> None:
    end = datetime(2026, 12, 31, 23).timestamp()
    after = datetime(2027, 1, 1, 0, 5).timestamp()
    assert sh.parse_reset_time("Try again at Jan 1st, 2027 12:05 AM.", now=end) == after
    assert sh.parse_reset_time("Try again at 12:05 AM.", now=after - 120) == after


@pytest.mark.parametrize(
    ("before", "clock", "expected"),
    [
        ("2026-03-28T16:00Z", "3pm", "2026-03-29T13:00Z"),
        ("2026-10-24T16:00Z", "3pm", "2026-10-25T14:00Z"),
        ("2026-03-28T16:00Z", "2:30am", None),  # skipped
        ("2026-10-24T16:00Z", "2:30am", None),  # repeated
    ],
)
def test_next_reset_uses_the_named_zones_calendar(
    before: str, clock: str, expected: str | None
) -> None:
    now = datetime.fromisoformat(before).timestamp()
    message = f"You've hit your session limit · resets {clock} (Europe/Berlin)"
    assert sh.parse_reset_time(message, now=now) == (
        datetime.fromisoformat(expected).timestamp() if expected else None
    )


# -- classification ----------------------------------------------------------
@pytest.mark.parametrize(
    ("message", "cls"),
    [
        ("HTTP 429 insufficient_quota", sh.CLASS_QUOTA),
        ("You've hit your usage limit", sh.CLASS_QUOTA),
        ("429 Too Many Requests", sh.CLASS_RATE),
        ("authentication failed or timed out", sh.CLASS_AUTH),
        ("Not logged in. Run codex login", sh.CLASS_AUTH),
        ("invalid model selection gemini-3.8-flash", sh.CLASS_MODEL),
        ("The selected model is unavailable on this ChatGPT subscription", sh.CLASS_MODEL),
        ("kaboom", sh.CLASS_OTHER),
    ],
)
def test_failures_fold_onto_a_seat_class(message: str, cls: str) -> None:
    assert sh.classify_seat_failure(message) == cls


# -- verdicts ----------------------------------------------------------------
def test_quota_holds_until_the_parsed_reset_then_clears() -> None:
    health, clock = make()
    health.record_failure("codex", "", "usage limit reached, try again in 2h")
    verdict = health.verdict("codex", "")
    assert verdict is not None and verdict.cls == sh.CLASS_QUOTA
    assert verdict.until == pytest.approx(NOW + 7200)
    assert "back around" in health.health_line("codex", "")
    clock.now = NOW + 7201
    assert health.verdict("codex", "") is None


def test_quota_without_a_time_uses_a_bounded_default() -> None:
    health, _ = make()
    health.record_failure("codex", "", "weekly limit reached")
    assert health.verdict("codex", "").until == pytest.approx(NOW + sh.QUOTA_WEEKLY_S)
    health.record_failure("claude", "", "quota exceeded")
    assert health.verdict("claude", "").until == pytest.approx(NOW + sh.QUOTA_DEFAULT_S)


def test_auth_verdict_lasts_six_hours_or_until_the_key_changes() -> None:
    health, clock = make()
    health.record_failure("openai", "", "401 invalid api key", credential="fp-old")
    assert health.verdict("openai", "", credential="fp-old").blocked is True
    assert health.verdict("openai", "", credential="fp-new") is None  # key replaced
    clock.now = NOW + sh.BLOCK_TTL_S - 1
    assert health.verdict("openai", "") is not None
    clock.now = NOW + sh.BLOCK_TTL_S + 1
    assert health.verdict("openai", "") is None


def test_a_model_verdict_only_blocks_that_model() -> None:
    health, _ = make()
    health.record_failure("codex", "", "invalid model selection x-1", model="x-1")
    assert health.verdict("codex", "", model="x-1").cls == sh.CLASS_MODEL
    assert health.verdict("codex", "", model="gpt-5.5") is None
    assert health.verdict("codex", "") is None


def test_seats_are_per_login() -> None:
    health, _ = make()
    health.record_failure("claude", "work", "usage limit reached")
    assert health.verdict("claude", "work") is not None
    assert health.verdict("claude", "home") is None


def test_a_success_clears_the_seat() -> None:
    health, _ = make()
    health.record_failure("codex", "", "usage limit reached")
    health.record_success("codex", "")
    assert health.verdict("codex", "") is None
    assert health.health_line("codex", "") == ""


def test_failure_counts_roll_per_class() -> None:
    health, clock = make()
    health.record_failure("codex", "", "usage limit reached")
    health.record_failure("codex", "", "kaboom")
    assert health.failure_counts("codex") == {sh.CLASS_QUOTA: 1, sh.CLASS_OTHER: 1}
    clock.now = NOW + 25 * 3600
    assert health.failure_counts("codex") == {}


def test_notice_fires_once_per_same_class_streak() -> None:
    health, _ = make()
    flags = [health.record_failure("codex", "", "usage limit reached").notify for _ in range(5)]
    assert flags == [False, False, True, False, False]
    # A different class restarts the streak, and so does a success.
    assert health.record_failure("codex", "", "401 unauthorized").notify is False
    health.record_success("codex", "")
    flags = [health.record_failure("codex", "", "usage limit reached").notify for _ in range(3)]
    assert flags == [False, False, True]


def test_unclassified_failures_never_notify() -> None:
    health, _ = make()
    assert not any(health.record_failure("codex", "", "kaboom").notify for _ in range(6))


def test_verdicts_survive_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "seat_health.json"
    first, clock = make(path)
    first.record_failure("codex", "", "401 unauthorized", credential="fp")
    second = sh.SeatHealth(path, clock=clock)
    assert second.verdict("codex", "").cls == sh.CLASS_AUTH
    second.forget("codex")
    assert sh.SeatHealth(path, clock=clock).verdict("codex", "") is None


def test_an_unreadable_record_starts_empty(tmp_path: Path) -> None:
    path = tmp_path / "seat_health.json"
    path.write_text("{not json", encoding="utf-8")
    assert sh.SeatHealth(path).verdict("codex", "") is None


# -- the callers -------------------------------------------------------------
def test_only_a_known_dead_fallback_is_skipped() -> None:
    health = sh.get_seat_health()
    assert sh.fallback_is_known_dead("openai", "gpt") is False
    health.record_failure("openai", "", "401 invalid api key")
    assert sh.fallback_is_known_dead("openai", "gpt") is True
    health.record_success("openai", "")
    assert sh.fallback_is_known_dead("openai", "gpt") is False


def test_background_work_waits_on_a_cooling_seat_and_never_swaps() -> None:
    health = sh.get_seat_health()
    attempts = [("codex", "m1"), ("claude", "m2")]
    assert sh.wait_out_cooling_seats(attempts) == attempts
    health.record_failure("codex", "", "usage limit reached, try again in 2h")
    assert sh.wait_out_cooling_seats(attempts) == [("claude", "m2")]
    health.record_failure("claude", "", "usage limit reached, try again in 1h")
    with pytest.raises(BackgroundDeferred) as raised:
        sh.wait_out_cooling_seats(attempts)
    assert raised.value.code == "seat_cooldown"
    assert raised.value.provider == "claude"  # the earliest reset


def test_the_provider_ledger_feeds_seat_health_from_real_calls_only() -> None:
    ledger.record_failure("codex", ledger.MODALITY_BRAIN, "429 usage limit reached")
    assert sh.get_seat_health().verdict("codex", "") is not None
    # An explicit Test click and voice modalities are not seat evidence.
    ledger.record_failure("grok", ledger.MODALITY_TTS, "401 unauthorized")
    ledger.record_failure(
        "gemini", ledger.MODALITY_BRAIN, "401 unauthorized", source=ledger.SOURCE_TEST
    )
    assert sh.get_seat_health().verdict("grok", "") is None
    assert sh.get_seat_health().verdict("gemini", "") is None
    ledger.record_success("codex", ledger.MODALITY_BRAIN)
    assert sh.get_seat_health().verdict("codex", "") is None


def test_changing_a_key_forgets_the_seat_verdict() -> None:
    ledger.record_failure("openai", ledger.MODALITY_BRAIN, "401 invalid api key")
    assert sh.get_seat_health().verdict("openai", "") is not None
    ledger.forget_providers(["openai"])
    assert sh.get_seat_health().verdict("openai", "") is None
