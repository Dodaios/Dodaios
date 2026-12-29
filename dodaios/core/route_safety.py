"""Zero-dependency route danger classification and path normalization.

Extracted into ``dodaios.core`` (stdlib only) so ``dodaios.app_actions.catalog``
and ``dodaios.cli_ctl.safety`` share the exact same danger classification even
on base installations where optional CLI extras (such as ``typer``) are not
installed.
"""

from __future__ import annotations

import posixpath
import re
from typing import Final
from urllib.parse import unquote, urlsplit

#: Sent with every request the assistant makes for itself (``run-app-action``, a
#: registry command, its CLI tool). A route that asks whether the owner acts reads
#: it. It only ever takes a right away, so nobody gains by sending it; what
#: :data:`ASSISTANT_CLI_IN_BYPASS` says is believed (``control_auth.assistant_in_bypass``).
ASSISTANT_CALL_HEADER: Final[str] = "X-Dodaios-Assistant-Call"
#: Its value from the assistant's CLI. The in-app tools ask the person before they
#: call; the CLI sees only a path, so the app judges it (``control_auth``).
ASSISTANT_CLI: Final[str] = "cli"
#: The same from a line the person said yes to: that call is not asked about again, what it
#: starts is.
ASSISTANT_CLI_WITH_A_YES: Final[str] = "cli-allowed"
#: The same from a run in Bypass, where nothing asks. What is kept from the assistant and
#: what the person blocked stays refused after a yes and in Bypass.
ASSISTANT_CLI_IN_BYPASS: Final[str] = "cli-bypass"
#: Sent beside it when an event from outside or somebody else's words started the work.
WORK_FROM_OUTSIDE_HEADER: Final[str] = "X-Dodaios-Work-From-Outside"
#: The ``Via`` of the app's own proxy, through which coding threads reach its MCP server.
TURN_HOST_VIA: Final[str] = "1.1 dodaios-turn-host-mcp-proxy"

MUTATING_METHODS: Final[frozenset[str]] = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: Path substrings that mark a route as destructive/consequential regardless of
#: HTTP method. Kept explicit and shared across CLI and app-action surfaces.
DANGEROUS_MARKERS: Final[tuple[str, ...]] = (
    "/restart",
    "/outbound",
    "/dispatch",
    "/rerun",
    "/kill",
    "/cancel",
    "/config/set",
    "/secret",
    # DELETE by another name (``/api/skills/bulk-delete``).
    "/delete",
    "/bulk-delete",
    "/remove",
)


#: Security-critical path markers that curated commands may never downgrade.
NON_DOWNGRADABLE_MARKERS: Final[tuple[str, ...]] = (
    "/secret",
    "/config/set",
    "/kill",
)

_SLASHES: Final = re.compile(r"/{2,}")


def route_path(path: str) -> str:
    """The normalized path the server routes ``path`` to.

    Every check that compares a path reads it in this form: percent-encoding,
    dot segments, doubled slashes, query and fragment change the spelling, never
    the route that answers.
    """
    found = urlsplit(path).path if "://" in path else path.split("?", 1)[0].split("#", 1)[0]
    decoded = found
    for _ in range(3):
        next_decoded = unquote(decoded)
        if next_decoded == decoded:
            break
        decoded = next_decoded
    decoded = decoded.replace("\\", "/")
    normalized = posixpath.normpath("/" + decoded.lstrip("/"))
    plain = _SLASHES.sub("/", normalized)
    return plain.rstrip("/") or "/"


def has_dot_segment(path: str) -> bool:
    """Whether ``path`` would leave the route it was built for (``.`` or ``..``)."""
    plain = unquote(path.split("?", 1)[0].split("#", 1)[0]).replace("\\", "/")
    return any(segment in {".", ".."} for segment in plain.split("/"))


def is_mutating(method: str) -> bool:
    """Return True when ``method`` mutates server state."""
    return method.upper() in MUTATING_METHODS


def is_non_downgradable(path: str) -> bool:
    """Return True when ``path`` hits a hard security marker that cannot be downgraded."""
    low = route_path(path).lower()
    return any(marker in low for marker in NON_DOWNGRADABLE_MARKERS)


def is_dangerous(method: str, path: str) -> bool:
    """Return True when ``method`` + ``path`` represents a destructive action."""
    if method.upper() == "DELETE":
        return True
    low = route_path(path).lower()
    segments = tuple(segment for segment in low.split("/") if segment)
    legacy_contact_call = (
        len(segments) == 4
        and segments[:2] == ("api", "contacts")
        and segments[-1] == "call"
    )
    return any(marker in low for marker in DANGEROUS_MARKERS) or legacy_contact_call


__all__ = [
    "ASSISTANT_CALL_HEADER",
    "ASSISTANT_CLI",
    "ASSISTANT_CLI_IN_BYPASS",
    "ASSISTANT_CLI_WITH_A_YES",
    "DANGEROUS_MARKERS",
    "MUTATING_METHODS",
    "NON_DOWNGRADABLE_MARKERS",
    "TURN_HOST_VIA",
    "WORK_FROM_OUTSIDE_HEADER",
    "has_dot_segment",
    "is_dangerous",
    "is_mutating",
    "is_non_downgradable",
    "route_path",
]
