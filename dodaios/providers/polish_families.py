"""The dictation polish families: ids, labels, wire formats, credential slots, models.

The rows live below the UI layer because the provider catalogue derives the dictation
cards from them (``dodaios.providers.catalog``) and code that reads the catalogue must
not have to import ``dodaios.dictation`` for it. ``dodaios.dictation.polish_client``
imports them from here and re-exports the same objects.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Final, Literal
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

#: Hostnames that mean "this machine": the words never cross a network.
_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset(
    {"localhost", "127.0.0.1", "::1"}
)

@dataclass(frozen=True, slots=True)
class PolishFamily:
    """One credential family; empty ``secret_candidates`` marks a keyless local one."""

    id: str
    label: str
    transport: Literal["openai_chat", "gemini"]
    base_url: str
    secret_candidates: tuple[str, ...]
    default_model: str
    default_timeout_ms: int
    #: Model for the translating pass, or ``""`` for ``default_model``. A user
    #: ``polish_model`` pin still wins (see :func:`resolve_model`).
    translate_model: str = ""
    #: Provider card this family inherits its address from, or None.
    endpoint_provider: str | None = None

    @property
    def needs_key(self) -> bool:
        """Whether this family is reachable only with a credential."""
        return bool(self.secret_candidates)

    @property
    def effective_base_url(self) -> str:
        """The address this family is reached at now (follows its provider card)."""
        if not self.endpoint_provider:
            return self.base_url
        try:
            from dodaios.core import config as cfg  # noqa: PLC0415 — lazy (AP-26)
            from dodaios.core.ollama_endpoint import default_server_root, normalize_server_root

            endpoint = cfg.resolve_provider_endpoint(
                self.endpoint_provider, vendor_default_base_url=default_server_root()
            )
            root = normalize_server_root(endpoint.base_url or default_server_root())
            return f"{root}/v1"
        except Exception:  # noqa: BLE001 — an unreadable config keeps the default
            log.debug(
                "polish: could not resolve the %s endpoint; using %s",
                self.endpoint_provider,
                self.base_url,
            )
            return self.base_url

    @property
    def runs_on_device(self) -> bool:
        """Whether this family's endpoint is on THIS machine (the EFFECTIVE address)."""
        host = (urlsplit(self.effective_base_url).hostname or "").strip().lower()
        return host in _LOOPBACK_HOSTS


#: Auto-selection order: time-to-first-token, cost, then likelihood the key is
#: already present. Ollama is keyless and never in the auto cloud order; it is
#: used when pinned or when the recognizer is on-device.
POLISH_FAMILIES: Final[tuple[PolishFamily, ...]] = (
    PolishFamily(
        id="groq",
        label="Groq",
        transport="openai_chat",
        base_url="https://api.groq.com/openai/v1",
        secret_candidates=("groq_api_key",),
        default_model="openai/gpt-oss-20b",
        # 120b keeps clauses that 20b drops in translation.
        translate_model="openai/gpt-oss-120b",
        default_timeout_ms=1200,
    ),
    PolishFamily(
        id="cerebras",
        label="Cerebras",
        transport="openai_chat",
        base_url="https://api.cerebras.ai/v1",
        secret_candidates=("cerebras_api_key",),
        # The only production model Cerebras lists.
        default_model="gpt-oss-120b",
        default_timeout_ms=1200,
    ),
    PolishFamily(
        id="gemini",
        label="Google Gemini",
        transport="gemini",
        base_url="https://generativelanguage.googleapis.com",
        secret_candidates=(
            "gemini_api_key",
            "google_aistudio_api_key",
            "google_api_key",
        ),
        default_model="gemini-3.5-flash-lite",
        translate_model="gemini-3.7-flash",
        default_timeout_ms=1500,
    ),
    PolishFamily(
        id="openai",
        label="OpenAI",
        transport="openai_chat",
        base_url="https://api.openai.com/v1",
        secret_candidates=("openai_api_key",),
        # Ids match ``dodaios.brain.model_catalog``.
        default_model="gpt-5.4-nano",
        translate_model="gpt-5.4-mini",
        default_timeout_ms=1500,
    ),
    PolishFamily(
        id="openrouter",
        label="OpenRouter",
        transport="openai_chat",
        base_url="https://openrouter.ai/api/v1",
        secret_candidates=("openrouter_api_key",),
        default_model="qwen/qwen3.7-flash",
        # One key reaches every family, so the tier is not vendor-bound.
        translate_model="google/gemini-3.7-flash",
        default_timeout_ms=1500,
    ),
    PolishFamily(
        id="ollama",
        label="Ollama (local)",
        transport="openai_chat",
        base_url="http://localhost:11434/v1",
        secret_candidates=(),
        default_model="qwen3.5:4b",
        default_timeout_ms=3000,
        endpoint_provider="ollama",
    ),
)
