"""Non-interactive safety gate for mutating CLI commands.

The Jarvis CLI is a thin client over the REST API and therefore inherits every
server-side guardrail (risk tiers, the atomic config-write pipeline, audit). But
an external coding agent issuing mutations non-interactively is a new risk
surface, so the CLI adds defense in depth on the client side:

* **read** (``GET``): never gated.
* **mutating** (``POST`` / ``PUT`` / ``PATCH`` / ``DELETE``): require confirmation.
  In an interactive TTY the user is prompted; when piped/non-interactive the
  command **fails closed** unless ``--yes`` / ``-y`` (or ``JARVIS_CLI_ASSUME_YES``)
  is set.
* **dangerous** (every ``DELETE`` plus an explicit path denylist — restart,
  place an outbound call, dispatch a mission, …): always require an explicit ``--yes``; an
  interactive ``[y/N]`` prompt alone does not authorize them. A curated command
  may state ``dangerous=False`` for one reversible request of its own (clearing
  a local model's option profile is a ``DELETE``).

``--dry-run`` short-circuits any command: it prints the exact request that would
be sent (method, path, body, whether auth is attached) and sends nothing. This is
the safe introspection path for an agent.

Three signals mark a request destructive, strictest wins: every ``DELETE``
(method alone), the small path denylist below (legacy floor), and the
server-declared ``x-jarvis-dangerous`` OpenAPI flag that the dynamic layer
reads per operation and passes in as ``dangerous=True`` (authoritative for
new routes; enforced repo-wide by ``scripts/ci/check_danger_metadata.py``).
The server's flag can only ADD strictness. Nothing clears ``/secret``,
``/config/set`` and ``/kill`` (``route_safety.NON_DOWNGRADABLE_MARKERS``), in
whatever spelling the path has.
"""
from __future__ import annotations

import os

import typer

from dodaios.cli_ctl import render
from dodaios.core.route_safety import (
    DANGEROUS_MARKERS,
    MUTATING_METHODS,
    is_dangerous,
    is_mutating,
    is_non_downgradable,
)

# Back-compat aliases checked by CI parity tests.
_DANGEROUS_MARKERS = DANGEROUS_MARKERS
_MUTATING_METHODS = MUTATING_METHODS

_TRUE = {"1", "true", "yes", "on"}


def _assume_yes_env() -> bool:
    return os.environ.get("JARVIS_CLI_ASSUME_YES", "").strip().lower() in _TRUE


def require_yes_for_local_action(description: str, *, assume_yes: bool) -> None:
    """Fail closed unless ``--yes`` (or ``JARVIS_CLI_ASSUME_YES``) authorizes a local action.

    For a curated command that changes this machine directly instead of sending a
    request (``permissions reset`` runs ``tccutil``): the same rule as a
    destructive request, so an agent that follows ``--help`` meets the same gate.
    """
    if assume_yes or _assume_yes_env():
        return
    render.error(
        f"{description} changes this machine directly; re-run with --yes "
        "(or set JARVIS_CLI_ASSUME_YES=1) to authorize it, or --dry-run to "
        "preview exactly what would run."
    )
    raise typer.Exit(code=1)


def _masked(value: object) -> object:
    """``value`` with every credential field hidden: a preview is read, logged and pasted."""
    from dodaios.app_actions.catalog import is_secret_field

    if isinstance(value, dict):
        return {k: "***" if v and is_secret_field(str(k)) else _masked(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_masked(item) for item in value]
    return value


def _print_preview(
    method: str, path: str, body: object, auth_attached: bool, *, as_json: bool
) -> None:
    preview = {
        "dry_run": True,
        "method": method,
        "path": path,
        "auth": "bearer" if auth_attached else None,
        "body": _masked(body),
    }
    render.emit(preview, as_json=as_json)


def gate_request(
    method: str,
    path: str,
    *,
    body: object = None,
    assume_yes: bool = False,
    dry_run: bool = False,
    dangerous: bool | None = None,
    auth_attached: bool = True,
    as_json: bool = False,
) -> bool:
    """Decide whether a request may proceed.

    Returns True when the caller should send the request, False when it was a
    dry run (already printed — caller must NOT send). Raises ``typer.Exit`` when
    a destructive request is attempted without ``--yes``.

    Reads (GET) and reversible, server-audited mutations proceed without
    friction — the CLI is agent-first. Only *destructive* requests are gated:
    every ``DELETE`` plus the path denylist (or an explicit ``dangerous=True``
    from a curated command) requires ``--yes`` / ``JARVIS_CLI_ASSUME_YES``; a
    prompt is intentionally not an accepted substitute. Hard security paths
    (``/secret``, ``/config/set``, ``/kill``) can never be downgraded by
    ``dangerous=False``.
    """
    method_u = method.upper()
    if dry_run:
        _print_preview(method_u, path, body, auth_attached, as_json=as_json)
        return False
    if not is_mutating(method_u):
        return True

    effective_dangerous = is_non_downgradable(path) or (
        is_dangerous(method_u, path) if dangerous is None else bool(dangerous)
    )
    if not effective_dangerous:
        return True  # reversible mutation: proceed (audited server-side)

    if assume_yes or _assume_yes_env():
        return True

    render.error(
        f"{method_u} {path} is a destructive operation; re-run with --yes "
        "(or set JARVIS_CLI_ASSUME_YES=1) to authorize it, or --dry-run to "
        "preview the exact request without sending it."
    )
    raise typer.Exit(code=1)
