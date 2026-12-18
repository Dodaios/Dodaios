"""Zero-dependency route danger classification and internal-dispatch markers.

Extracted into ``dodaios.core`` (stdlib only) so ``dodaios.app_actions.catalog``
and ``dodaios.cli_ctl.safety`` share the exact same danger classification even
on base installations where optional CLI extras (such as ``typer``) are not
installed.
"""

from __future__ import annotations

from typing import Final

#: ASGI scope flag stamped on synthetic in-process requests so auth helpers can
#: distinguish internal dispatches from direct interactive browser sessions.
INTERNAL_DISPATCH_SCOPE_KEY: Final[str] = "dodaios.internal_dispatch"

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
)


#: Security-critical path markers that curated commands may never downgrade.
NON_DOWNGRADABLE_MARKERS: Final[tuple[str, ...]] = (
    "/secret",
    "/config/set",
    "/kill",
)


def is_mutating(method: str) -> bool:
    """Return True when ``method`` mutates server state."""
    return method.upper() in MUTATING_METHODS


def is_non_downgradable(path: str) -> bool:
    """Return True when ``path`` hits a hard security marker that cannot be downgraded."""
    low = path.lower()
    return any(marker in low for marker in NON_DOWNGRADABLE_MARKERS)


def is_dangerous(method: str, path: str) -> bool:
    """Return True when ``method`` + ``path`` represents a destructive action."""
    if method.upper() == "DELETE":
        return True
    low = path.lower()
    route = low.split("?", 1)[0]
    segments = tuple(segment for segment in route.split("/") if segment)
    legacy_contact_call = (
        len(segments) == 4
        and segments[:2] == ("api", "contacts")
        and segments[-1] == "call"
    )
    return any(marker in low for marker in DANGEROUS_MARKERS) or legacy_contact_call


__all__ = [
    "DANGEROUS_MARKERS",
    "INTERNAL_DISPATCH_SCOPE_KEY",
    "MUTATING_METHODS",
    "NON_DOWNGRADABLE_MARKERS",
    "is_dangerous",
    "is_mutating",
    "is_non_downgradable",
]
