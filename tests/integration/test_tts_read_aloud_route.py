"""POST /api/tts/read-aloud: the read-aloud button under an agent's answer."""

from __future__ import annotations

import json
from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig
from dodaios.core.protocols import AudioChunk
from dodaios.ui.web.server import WebServer


@pytest.fixture
def server() -> Iterator[WebServer]:
    cfg = JarvisConfig()
    cfg.ui.dev_mode = True
    srv = WebServer(cfg, bus=EventBus())
    srv.app.state.config = cfg
    yield srv


class _FakeTTS:
    def __init__(self, captured: dict[str, object], *, fail: bool = False) -> None:
        self.captured = captured
        self.fail = fail

    async def synthesize(self, text, voice=None, language_code=None):
        self.captured["text"] = text
        self.captured["language_code"] = language_code
        if self.fail:
            raise RuntimeError("No API key found")
        yield AudioChunk(pcm=b"\x01\x02" * 240, sample_rate=24_000, timestamp_ns=0, channels=1)

    async def aclose(self) -> None:
        self.captured["closed"] = True


def _use(monkeypatch: pytest.MonkeyPatch, tts: _FakeTTS) -> None:
    monkeypatch.setattr("dodaios.plugins.tts.build_tts_from_config", lambda _cfg: tts)


def test_read_aloud_returns_wav_in_the_texts_language(
    server: WebServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}
    _use(monkeypatch, _FakeTTS(captured))
    # i18n-allow: German input under test
    german = "Ich habe die Datei geändert und die Tests sind jetzt grün."  # i18n-allow
    with TestClient(server.app) as client:
        resp = client.post("/api/tts/read-aloud", json={"text": german})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "audio/wav"
    assert resp.headers["x-read-language"] == "de"
    assert resp.content[:4] == b"RIFF"
    assert captured["language_code"] == "de-DE"
    assert captured.get("closed") is True


def test_read_aloud_keeps_the_language_it_is_given(
    server: WebServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}
    _use(monkeypatch, _FakeTTS(captured))
    with TestClient(server.app) as client:
        resp = client.post("/api/tts/read-aloud", json={"text": "OK.", "language": "en"})
    assert resp.status_code == 200
    assert resp.headers["x-read-language"] == "en"
    assert captured["language_code"] == "en-US"


def test_read_aloud_rejects_empty_text(server: WebServer) -> None:
    with TestClient(server.app) as client:
        assert client.post("/api/tts/read-aloud", json={"text": "  "}).status_code == 400


def test_read_aloud_maps_a_provider_error_to_502(
    server: WebServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use(monkeypatch, _FakeTTS({}, fail=True))
    with TestClient(server.app) as client:
        resp = client.post("/api/tts/read-aloud", json={"text": "Hello there, how are you?"})
    assert resp.status_code == 502
    assert "API key" in resp.json()["detail"]


def test_read_aloud_strips_inline_reasoning_before_language_detection_and_synthesis(
    server: WebServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}
    _use(monkeypatch, _FakeTTS(captured))
    # English reasoning precedes a German final answer: language detection must
    # follow the final answer, and no reasoning text may reach TTS.
    # i18n-allow: German final answer under test
    body = (
        "<think>Let me think in English about the architecture and check every detail."
        "</think>\n\n"
        "Die Tests sind jetzt grün und der Fix ist fertig."  # i18n-allow
    )
    with TestClient(server.app) as client:
        resp = client.post("/api/tts/read-aloud", json={"text": body})
    assert resp.status_code == 200
    assert resp.headers["x-read-language"] == "de"
    assert captured["language_code"] == "de-DE"
    assert captured["text"] == "Die Tests sind jetzt grün und der Fix ist fertig."  # i18n-allow


def test_read_aloud_strips_prompt_prefilled_reasoning_and_rejects_reasoning_only(
    server: WebServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}
    _use(monkeypatch, _FakeTTS(captured))
    with TestClient(server.app) as client:
        resp = client.post(
            "/api/tts/read-aloud",
            json={"text": "Hidden prefilled reasoning.\n</think>\n\nOnly the answer."},
        )
        only_thought = client.post(
            "/api/tts/read-aloud",
            json={"text": "<thinking>Internal scratchpad without answer</thinking>"},
        )
        unclosed = client.post(
            "/api/tts/read-aloud",
            json={"text": "<think>Cut off mid-thought"},
        )
    assert resp.status_code == 200
    assert captured["text"] == "Only the answer."
    assert only_thought.status_code == 400
    assert unclosed.status_code == 400


def test_read_aloud_preserves_literal_reasoning_tag_mentions_in_inline_code(
    server: WebServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}
    _use(monkeypatch, _FakeTTS(captured))
    with TestClient(server.app) as client:
        resp = client.post(
            "/api/tts/read-aloud",
            json={"text": "We now strip `<think>` and `</think>` tags cleanly."},
        )
    assert resp.status_code == 200
    assert captured["text"] == "We now strip `<think>` and `</think>` tags cleanly."


@pytest.mark.parametrize("provider", ["grok-voice", "xai-tts"])
def test_grok_read_aloud_uses_the_selected_voice_family(
    server: WebServer, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    """A stale Google switch and foreign voice must not send this answer to Google."""
    tts = server.app.state.config.tts
    tts.provider = provider
    tts.fallback = "grok-voice"
    tts.use_vertex = True
    tts.model = "sonic-2"
    tts.voice_de = "Charon"
    monkeypatch.setattr("dodaios.core.config.get_secret_any", lambda slots: "test")
    pcm = b"\x01\x10" * 240
    replies = iter([(429, b"private"), (200, bytes(480)), (200, pcm), (200, pcm)])
    voices = []

    async def send(_client, request, **kwargs):
        assert str(request.url) == "https://api.x.ai/v1/tts"
        assert request.headers["authorization"] == "Bearer test"
        body = json.loads(request.content)
        assert body["text"] == "Test."
        assert body["language"] == "de"
        assert body["output_format"] == {"codec": "pcm", "sample_rate": 24000}
        voices.append(body["voice_id"])
        status, content = next(replies)
        return httpx.Response(
            status, request=request, headers={"content-type": "audio/pcm"}, content=content
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with TestClient(server.app) as client:
        url = "/api/tts/read-aloud"
        body = {"text": "Test.", "language": "de"}
        rate = client.post(url, json=body)
        assert rate.status_code == 502
        assert rate.headers["X-Voice-Status"] == "429"
        assert "private" not in rate.text
        assert client.post(url, json=body).status_code == 502
        response = client.post(url, json=body)
        assert response.status_code == 200
        assert response.headers["content-type"] == "audio/wav"
        assert response.content.startswith(b"RIFF")
        assert response.content.endswith(pcm)
        tts.voice_de = "ara"
        assert client.post(url, json=body).status_code == 200
    assert voices == ["leo", "leo", "leo", "ara"]
