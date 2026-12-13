"""Tell the creations of one user request apart, and recognise their retries.

The host's dispatch scope names the user's request, not one creation in it. It
used to be the whole identity, so "start an agent for each of these issues"
opened the first agent and refused every other one as "Call ID reused with
different arguments." (live 2026-11-30: in parallel, one after another, and
again in the next turn). A request now holds any number of creations:

* the same arguments again are a retry and read the receipt;
* a ``request_id`` of the caller's own names one creation, so other arguments
  under it are refused;
* creations in different folders, or for different coding CLIs, are different
  wishes ("open project A with an agent and start another one in B");
* otherwise the same brief or the same agent name with other details is a
  changed retry, not a second task, and so is an agent without a task of its
  own beside a workspace that just opened with one. Both are refused unless the
  call has its own new ``request_id`` and the earlier outcome is known;
* one request opens a folder as a workspace at most once.

In a chat a request is what the turn was last told (``tool_context``): its
message, a message sent into it, or the results of its agents.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Callable, Container
from typing import Any, NamedTuple
from uuid import uuid4

from dodaios.live.state import LiveLedger

from .chat_threads import default_spawn_mode, spawn_mode
from .intent import canonical_agent

#: The folder a creation works in, kept beside its arguments: it tells two
#: wishes apart but is no part of a retry's identity. The folder of an unnamed
#: place is the one on screen, which can change between a call and its retry.
_PLACE = "_place"

_REPEATED = (
    "This request already started these agents; this call started nothing. To continue "
    "or redo the work, send to them."
)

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
    effective_default = default_spawn_mode()
    if spawn_mode(wanted.get("mode"), default=effective_default) == effective_default:
        wanted.pop("mode", None)
    if wanted.get("count") == 1:
        wanted.pop("count")
    wanted = {key: value for key, value in wanted.items() if value not in (None, "", [], {})}
    # Scope is part of image authorization, even though it is host-owned.
    if wanted.get("image_refs"):
        wanted["image_scope"] = args.get("_image_scope", "")
    return wanted


def agents_of(creations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every agent these creation receipts name."""
    return [agent for creation in creations for agent in creation.get("agents") or []]


def place_of(
    resolve: Callable[..., dict[str, Any]], args: dict[str, Any], graph: dict[str, Any],
) -> str:
    """The folder a creation works in, comparable; empty when it is not known.

    ``open_workspace`` opens a folder or project, never an existing workspace.
    """
    if args.get("action") == "open_workspace":
        args = {**args, "workspace": "", "workspace_id": ""}
        if not any(args.get(key) for key in ("folder", "project", "project_id")):
            return ""
    folder = str(resolve(args, graph).get("folder") or "")
    return os.path.normcase(os.path.normpath(folder)) if folder else ""


def _scope(args: dict[str, Any]) -> str:
    return str(args.get("_creation_scope") or args.get("_dispatch_scope") or "")


def _elsewhere(place: str, known: str) -> bool:
    """Whether two creations certainly work in different folders."""
    return bool(place and known) and place != known


def _other_cli(one: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two creations certainly start different coding CLIs."""
    if one.get("agents") or other.get("agents"):
        return False
    first, second = (canonical_agent(str(args.get("cli") or "")) for args in (one, other))
    return bool(first and second) and first != second


def _same_task(
    tool: str, one: dict[str, Any], known_tool: str, other: dict[str, Any],
) -> bool:
    """Whether a creation in the same folder is the earlier one's task once more."""
    if tool != known_tool and not (one.get("prompt") and other.get("prompt")):
        # The workspace already opened with an agent that can take the task.
        return True
    if _other_cli(one, other):
        return False
    if one.get("prompt") and all(
        one.get(key) == other.get(key) for key in ("prompt", "image_refs")
    ):
        return True
    # A workspace's name is its tab, not its agent.
    return tool == known_tool and bool(one.get("name")) and one["name"] == other.get("name")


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
        scope = _scope(args)
        return bool(scope) and self._match(scope, args, tokens)[1] is not None

    def claim(
        self, args: dict[str, Any], tokens: Container[str], *, trace_id: str = "",
    ) -> tuple[Claim, dict[str, Any] | None]:
        """Claim a creation before anything opens, or return the answer it already has.

        ``tokens`` are the request IDs this app issued for sends. They name a
        target, and one resolve may precede several creations, so within a
        request they never name a creation.
        """
        scope = _scope(args)
        if not scope and args.get("request_id"):
            # No host request: the caller's own ID is the only identity there is.
            scope, tokens = str(args["request_id"]), ()
        scope = scope or trace_id or uuid4().hex
        with self._lock:
            claim, answer = self._match(scope, args, tokens)
            if answer is None:
                kept = {**_arguments(args), _PLACE: str(args.get(_PLACE) or "")}
                answer = self._ledger.claim(*claim, str(args["action"]), kept, 0)
            elif args.get("_creation_scope") and answer.get("agents"):
                # A chat model must not report this receipt as one more agent.
                answer = {**answer, "already_started": True, "note": _REPEATED}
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
        place = str(args.get(_PLACE) or "")
        rows = [
            (call_id, known_tool, known.pop(_PLACE, ""), known, receipt)
            for call_id, known_tool, known, receipt in self._ledger.operations(claim.session)
        ]
        for call_id, known_tool, _, known, receipt in rows:
            if (known_tool, known) == (tool, wanted):
                return Claim(claim.session, call_id), receipt or dict(_UNCONFIRMED)
        for call_id, known_tool, known_place, known, receipt in rows:
            if call_id in {claim.call_id, own_id}:
                return claim, _conflict(
                    "This request_id belongs to another creation. Repeat its exact arguments "
                    "to retry it; a separate task needs no request_id, or a new one.",
                    receipt,
                )
            unknown = _unknown(receipt)
            if not unknown and not (receipt or {}).get("agents"):
                continue  # refused before anything opened: it owns no task
            if _elsewhere(place, known_place):
                continue
            if tool == known_tool == "open_workspace":
                return claim, _conflict(
                    "This request already opened a workspace there; create adds agents to it.",
                    receipt,
                )
            if _same_task(tool, wanted, known_tool, known) and (unknown or not own_id):
                return claim, _conflict(
                    "This request already created an agent for this. Observe it, or send it "
                    "its task when it has none yet. Only if the user asked for another one, "
                    "and the outcome of the first is known, call again with a new request_id.",
                    receipt,
                )
        return claim, None
