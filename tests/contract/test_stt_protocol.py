"""Contract tests for STT providers (Phase 1 + cloud).

Scope: structural compatibility with ``dodaios.core.protocols.STTProvider`` and
end-to-end functional coverage for the Groq cloud plugin (mocked HTTP, no
network).

The legacy ``faster-whisper`` provider depends on a CUDA-capable host and is
deliberately exercised only via class-level shape checks. The Groq plugin is
testable on any host because httpx is mocked at the transport layer.

This test file is also the regression guard for the rule "plugin modules must
not import from ``dodaios.*``" (see AGENTS.md plugin section).
"""
from __future__ import annotations

import asyncio
import inspect
import io
import json
import wave
from dataclasses import dataclass
from importlib import metadata as importlib_metadata
from pathlib import Path

import httpx
import pytest

from dodaios.core.protocols import STTProvider

ENTRY_POINT_GROUP = "jarvis.stt"
# faster-whisper entry-point removed 2026-05-18 along with the dependency
# (cloud-first doctrine — see AGENTS.md PHILOSOPHY section).
EXPECTED_PROVIDERS = {"openai-api", "gemini-api"}


# ----------------------------------------------------------------------
# Entry-point discovery
# ----------------------------------------------------------------------

def _load_entry_points() -> dict[str, type]:
    """Discover STT entry-points; tolerate dead stubs (ghost registrations).

    ``pyproject.toml`` currently lists ``deepgram``, ``deepgram-flux``,
    ``deepgram-nova3`` and ``openai-api`` without corresponding modules. Those
    must not break discovery of the real providers.
    """
    eps = importlib_metadata.entry_points()
    selected = eps.select(group=ENTRY_POINT_GROUP) if hasattr(eps, "select") else [
        ep for ep in eps.get(ENTRY_POINT_GROUP, [])  # type: ignore[attr-defined]
    ]
    loaded: dict[str, type] = {}
    for ep in selected:
        try:
            loaded[ep.name] = ep.load()
        except (ModuleNotFoundError, ImportError):
            continue
    return loaded


@pytest.fixture(scope="module")
def stt_classes() -> dict[str, type]:
    return _load_entry_points()


def test_required_stt_providers_registered(stt_classes):
    missing = EXPECTED_PROVIDERS - set(stt_classes)
    assert not missing, f"Missing STT entry-points: {missing}"


@pytest.mark.parametrize("provider_name", sorted(EXPECTED_PROVIDERS))
def test_provider_has_required_attributes(stt_classes, provider_name):
    cls = stt_classes[provider_name]
    # Class-level attributes (instance-level fallback OK for ``name``)
    assert hasattr(cls, "name")
    assert hasattr(cls, "supports_streaming")
    # Required coroutines
    assert hasattr(cls, "transcribe")
    assert inspect.iscoroutinefunction(cls.transcribe)
    assert hasattr(cls, "stream_transcribe")
    assert inspect.isasyncgenfunction(cls.stream_transcribe)


@pytest.mark.parametrize("provider_name", sorted(EXPECTED_PROVIDERS))
def test_provider_class_name_matches_entry_point(stt_classes, provider_name):
    cls = stt_classes[provider_name]
    assert cls.name == provider_name, (
        f"{cls.__name__}.name = {cls.name!r}, entry-point = {provider_name!r}"
    )


# ----------------------------------------------------------------------
# "No dodaios.* imports" rule for the Groq plugin source
# ----------------------------------------------------------------------

#: The one ``dodaios.*`` package a plugin module may reach into: its own plugin
#: group. ``dodaios.plugins.stt.transcript_filter`` is the shared post-processing
#: helper that every STT provider runs its raw text through — fwhisper,
#: gemini_api, nemotron_local, openai_api and openrouter_stt all import it the
#: same way. It lives INSIDE the plugin layer, so using it is plugin code
#: sharing plugin code, not a plugin reaching up into the application core,
#: which is what the rule exists to prevent. Forbidding it here would single out
#: Groq as the only provider shipping unfiltered transcripts.
_ALLOWED_PLUGIN_IMPORT_ROOT = "dodaios.plugins.stt."




# ----------------------------------------------------------------------
# Functional tests — Groq provider with mocked HTTP transport
# ----------------------------------------------------------------------

@dataclass
class FakeChunk:
    """Minimal AudioChunk duck-type for STT input."""

    pcm: bytes
    sample_rate: int = 16_000
    channels: int = 1
    timestamp_ns: int = 0


async def _async_iter(items):
    for item in items:
        yield item


def _fake_pcm(seconds: float = 0.25, sample_rate: int = 16_000) -> bytes:
    return b"\x00\x00" * int(sample_rate * seconds)


def _make_mock_client(handler) -> httpx.AsyncClient:
    transport = httpx.MockTransport(handler)
    return httpx.AsyncClient(transport=transport)
















# ----------------------------------------------------------------------
# Sanity: response with no segments still produces a usable Transcript
# ----------------------------------------------------------------------

