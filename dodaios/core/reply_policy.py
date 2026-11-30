"""The vocabulary of reply expectations between the lead and its teammates.

Shared by the brain's delegate tool, the plugin tools and the society runtime, so
it lives below all of them (:mod:`dodaios.society.communication` applies it).
"""

from __future__ import annotations

from typing import Any

REPLY_POLICIES = ("none", "on_error", "always")
REPLY_POLICY_SCHEMA: dict[str, Any] = {
    "type": "string",
    "enum": list(REPLY_POLICIES),
    "description": (
        "none: information or an explicitly silent task; on_error: only blockers "
        "reported; always: a question, requested result or decision."
    ),
}
