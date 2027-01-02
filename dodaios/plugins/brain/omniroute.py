"""OmniRoute — a local OpenAI-compatible model gateway.

Same wire shape as the LiteLLM proxy brain (``/v1/chat/completions``,
``/v1/models``), pointed at OmniRoute's default listen address. The host is
the user's gateway, not a vendor URL: an explicit
``[brain.providers.omniroute].base_url`` replaces the default, and the key
is the gateway's own (``omniroute_api_key`` / ``OMNIROUTE_API_KEY``).
"""

from __future__ import annotations

from .litellm import LiteLLMBrain

# OmniRoute's default listen address, in the OpenAI-client form (the SDK
# appends ``/chat/completions``).
BASE_URL = "http://localhost:20128/v1"


class OmniRouteBrain(LiteLLMBrain):
    """Stream text and tool calls through the user's OmniRoute gateway."""

    name: str = "omniroute"
    _LABEL: str = "OmniRoute"
    _DEFAULT_BASE_URL: str = BASE_URL
