"""Resolve the assistant's own name (how it refers to itself).

The assistant is always named ``Dodaios``. Custom assistant naming and
wake-word name derivation have been retired to keep identity consistent across
prompts, logs, voice, and UI surfaces.

All public functions keep their historical signatures for backward
compatibility with existing callers.
"""
from __future__ import annotations

from typing import Any

from dodaios.core.branding import PRODUCT_NAME

#: The single, fixed assistant display name.
FIXED_ASSISTANT_NAME: str = PRODUCT_NAME
#: Backward-compatibility alias for callers importing the legacy default name.
DEFAULT_ASSISTANT_NAME: str = FIXED_ASSISTANT_NAME


def agent_brand_from_name(assistant_name: str = "") -> str:
    """Return the public agent-system display brand.

    Always returns ``"Dodaios-Agent"``; the ``assistant_name`` parameter is
    retained for backward compatibility.
    """
    _ = assistant_name
    return f"{FIXED_ASSISTANT_NAME}-Agent"


def agent_brand(config: Any = None) -> str:
    """Return the agent-system display brand (always ``"Dodaios-Agent"``)."""
    return agent_brand_from_name(resolve_assistant_name(config))


def resolve_assistant_name(config: Any = None) -> str:
    """Return the assistant's display name (always ``"Dodaios"``)."""
    _ = config
    return FIXED_ASSISTANT_NAME
