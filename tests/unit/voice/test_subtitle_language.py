"""Tests for separate subtitle language settings, REST route, and display translation."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.core import config as cfg_mod
from dodaios.core import config_writer
from dodaios.core.config import SUBTITLE_LANGUAGE_CHOICES, SpeechConfig
from dodaios.live.transcript import LiveTranscript
from dodaios.ui.web.settings_routes import router as settings_router
from dodaios.voice.display_translation import (
    SUBTITLE_SAME,
    SubtitleTranslator,
    build_translation_prompt,
    needs_subtitle_translation,
    normalize_subtitle_language,
)
from dodaios.voice.subtitle_bridge import LiveSubtitleTranslationBridge


def test_speech_config_normalizes_subtitle_language() -> None:
    assert SpeechConfig().subtitle_language == "same"
    assert SpeechConfig(subtitle_language="pt-BR").subtitle_language == "pt"
    assert SpeechConfig(subtitle_language="ZH").subtitle_language == "zh"
    assert SpeechConfig(subtitle_language="unknown-xx").subtitle_language == "same"
    assert normalize_subtitle_language("auto") == SUBTITLE_SAME


def test_config_writer_persists_subtitle_language(tmp_path: Path) -> None:
    cfg_file = tmp_path / "jarvis.toml"
    cfg_file.write_text("[speech]\nvad_silence_ms = 0\n", encoding="utf-8")

    config_writer.set_subtitle_language("pt", path=cfg_file)
    loaded = cfg_mod.load_config(cfg_file)
    assert loaded.speech.subtitle_language == "pt"


def test_bootstrap_carries_subtitle_language_and_cache_tracks_live_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_file = tmp_path / "jarvis.toml"
    cfg_file.write_text("[speech]\nsubtitle_language = \"pt\"\n", encoding="utf-8")
    monkeypatch.setattr(cfg_mod, "resolve_config_path", lambda: cfg_file)

    from dodaios.ui.web.server_parts.rest_routes import (
        _bootstrap_static_sections,
        _config_dump_cached,
    )

    cfg = cfg_mod.JarvisConfig()
    sections = _bootstrap_static_sections(cfg)
    assert sections["subtitle_language"] == {
        "language": "pt",
        "options": list(SUBTITLE_LANGUAGE_CHOICES),
    }

    first_dump = _config_dump_cached(cfg)
    assert first_dump["speech"]["subtitle_language"] == "same"
    cfg.speech.subtitle_language = "pt"
    second_dump = _config_dump_cached(cfg)
    assert second_dump["speech"]["subtitle_language"] == "pt"


def test_subtitle_language_rest_routes_get_put_and_validate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_file = tmp_path / "jarvis.toml"
    cfg_file.write_text("[speech]\n", encoding="utf-8")
    monkeypatch.setattr(cfg_mod, "resolve_config_path", lambda: cfg_file)

    app = FastAPI()
    app.state.config = cfg_mod.JarvisConfig()
    app.include_router(settings_router)
    client = TestClient(app)

    res = client.get("/api/settings/subtitle-language")
    assert res.status_code == 200
    assert res.json() == {
        "language": "same",
        "options": list(SUBTITLE_LANGUAGE_CHOICES),
    }

    put_res = client.put(
        "/api/settings/subtitle-language", json={"language": "pt", "persist": True}
    )
    assert put_res.status_code == 200
    assert put_res.json() == {
        "ok": True,
        "language": "pt",
        "persisted": True,
        "applied_live": True,
    }
    assert app.state.config.speech.subtitle_language == "pt"
    assert cfg_mod.load_config(cfg_file).speech.subtitle_language == "pt"

    bad = client.put("/api/settings/subtitle-language", json={"language": "klingon"})
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_subtitle_translator_skips_same_language_caches_and_fails_open() -> None:
    assert needs_subtitle_translation("Hello", "same") is False
    assert needs_subtitle_translation("Hello", "en", source_language="en-US") is False
    assert needs_subtitle_translation("Hello", "pt", source_language="en") is True
    assert "Portuguese" in build_translation_prompt("Hello", "pt", source_language="en")

    calls = 0

    async def fake_translate(text: str, target: str, _source: str | None) -> str:
        nonlocal calls
        calls += 1
        return f"[{target}] {text}"

    tr = SubtitleTranslator(fake_translate, max_cache=2)
    assert await tr.translate("Hello", target_language="same") is None
    assert calls == 0

    first = await tr.translate("Hello", target_language="pt", source_language="en")
    second = await tr.translate("Hello", target_language="pt", source_language="en")
    assert first == "[pt] Hello"
    assert second == "[pt] Hello"
    assert calls == 1  # cached

    # Timeout fails open to None instead of raising.
    async def slow(_text: str, _target: str, _source: str | None) -> str:
        await asyncio.sleep(0.2)
        return "too late"

    slow_tr = SubtitleTranslator(slow, timeout_s=0.05)
    assert await slow_tr.translate("Hello", target_language="de") is None

    # Exception fails open to None.
    async def broken(_text: str, _target: str, _source: str | None) -> str:
        raise RuntimeError("boom")

    broken_tr = SubtitleTranslator(broken)
    assert await broken_tr.translate("Hello", target_language="es") is None


def test_live_transcript_attaches_display_translation_preserving_spoken_text() -> None:
    from uuid import uuid4

    transcript = LiveTranscript()
    first = transcript.feed(
        session_id="call-1",
        trace_id=uuid4(),
        event_id="seg-1",
        role="assistant",
        text="Good morning!",
        start_ms=10,
        end_ms=200,
    )
    assert first.display_text is None
    assert first.revision == 1

    updated = transcript.attach_display_translation(
        role="assistant",
        segment_id="seg-1",
        display_text="Bom dia!",
        display_language="pt",
    )
    assert updated is not None
    assert updated.text == "Good morning!"
    assert updated.display_text == "Bom dia!"
    assert updated.display_language == "pt"
    assert updated.revision == 2
    assert SimpleNamespace(text=updated.text).text == "Good morning!"


def test_live_transcript_revision_invalidates_stale_display_translation() -> None:
    from uuid import uuid4

    transcript = LiveTranscript()
    transcript.feed(
        session_id="call-1",
        trace_id=uuid4(),
        event_id="seg-1",
        role="assistant",
        text="Good morning!",
        start_ms=10,
        end_ms=200,
    )
    translated = transcript.attach_display_translation(
        role="assistant",
        segment_id="seg-1",
        display_text="Bom dia!",
        display_language="pt",
    )
    assert translated is not None

    unchanged = transcript.feed(
        session_id="call-1",
        trace_id=uuid4(),
        event_id="seg-1",
        role="assistant",
        text="Good morning!",
        start_ms=10,
        end_ms=260,
        snapshot=True,
    )
    assert unchanged.display_text == "Bom dia!"

    revised = transcript.feed(
        session_id="call-1",
        trace_id=uuid4(),
        event_id="seg-1",
        role="assistant",
        text="Good morning! How are you?",
        start_ms=10,
        end_ms=300,
        snapshot=True,
    )
    assert revised.text == "Good morning! How are you?"
    assert revised.display_text is None
    assert revised.display_language is None


@pytest.mark.asyncio
async def test_live_session_publishes_display_translation_without_changing_spoken_text() -> None:
    from uuid import uuid4

    from dodaios.live.session import LiveVoiceSession

    published = []
    received = asyncio.Event()

    class Bus:
        async def publish(self, event) -> None:
            published.append(event)
            received.set()

    async def translate(_text: str, _target: str, _source: str | None) -> str:
        return "Bom dia"

    session = object.__new__(LiveVoiceSession)
    session._bus = Bus()
    session._transcript = LiveTranscript()
    session._init_subtitle_bridge(SimpleNamespace(speech=SimpleNamespace(subtitle_language="pt")))
    session._subtitle_translations._translator = SubtitleTranslator(translate)
    session._subtitle_translations._settle_delay_s = 0.01
    spoken = session._transcript.feed(
        session_id="call-1", trace_id=uuid4(), event_id="seg-1", role="assistant",
        text="Good morning", start_ms=0, end_ms=100,
    )
    session._observe_subtitle_caption(spoken)
    await asyncio.wait_for(received.wait(), timeout=0.5)
    assert len(published) == 1
    assert published[0].text == "Good morning"
    assert published[0].display_text == "Bom dia"
    await session._close_subtitle_bridge()


@pytest.mark.asyncio
async def test_live_subtitle_bridge_debounces_revisions_and_preserves_spoken_text() -> None:
    from uuid import uuid4

    cfg = SimpleNamespace(
        speech=SimpleNamespace(subtitle_language="pt"),
        dictation=SimpleNamespace(),
    )
    transcript = LiveTranscript()
    published = []
    calls = []

    async def publish(event) -> None:
        published.append(event)

    async def fake_translate(text: str, target: str, source: str | None) -> str:
        calls.append((text, target, source))
        return "Como está o tempo hoje?"

    bridge = LiveSubtitleTranslationBridge(
        cfg,
        attach=lambda role, segment, text, language: transcript.attach_display_translation(
            role=role, segment_id=segment, display_text=text, display_language=language,
        ),
        publish=publish,
        translator=SubtitleTranslator(fake_translate),
        settle_delay_s=0.03,
    )
    first = transcript.feed(
        session_id="call-1", trace_id=uuid4(), event_id="a1", role="assistant",
        text="Good", start_ms=1, end_ms=10,
    )
    bridge.observe(first)
    await asyncio.sleep(0.01)
    settled = transcript.feed(
        session_id="call-1", trace_id=uuid4(), event_id="a1", role="assistant",
        text="What is the weather today?", start_ms=1, end_ms=30, snapshot=True,
    )
    bridge.observe(settled)
    await asyncio.sleep(0.09)

    assert calls == [("What is the weather today?", "pt", "en")]
    assert len(published) == 1
    assert published[0].text == "What is the weather today?"
    assert published[0].display_text == "Como está o tempo hoje?"
    assert published[0].display_language == "pt"
    assert published[0].revision == settled.revision + 1
    await bridge.aclose()


@pytest.mark.asyncio
async def test_live_subtitle_bridge_skips_same_language_and_fails_open() -> None:
    from uuid import uuid4

    from dodaios.core.events import VoiceTranscriptUpdated

    published = []

    async def publish(event) -> None:
        published.append(event)

    cfg = SimpleNamespace(
        speech=SimpleNamespace(subtitle_language="pt"),
        dictation=SimpleNamespace(),
    )
    bridge = LiveSubtitleTranslationBridge(
        cfg,
        attach=lambda *_args: None,
        publish=publish,
        translator=SubtitleTranslator(None),
        settle_delay_s=0.01,
    )
    same_language = VoiceTranscriptUpdated(
        session_id="call", segment_id="u1", role="user", text="Olá, tudo bem?",
        start_ms=0, end_ms=10, revision=1, trace_id=uuid4(),
    )
    bridge.observe(same_language)
    await asyncio.sleep(0.04)
    assert published == []

    english = VoiceTranscriptUpdated(
        session_id="call", segment_id="a1", role="assistant", text="Hello there.",
        start_ms=0, end_ms=10, revision=1, trace_id=uuid4(),
    )
    bridge.observe(english)
    await asyncio.sleep(0.04)
    assert published == []
    await bridge.aclose()


@pytest.mark.asyncio
async def test_google_captions_translation_joins_the_producers_revision_sequence() -> None:
    from dodaios.speech.google_call_captions import CallCaptions

    shown = []

    async def publish(event) -> None:
        shown.append(event)

    captions = CallCaptions(publish, "call-1")
    await captions.show("", "Hello.", "Good morning!")
    original = shown[-1]
    updated = captions.attach_display_translation(
        original.role, original.segment_id, "Bom dia!", "pt",
    )

    assert updated is not None
    assert updated.text == "Good morning!"
    assert updated.revision == original.revision + 1
    assert updated.display_text == "Bom dia!"

    await captions.show("", "Hello.", "Good morning! How can I help?")
    assert shown[-1].revision == updated.revision + 1
    assert shown[-1].text == "Good morning! How can I help?"
