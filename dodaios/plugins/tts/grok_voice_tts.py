"""One Grok Voice PCM request per utterance or read-aloud stretch."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx

from dodaios.core import config
from dodaios.core.protocols import AudioChunk
from dodaios.plugins.tts import _GROK_VOICES, _TTS_SECRET_CANDIDATES

_SAMPLE_RATE = 24_000


class GrokVoiceTTS:
    """Use the same credential slots and voices as the provider picker."""

    name = "grok-voice"
    supports_streaming = False
    last_voice: str | None = None

    def __init__(
        self, default_voice: str = "leo", language: str = "auto", speed: float = 1.0,
        api_key: str | None = None,
    ) -> None:
        # An injected key (the call's own, see ``build_realtime_surface_tts``) wins.
        self._api_key = api_key
        self._default_voice = default_voice
        self._language = language
        self._speed = min(1.5, max(0.7, speed))

    def list_voices(self, language: str | None = None) -> list[str]:
        return sorted(_GROK_VOICES)

    async def synthesize(
        self, text: str, voice: str | None = None, language_code: str | None = None,
    ) -> AsyncIterator[AudioChunk]:
        if not text.strip():
            return
        key = self._api_key or await asyncio.to_thread(
            config.get_secret_any, _TTS_SECRET_CANDIDATES[self.name]
        )
        if not key:
            raise RuntimeError("No API key for Grok Voice. Check the voice provider in Settings.")
        self.last_voice = voice if voice in _GROK_VOICES else self._default_voice
        language = (language_code or self._language).replace("_", "-").split("-")[0].lower()
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                "https://api.x.ai/v1/tts",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "text": text,
                    "voice_id": self.last_voice,
                    "language": language or "auto",
                    "speed": self._speed,
                    "output_format": {"codec": "pcm", "sample_rate": _SAMPLE_RATE},
                },
            )
            response.raise_for_status()
        mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        pcm = response.content
        if mime not in {"audio/pcm", "application/octet-stream"} or len(pcm) % 2 or not pcm:
            raise RuntimeError("Grok Voice returned invalid PCM audio.")
        yield AudioChunk(pcm=pcm, sample_rate=_SAMPLE_RATE, timestamp_ns=0, channels=1)
