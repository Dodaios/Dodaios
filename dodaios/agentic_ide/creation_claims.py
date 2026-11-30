"""Tell the creations of one user request apart, and recognise their retries.

The host's dispatch scope names the user's request, not one creation in it. It
used to be the whole identity, so "start an agent for each of these issues"
opened the first agent and refused every other one as "Call ID reused with
different arguments." (live 2026-11-30: in parallel, one after another, and
again in the next turn). A request now holds any number of creations:

* the same arguments again are a retry and read the receipt;
* a ``request_id`` of the caller's own names one creation, so other arguments
  under it are refused;
* the same brief or the same agent name with other details is a changed retry,
  not a second task. It is refused unless it has its own new ``request_id`` and
  the outcome of the earlier creation is known;
* ``open_workspace`` stays alone in its request, as before.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Container
from typing import Any, NamedTuple
from uuid import uuid4

from dodaios.core.workspace_view import VIEW_CHAT
from dodaios.live.state import LiveLedger

from .chat_threads import spawn_mode

_UNCONFIRMED = {
    "status": "uncertain",
    "success": False,
    "reason": "Creation or delivery is still unconfirmed. Do not recreate or reassign.",
}


class Claim(NamedTuple):
    """Where one creation keeps its receipt: the ledger's session and call ID."""

    session: str
    call_id: str


#: A creation outside any request: it keeps no receipt.
UNCLAIMED = Claim("", "")


def _session(scope: str) -> str:
    return f"workspace-create:{scope}"


def _arguments(args: dict[str, Any]) -> dict[str, Any]:
    """What the call asks for; spelling out a default does not change it."""
    wanted = {
        key: value.strip() if isinstance(value, str) else value
        for key, value in args.items()
        if not key.startswith("_") and key not in {"action", "request_id"}
    }
    if spawn_mode(wanted.get("mode")) == VIEW_CHAT:
        wanted.pop("mode", None)
    if wanted.get("count") == 1:
        wanted.pop("count")
    wanted = {key: value for key, value in wanted.items() if value not in (None, "", [], {})}
    # Scope is part of image authorization, even though it is host-owned.
    if wanted.get("image_refs"):
        wanted["image_scope"] = args.get("_image_scope", "")
    return wanted


def _same_task(one: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two creations share a brief (with its images) or an agent name."""
    if one.get("prompt") and all(
        one.get(key) == other.get(key) for key in ("prompt", "image_refs")
    ):
        return True
    return bool(one.get("name")) and one["name"] == other.get("name")


def _unknown(receipt: dict[str, Any] | None) -> bool:
    """Whether a creation, or the delivery of its brief, is still unconfirmed."""
    if receipt is None:
        return True
    steps = [receipt, *(receipt.get("deliveries") or [])]
    return any(step.get("status") == "uncertain" for step in steps)


def _conflict(reason: str, receipt: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "status": "request_conflict",
        "success": False,
        "executed": False,
        "error": "Call ID reused with different arguments.",
        "reason": f"{reason} Nothing new was created.",
        "creation": receipt or dict(_UNCONFIRMED),
    }


class CreationClaims:
    """One durable claim per creation, grouped by the user's request."""

    def __init__(self, ledger: LiveLedger) -> None:
        self._ledger = ledger
        # Reading the request's creations and claiming the next is one step:
        # parallel calls must see each other.
        self._lock = threading.Lock()

    def receipts(self, scope: str) -> list[dict[str, Any]]:
        """The receipt of every creation in this request, oldest first."""
        if not scope:
            return []
        rows = self._ledger.operations(_session(scope))
        return [receipt or dict(_UNCONFIRMED) for *_, receipt in rows]

    def answered(self, args: dict[str, Any], tokens: Container[str]) -> bool:
        """Whether a claim for this call would be answered without creating anything."""
        scope = str(args.get("_dispatch_scope") or "")
        return bool(scope) and self._match(scope, args, tokens)[1] is not None

    def claim(
        self, args: dict[str, Any], tokens: Container[str], *, trace_id: str = "",
    ) -> tuple[Claim, dict[str, Any] | None]:
        """Claim a creation before anything opens, or return the answer it already has.

        ``tokens`` are the request IDs this app issued for sends. They name a
        target, and one resolve may precede several creations, so within a
        request they never name a creation.
        """
        scope = str(args.get("_dispatch_scope") or "")
        if not scope and args.get("request_id"):
            # No host request: the caller's own ID is the only identity there is.
            scope, tokens = str(args["request_id"]), ()
        scope = scope or trace_id or uuid4().hex
        with self._lock:
            claim, answer = self._match(scope, args, tokens)
            if answer is None:
                answer = self._ledger.claim(*claim, str(args["action"]), _arguments(args), 0)
        return claim, answer

    def _match(
        self, scope: str, args: dict[str, Any], tokens: Container[str],
    ) -> tuple[Claim, dict[str, Any] | None]:
        tool, wanted = str(args["action"]), _arguments(args)
        own_id = str(args.get("request_id") or "").strip()
        if own_id in tokens:
            own_id = ""
        seed = json.dumps([scope, own_id] if own_id else [scope, tool, wanted], sort_keys=True)
        claim = Claim(_session(scope), hashlib.sha256(seed.encode()).hexdigest()[:32])
        rows = self._ledger.operations(claim.session)
        for call_id, known_tool, known, receipt in rows:
            if (known_tool, known) == (tool, wanted):
                return Claim(claim.session, call_id), receipt or dict(_UNCONFIRMED)
        for call_id, known_tool, known, receipt in rows:
            if call_id in {claim.call_id, own_id}:
                return claim, _conflict(
                    "This request_id belongs to another creation. Repeat its exact arguments "
                    "to retry it; a separate task needs no request_id, or a new one.",
                    receipt,
                )
            unknown = _unknown(receipt)
            if not unknown and not (receipt or {}).get("agents"):
                continue  # refused before anything opened: it owns no task
            if "open_workspace" in {tool, known_tool}:
                return claim, _conflict(
                    "One request opens at most one workspace, and no other agents beside it.",
                    receipt,
                )
            if _same_task(wanted, known) and (unknown or not own_id):
                return claim, _conflict(
                    "This request already created an agent with this brief or name. Observe "
                    "it. Only if the user asked for another one, and the outcome of the first "
                    "is known, call create with a new request_id.",
                    receipt,
                )
        return claim, None
