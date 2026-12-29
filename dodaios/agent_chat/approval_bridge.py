"""The chat's approval card answers ``ToolExecutor``'s ticket.

On the Jarvis surface a typed turn runs on Jarvis' own harness, and its tools
run through ``ToolExecutor`` (dodaios/safety/tool_executor.py). When the
executor decides a call needs a person — an ``ask``-tier tool, or a
plausibility doubt — it arms an approval ticket, publishes
``ActionApprovalRequired`` and waits for an ``ActionApproved`` /
``ActionDenied`` on the bus. On the voice path that decision is a spoken
"yes" on the next turn; here it is a CLICK on the chat's approval card. This
bridge is what turns the click into the bus event the ticket is waiting for,
and what makes the chat's permission stance mean something:

============  ==================  ============  ==================
stance        folder Write/Edit   RunCommand    Jarvis ask-tier
============  ==================  ============  ==================
``ask``       card                card          card
``accept-edits``  approved         card          card
``bypass``    approved            approved      approved
``plan``      (not offered)       (not offered) (not offered)
============  ==================  ============  ==================

A tool the person once answered with "always allow" is approved without a
card for the rest of the session, in every stance below ``bypass``. The tool
that runs any app action is remembered per action (:func:`approval_key`): one
"always allow" for pinning a chat never covers deleting one. The
blacklist is never reached from here: ``RiskTierEvaluator.evaluate`` raises
for a blacklisted call before the executor ever asks anyone, in every stance
— "bypass" bypasses the ASKING, not the blocking.

Shape, and the one rule it obeys: like ``TaskAutoApprover`` this is ONE
persistent subscriber with a map of grants keyed by ``approval_ref`` (the
chat stamps ``"agent-chat:<session_id>"`` through its tool context, the
executor echoes it on the event), so several chats can run at once without
a subscribe/unsubscribe race. And it NEVER awaits the person inside the
handler: ``EventBus.publish`` awaits every subscriber, so a handler that
blocked on a click would stall the executor's own publish. A synchronous
decision (a stance or an "always") is published inline; a card is asked in
a task of its own and the decision published when it lands.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Final
from uuid import UUID

from dodaios.app_actions.catalog import RUN_TOOL
from dodaios.core.events import ActionApprovalRequired, ActionApproved, ActionDenied, ActionProposed
from dodaios.safety import approval_amendments
from dodaios.trust.hooks import before_execute

log = logging.getLogger(__name__)

#: ``ExecutionContext.config["approval_ref"]`` for one chat session.
REF_PREFIX: Final[str] = "agent-chat:"

#: The folder tools an ``accept-edits`` stance waves through.
EDIT_TOOLS: Final[frozenset[str]] = frozenset({"Write", "Edit"})

#: How many ``ActionProposed`` argument sets are remembered for the cards'
#: "what exactly" — one per in-flight call would do; a few more cost nothing.
_ARGS_CACHE_SIZE: Final[int] = 64

#: What the card's ``ask`` callback answers with.
AskFn = Callable[[str, str, dict[str, Any], str], Awaitable[str]]


def approval_ref(session_id: str) -> str:
    return f"{REF_PREFIX}{session_id}"


def approval_key(tool_name: str, args: dict[str, Any] | None) -> str:
    """What an approval of this call is remembered under: the tool, or one app action."""
    if _bare(tool_name) != RUN_TOOL:
        return tool_name
    return f"{RUN_TOOL}:{str((args or {}).get('action_id') or '').strip()}"


@dataclass(slots=True)
class ChatGrant:
    """What one chat turn allows without asking, and how it asks otherwise."""

    session_id: str
    turn_id: str
    #: ``ask`` | ``accept-edits`` | ``bypass`` | ``plan`` (permissions.py).
    stance: str
    #: The tools the person waved through with "always allow" this session —
    #: shared with the service, which owns the set.
    always_allowed: set[str]
    #: ``ask(call_id, tool_name, args, summary) -> "allow" | "allow_always" |
    #: "deny" | "cancel"`` — the service's card.
    ask: AskFn
    #: The timeline row the card belongs to (the step mirror's open call for
    #: this tool), else a fresh id.
    call_id_for: Callable[[str], str] = field(default=lambda name: "")
    edit_tools: frozenset[str] = EDIT_TOOLS
    #: Tools the vendor CLI already asked about on its own control channel
    #: this turn (Claude Code's ``can_use_tool``): the executor's gate for the
    #: same tool is answered without a second card.
    pre_approved: set[str] = field(default_factory=set)
    #: Society's explicit require-approval rules override Bypass.
    force_ask: Callable[[str, dict[str, Any]], bool] = field(default=lambda _name, _args: False)


class ChatApprovalBridge:
    """One subscriber, many chats: turns approval tickets into cards and back."""

    def __init__(self, bus: Any) -> None:
        self._bus = bus
        self._grants: dict[str, ChatGrant] = {}
        self._args: OrderedDict[UUID, dict[str, Any]] = OrderedDict()
        self._tasks: set[asyncio.Task[None]] = set()
        #: Open cards by ticket. A ticket settled anywhere else — the executor's
        #: own timeout, another surface's answer — closes its card here, so a
        #: late click can no longer read "approved" for a call that was refused.
        self._asking: dict[UUID, asyncio.Task[None]] = {}
        #: ``(session_id, tool_name) -> bool``: whether an "Always allow" also
        #: stops this chat asking for the whole tool. The service answers no
        #: when the card saved a rule on the agent instead: that rule (perhaps
        #: one action only) governs, and the chat must not widen it.
        self.chat_keeps_always: Callable[[str, str], bool] = lambda _sid, _tool: True
        #: ``(session_id, call_id) -> text``: why the person (or the chat, for a
        #: card set aside) refused, handed to the agent as the denial's reason.
        self.deny_reason: Callable[[str, str], str] = lambda _sid, _call: ""
        bus.subscribe(ActionProposed, self._on_proposed)
        bus.subscribe(ActionApprovalRequired, self._on_required)
        bus.subscribe(ActionApproved, self._on_settled)
        bus.subscribe(ActionDenied, self._on_settled)

    # ------------------------------------------------------------ grants

    def arm(self, ref: str, grant: ChatGrant) -> None:
        self._grants[ref] = grant

    def disarm(self, ref: str) -> None:
        self._grants.pop(ref, None)

    def is_armed(self, ref: str) -> bool:
        return ref in self._grants

    def note_cli_approval(
        self, ref: str, tool_name: str, args: dict[str, Any] | None = None
    ) -> None:
        """A vendor CLI's own prompt for this call was answered "allow"."""
        grant = self._grants.get(ref)
        if grant is not None:
            grant.pre_approved.add(_bare(approval_key(tool_name, args)))

    # ------------------------------------------------------------ events

    async def _on_proposed(self, event: ActionProposed) -> None:
        # The card wants the real arguments; the approval event only carries
        # a redacted preview. Keep the last few proposals by trace.
        try:
            self._args[event.trace_id] = dict(event.args or {})
            while len(self._args) > _ARGS_CACHE_SIZE:
                self._args.popitem(last=False)
        except Exception:  # noqa: BLE001 — AP-18: a subscriber never raises into the bus
            log.debug("chat approval bridge: could not cache proposed args", exc_info=True)

    async def _on_required(self, event: ActionApprovalRequired) -> None:
        try:
            ref = getattr(event, "approval_ref", None)
            grant = self._grants.get(ref) if ref else None
            if grant is None:
                return
            args = self._args.get(event.trace_id) or {}
            decision = self._decide_inline(grant, event.tool_name, args)
            if decision is not None:
                self._args.pop(event.trace_id, None)
                await self._bus.publish(
                    ActionApproved(
                        trace_id=event.trace_id,
                        tool_name=event.tool_name,
                        approved_by=decision,
                    )
                )
                return
            task = asyncio.create_task(
                self._ask_and_answer(grant, event),
                name=f"agent-chat-approval-{grant.session_id[:8]}",
            )
            self._tasks.add(task)
            self._asking[event.trace_id] = task
            task.add_done_callback(self._tasks.discard)
            task.add_done_callback(lambda done, tid=event.trace_id: self._forget(tid, done))
        except Exception:  # noqa: BLE001 — AP-18: a subscriber never raises into the bus
            log.warning("chat approval bridge: could not handle an approval request", exc_info=True)

    def _forget(self, trace_id: UUID, task: asyncio.Task[Any] | None) -> None:
        if self._asking.get(trace_id) is task:
            del self._asking[trace_id]

    async def _on_settled(self, event: ActionApproved | ActionDenied) -> None:
        """Close the card of a ticket that was decided without it."""
        try:
            task = self._asking.pop(event.trace_id, None)
            if task is not None and not task.done():
                log.info(
                    "chat approval bridge: %s was settled elsewhere; closing its card",
                    event.tool_name,
                )
                task.cancel()
        except Exception:  # noqa: BLE001 — AP-18: a subscriber never raises into the bus
            log.warning("chat approval bridge: could not close a settled card", exc_info=True)

    # ------------------------------------------------------------ policy

    def _chat_keeps(self, grant: ChatGrant, tool_name: str) -> bool:
        try:
            return bool(self.chat_keeps_always(grant.session_id, tool_name))
        except Exception:  # noqa: BLE001 — as before: the chat remembers the tool
            log.warning("chat approval bridge: always-allow check failed", exc_info=True)
            return True

    @staticmethod
    def _decide_inline(
        grant: ChatGrant, tool_name: str, args: dict[str, Any] | None = None
    ) -> str | None:
        """The ``approved_by`` label when the stance decides without a card, else None."""
        name = _bare(tool_name)
        # Fixed-human tools (admin elevation, plugin install, MCP server mutations)
        # always require an explicit human confirmation per call, even in bypass.
        if _requires_fixed_human(tool_name, args or {}):
            return None
        # Bypass runs routine tools and messages to known recipients directly.
        # Three exceptions still stop for the person in Bypass:
        # 1) moving money or catastrophic shell commands (``action_policy.tool_call_risk``),
        # 2) writing to a brand-new recipient never contacted before (``new_recipient``),
        #    so the person sees the outbound draft card before a first message leaves.
        # The blacklist and the dark web stop a call before any approval.
        if grant.stance == "bypass":
            if _always_asks(tool_name, args or {}) or _is_new_recipient(tool_name, args or {}):
                return None
            return "chat-bypass"
        if grant.stance == "always_ask" or grant.force_ask(name, args or {}):
            return None
        # A hard limit (money, credentials, deleting for good, a new recipient)
        # and a doubtful send need a person in every asking stance: no
        # "always" answers them.
        if before_execute(tool_name, args or {}).needs_person:
            return None
        key = _bare(approval_key(tool_name, args))
        if key in grant.always_allowed or key in grant.pre_approved:
            return "user"
        if grant.stance == "accept-edits" and name in grant.edit_tools:
            return "chat-accept-edits"
        return None

    async def _ask_and_answer(self, grant: ChatGrant, event: ActionApprovalRequired) -> None:
        args = self._args.pop(event.trace_id, None) or {}
        summary = action_title(event.tool_name, args) or _summary(args, event.args_preview)
        call_id = ""
        try:
            call_id = grant.call_id_for(event.tool_name) or ""
        except Exception:  # noqa: BLE001 — a missing row is cosmetic, the card still asks
            log.debug("chat approval bridge: no timeline row for %s", event.tool_name)
        before = copy.deepcopy(args)
        try:
            decision = await grant.ask(call_id, event.tool_name, args, summary)
        except Exception:  # noqa: BLE001 — the ticket must be answered either way
            log.warning("chat approval bridge: the card failed; denying", exc_info=True)
            decision = "deny"
        # Our own answer below must not read as "settled elsewhere".
        self._forget(event.trace_id, asyncio.current_task())
        if decision in ("allow", "allow_always", "save_draft"):
            if args != before or decision == "save_draft":
                # The person edited the call (or chose Save as draft) on the
                # card: the executor runs their version after checking it again.
                diff = _changed(before, args)
                if decision == "save_draft":
                    diff["_saved_as_draft"] = {"before": "send", "after": "draft"}
                approval_amendments.put(event.trace_id, args, diff)
            if (
                decision == "allow_always"
                and not _requires_fixed_human(event.tool_name, args)
                and self._chat_keeps(grant, event.tool_name)
            ):
                grant.always_allowed.add(_bare(approval_key(event.tool_name, args)))
            await self._bus.publish(
                ActionApproved(
                    trace_id=event.trace_id, tool_name=event.tool_name, approved_by="user"
                )
            )
            return
        reason = "cancelled" if decision == "cancel" else "declined by the person"
        said = ""
        try:
            said = self.deny_reason(grant.session_id, call_id) if decision == "deny" else ""
        except Exception:  # noqa: BLE001 — the plain reason still says no
            log.debug("chat approval bridge: no denial reason", exc_info=True)
        if said:
            reason = f"{reason}: {said}"[:1500]
        await self._bus.publish(
            ActionDenied(trace_id=event.trace_id, tool_name=event.tool_name, reason=reason)
        )


def _requires_fixed_human(tool_name: str, args: dict[str, Any]) -> bool:
    """True when ``risk_tier`` designates the tool as per-call human-only."""
    from types import SimpleNamespace

    from dodaios.safety.risk_tier import requires_human_approval

    try:
        stub: Any = SimpleNamespace(name=_bare(tool_name))
        return bool(requires_human_approval(stub, args, include_hard_limits=False))
    except Exception:  # broad-except: fail closed if safety check raises
        log.warning(
            "chat approval bridge: fixed-human check failed for %s; failing closed",
            tool_name,
            exc_info=True,
        )
        return True


def _always_asks(tool_name: str, args: dict[str, Any]) -> bool:
    """Money and catastrophic commands ask even in Bypass (``action_policy``)."""
    from dodaios.safety.action_policy import Severity, tool_call_risk

    try:
        finding = tool_call_risk(tool_name, args)
    except Exception:  # noqa: BLE001 — fail closed so a broken check never silently approves
        log.warning(
            "chat approval bridge: risk check failed for %s; failing closed",
            tool_name,
            exc_info=True,
        )
        return True
    return finding is not None and finding.severity is Severity.CONFIRM


def _is_new_recipient(tool_name: str, args: dict[str, Any]) -> bool:
    """First outbound message to an unknown recipient stops for a draft card even in Bypass."""
    from dodaios.trust.hard_limits import hard_limit_for

    try:
        return hard_limit_for(tool_name, args) == "new_recipient"
    except Exception:  # broad-except: fail closed so a broken ledger never silently sends
        log.warning(
            "chat approval bridge: recipient check failed for %s; failing closed",
            tool_name,
            exc_info=True,
        )
        return True


def _changed(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, str]]:
    """``{argument: {before, after}}`` for the arguments the person's edit changed."""
    out: dict[str, dict[str, str]] = {}
    for key in {*before, *after}:
        if before.get(key) != after.get(key):
            out[str(key)] = {
                "before": str(before.get(key, ""))[:2000],
                "after": str(after.get(key, ""))[:2000],
            }
    return out


def _bare(tool_name: str) -> str:
    """A tool's own name without an MCP prefix (``mcp__jarvis__open-app`` -> ``open-app``)."""
    name = tool_name or ""
    if name.startswith("mcp__"):
        return name.split("__", 2)[-1]
    return name


def action_title(tool_name: str, args: dict[str, Any]) -> str:
    """What an app action does, for its card, whose arguments only name an id."""
    if _bare(tool_name) != RUN_TOOL:
        return ""
    from dodaios.app_actions.catalog import live_catalog

    entry = live_catalog().get(str(args.get("action_id") or ""))
    return entry.title if entry is not None else ""


def _summary(args: dict[str, Any], preview: str) -> str:
    for key in ("command", "file_path", "pattern", "path", "query", "title", "to"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().splitlines()[0][:200]
    return (preview or "")[:200]


__all__ = [
    "EDIT_TOOLS",
    "REF_PREFIX",
    "AskFn",
    "ChatApprovalBridge",
    "ChatGrant",
    "action_title",
    "approval_key",
    "approval_ref",
]
