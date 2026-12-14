"""Tests for the zero-LLM deterministic local clock & date fast-path."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dodaios.brain.manager import BrainManager
from dodaios.brain.manager_parts._turn_state import _TurnState
from dodaios.voice.local_clock import (
    answer_local_clock_query,
    classify_clock_query,
    format_local_clock_reply,
)

FIXED_NOW = datetime(2026, 12, 14, 14, 35, 0, tzinfo=UTC)  # Monday
FIXED_ONE_AM = datetime(2026, 6, 3, 1, 5, 0, tzinfo=UTC)  # Wednesday


@pytest.mark.parametrize(
    ("query", "expected_kind", "expected_locale"),
    [
        ("What time is it?", "time", "en"),
        ("Hey Jarvis, what's the time right now?", "time", "en"),
        ("What's today's date?", "date", "en"),
        ("current date and time", "datetime", "en"),
        ("Que horas são?", "time", "pt"),
        ("que horas sao agora", "time", "pt"),
        ("Que dia é hoje?", "date", "pt"),
        ("qual a data e hora?", "datetime", "pt"),
        ("Wie spät ist es?", "time", "de"),  # i18n-allow
        ("Welches Datum haben wir heute?", "date", "de"),  # i18n-allow
        ("aktuelles Datum und Uhrzeit", "datetime", "de"),  # i18n-allow
        ("¿Qué hora es?", "time", "es"),
        ("¿Qué día es hoy?", "date", "es"),
        ("fecha y hora actual", "datetime", "es"),
        ("现在几点了？", "time", "zh"),
        ("今天星期几？", "date", "zh"),
        ("当前日期和时间", "datetime", "zh"),
    ],
)
def test_classify_clock_query_multilingual(
    query: str, expected_kind: str, expected_locale: str
) -> None:
    assert classify_clock_query(query) == (expected_kind, expected_locale)


@pytest.mark.parametrize(
    "query",
    [
        "",
        "   ",
        "What time is it in Tokyo?",
        "Que horas são em Londres?",
        "Wie spät ist es in New York?",  # i18n-allow
        "¿Qué hora es en Madrid?",
        "东京现在几点？",
        "What time is my meeting today?",
        "Set an alarm for 7 am",
        "What day was July 4, 1776?",
        "What time is it and what's the weather?",
        "Tell me a story about time",
        "time",
        "date",
    ],
)
def test_non_local_or_compound_queries_return_none(query: str) -> None:
    assert classify_clock_query(query) is None
    assert answer_local_clock_query(query, now=FIXED_NOW) is None


def test_format_local_clock_reply_all_five_locales() -> None:
    assert format_local_clock_reply("time", language="en", now=FIXED_NOW) == "It's 14:35."
    assert (
        format_local_clock_reply("date", language="en", now=FIXED_NOW)
        == "Today is Monday, December 14, 2026."
    )

    assert format_local_clock_reply("time", language="pt-BR", now=FIXED_NOW) == "São 14:35."
    assert format_local_clock_reply("time", language="pt", now=FIXED_ONE_AM) == "É 01:05."
    assert (
        format_local_clock_reply("date", language="pt", now=FIXED_NOW)
        == "Hoje é segunda-feira, 14 de dezembro de 2026."
    )

    assert (
        format_local_clock_reply("time", language="de-DE", now=FIXED_NOW)
        == "Es ist 14:35 Uhr."  # i18n-allow
    )
    assert (
        format_local_clock_reply("date", language="de", now=FIXED_NOW)
        == "Heute ist Montag, der 14. Dezember 2026."  # i18n-allow
    )

    assert format_local_clock_reply("time", language="es-ES", now=FIXED_NOW) == "Son las 14:35."
    assert format_local_clock_reply("time", language="es", now=FIXED_ONE_AM) == "Es la 01:05."
    assert (
        format_local_clock_reply("date", language="es", now=FIXED_NOW)
        == "Hoy es lunes, 14 de diciembre de 2026."
    )
    assert (
        format_local_clock_reply("date", language="es", now=FIXED_ONE_AM)
        == "Hoy es miércoles, 3 de junio de 2026."
    )

    assert (
        format_local_clock_reply("time", language="zh-CN", now=FIXED_NOW)
        == "现在是14点35分。"
    )
    assert (
        format_local_clock_reply("date", language="zh", now=FIXED_NOW)
        == "今天是2026年12月14日，星期一。"
    )
    assert (
        format_local_clock_reply("datetime", language="zh", now=FIXED_NOW)
        == "今天是2026年12月14日，星期一。现在是14点35分。"
    )


def test_explicit_locale_overrides_detected_query_language() -> None:
    # User asks in English while reply locale is pinned to Portuguese.
    reply = answer_local_clock_query("What time is it?", language="pt-BR", now=FIXED_NOW)
    assert reply == "São 14:35."

    # Auto/None falls back to the query's own locale.
    assert (
        answer_local_clock_query("现在几点了？", language="auto", now=FIXED_NOW)
        == "现在是14点35分。"
    )


@pytest.mark.asyncio
async def test_brain_turn_fast_paths_answers_clock_query_without_llm() -> None:
    recorded: list[tuple[str, str]] = []
    brain = BrainManager.__new__(BrainManager)
    brain._reply_language = ""
    brain._skill_turn_match = None

    async def _no_screen(*_args: object, **_kwargs: object) -> object:
        return type("_NoScreen", (), {"ends_the_turn": False, "has_image": False})()

    async def _record(
        *, user_text: str, response_text: str, **_kwargs: object
    ) -> None:
        recorded.append((user_text, response_text))

    brain._resolve_screen_context_turn = _no_screen  # type: ignore[method-assign]
    brain._agentic_ide_owns_turn = lambda _text: False  # type: ignore[method-assign]
    brain._record_response_side_effects = _record  # type: ignore[method-assign]

    for prompt, expected_substring in (
        ("What time is it?", "It's "),
        ("Que horas são?", ":"),
        ("现在几点了？", "现在是"),
    ):
        state = _TurnState(
            user_text=prompt,
            use_history=False,
            trace_id=None,
            text_consumer=None,
            on_progress=None,
            source_layer="voice",
            conversation_id="voice",
            allow_voice_confirm=False,
            prefer_tool_model=False,
            emit_tool_ack=False,
            force_output_language=None,
            consume_pending_voice_attachments=False,
            language_text=prompt,
            turn_trace_id=__import__("uuid").uuid4(),
            routing_text=prompt,
        )
        reply = await brain._turn_fast_paths(state)
        assert reply is not None
        assert expected_substring in reply

    assert len(recorded) == 3
