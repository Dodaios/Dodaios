"""Configuration for speech turn detection and live subtitle display."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

SUBTITLE_LANGUAGE_CHOICES: tuple[str, ...] = ("same", "en", "de", "es", "pt", "fr", "zh")


class SpeechConfig(BaseModel):
    """Top-level [speech] config block.

    Speech settings that do not already have a dedicated top-level field on
    JarvisConfig (stt, tts and trigger stay at the root for backward
    compatibility).

    TOML path: [speech]
    Attribute path: JarvisConfig.speech
    """

    model_config = ConfigDict(extra="allow")

    # Voice-call silence window: how long a call waits in silence before
    # treating an utterance as finished. User-tunable "think buffer" (desktop
    # Settings → Voice slider).
    #
    # 0 = AUTOMATIC and the default: Jarvis sends NO turn-detection override,
    # so the realtime provider ends the turn on its own timing — the same
    # latency a caller gets straight from the vendor's API (maintainer,
    # 2026-08-23: "it should just be what the API does out of the box").
    #
    # Any other value (500–5000 ms) is an EXPLICIT patience override: a
    # realtime session forwards it as the provider's silence window plus the
    # "read a pause as a pause" sensitivity, for a user who would rather wait
    # than be cut off mid-sentence. Read once per call, so a Settings change
    # applies to the next call. extra="allow" keeps the self-mod pre-validate
    # path safe (AP-16).
    vad_silence_ms: int = Field(default=0, ge=0, le=5000)
    subtitle_language: str = "same"

    @field_validator("vad_silence_ms")
    @classmethod
    def _bound_silence_window(cls, value: int) -> int:
        """0 stays 0 (automatic); positive values clamp to 500-5000 ms."""
        if value <= 0:
            return 0
        return max(500, min(5000, int(value)))

    @field_validator("subtitle_language")
    @classmethod
    def _normalize_subtitle_language(cls, value: object) -> str:
        raw = str(value or "").strip().lower().replace("_", "-")
        if not raw or raw in ("same", "auto", "off", "none"):
            return "same"
        primary = raw.split("-", 1)[0]
        return primary if primary in SUBTITLE_LANGUAGE_CHOICES else "same"
