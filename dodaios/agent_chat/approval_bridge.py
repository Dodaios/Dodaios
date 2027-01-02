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

Bypass asks nothing: payments, final deletes, a first message and an agent's
own ask-first rules run too (docs/risky-actions.md). It is read from the chat for
each call, so a switch to it or away from it counts at once, also while a turn
runs. What an event from outside
or somebody else started is no work of the owner's Bypass and asks as in ``ask``
(``dodaios.safety.bypass``). A call that runs without the owner and is more than
reversible is not ``accept-edits``' to answer.

A tool the person once answered with "always allow" is approved without a
card for the rest of the session, in every stance below ``bypass`` except
``always_ask``; a call that needs the person each time
(:func:`rules_never_cover`) asks anyway. The tool that runs any app action is
remembered per action (:func:`approval_key`): one "always allow" for pinning a
chat never covers deleting one. The
blacklist is never reached from here: ``RiskTierEvaluator.evaluate`` raises
for a blacklisted call before the executor ever asks anyone, in every stance
— "bypass" bypasses the ASKING, not the blocking. The same goes for a message
with a secret in it.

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
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final, TypeVar
from uuid import UUID

from dodaios.agent_chat.tools import path_within
from dodaios.app_actions.catalog import RUN_TOOL
from dodaios.core.events import ActionApprovalRequired, ActionApproved, ActionDenied, ActionProposed
from dodaios.core.mcp_names import OPEN_AGENTS_CALL, OPEN_AGENTS_TOOL, own_cli_tool
from dodaios.core.protocols import has_a_yes
from dodaios.safety import approval_amendments
from dodaios.safety.bypass import OUTSIDE, asks_kind, made_in, started_outside
from dodaios.trust.expectations import EXPECT_KEY
from dodaios.trust.hooks import before_execute

log = logging.getLogger(__name__)

#: ``ExecutionContext.config["approval_ref"]`` for one chat session.
REF_PREFIX: Final[str] = "agent-chat:"

#: The folder tools an ``accept-edits`` stance waves through.
EDIT_TOOLS: Final[frozenset[str]] = frozenset({"Write", "Edit"})

#: How many ``ActionProposed`` argument sets are remembered for the cards'
#: "what exactly" — one per in-flight call would do; a few more cost nothing.
_ARGS_CACHE_SIZE: Final[int] = 64

#: The one argument of a call whose real ones left that cache: nobody can judge
#: it any more, so it goes to the person with the event's preview.
ARGS_LOST: Final[str] = "arguments_not_available"

#: What the card's ``ask`` callback answers with.
AskFn = Callable[[str, str, dict[str, Any], str], Awaitable[str]]
_T = TypeVar("_T")


def approval_ref(session_id: str) -> str:
    return f"{REF_PREFIX}{session_id}"


def approval_key(tool_name: str, args: dict[str, Any] | None) -> str:
    """What an approval of this call is remembered under: the tool, or one app action.
    Another server's tool of the same name stays that server's."""
    from dodaios.trust.rules import rule_tool_key

    if rule_tool_key(tool_name) != RUN_TOOL:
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
    #: The chat's working folder: ``accept-edits`` covers files inside it only.
    cwd: Path | None = None
    #: Calls the vendor CLI already asked about on its own control channel
    #: (Claude Code's ``can_use_tool``), as ``(tool, arguments)``: the executor's
    #: gate for that one call is answered without a second card. An entry
    #: without arguments stands for the next call of the tool.
    pre_approved: list[tuple[str, dict[str, Any] | None]] = field(default_factory=list)
    #: A society agent's ask-first rules, which hold in every stance but ``bypass``.
    force_ask: Callable[[str, dict[str, Any]], bool] = field(default=lambda _name, _args: False)
    #: How the turn that armed this asks first (``safety.bypass.asks_kind``).
    asks: str = field(default_factory=lambda: OUTSIDE if started_outside() else asks_kind())

    def take_cli_approval(self, name: str, args: dict[str, Any]) -> bool:
        """Whether the vendor CLI asked about exactly this call; its yes is used up."""
        for entry in self.pre_approved:
            # The CLI showed the call with the model's ``expect``, which the
            # executor takes out before it asks.
            asked = entry[1]
            bare = asked and {k: v for k, v in asked.items() if k != EXPECT_KEY}
            if entry[0] == name and (asked is None or args in (asked, bare)):
                self.pre_approved.remove(entry)
                return True
        return False

    def accepts_edit(self, name: str, args: dict[str, Any]) -> bool:
        """Whether ``accept-edits`` covers this edit: a file inside the chat's folder."""
        return (
            self.stance == "accept-edits"
            and name in self.edit_tools
            and self.cwd is not None
            and path_within(self.cwd, args.get("file_path"))
        )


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
        #: ``(session_id, tool_name, args) -> bool``: uses up the Allow of a card
        #: that was set aside (``DeferredApprovals.take_grant``), so the call it
        #: answered cannot run a second time on it, whoever approves the first.
        self.take_grant: Callable[[str, str, dict[str, Any]], bool] = lambda _s, _t, _a: False
        #: ``session_id -> stance``: the chat's stance as it is now, ``""`` when unknown.
        self.chat_stance: Callable[[str], str] = lambda _sid: ""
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

    def stance(self, ref: str) -> str:
        """The stance of the chat turn running for ``ref``, ``""`` for none."""
        grant = self._grants.get(ref)
        return self._stance_now(grant) if grant is not None else ""

    def ordered(self, ref: str) -> str:
        """Why that turn asks whatever the chat's mode, as whoever ordered it, or something in
        it, does: a mark of ``safety.bypass``, ``""`` when it does not."""
        from dodaios.agent_chat.tool_context import told_by

        grant = self._grants.get(ref)
        if grant is None:
            return ""
        by_mode = grant.asks in ("", "mode")
        return told_by(grant.session_id, grant.turn_id) if by_mode else grant.asks

    def _stance_now(self, grant: ChatGrant) -> str:
        """The turn's stance, with Bypass as the chat has it now."""
        now = self.chat_stance(grant.session_id)
        return now if now and "bypass" in (now, grant.stance) else grant.stance

    def note_cli_approval(
        self, ref: str, tool_name: str, args: dict[str, Any] | None = None
    ) -> None:
        """A vendor CLI's own prompt for one call of ``tool_name`` was answered "allow".

        In a run nobody watches the app itself let the CLI go on, so that this gate judges
        the call: nobody has said yes to it yet.
        """
        from dodaios.safety.reversibility import unattended_origin
        from dodaios.society.routine_runner import is_routine_session

        if unattended_origin(None) or is_routine_session(ref):
            return
        grant = self._grants.get(ref)
        # Another server's tool of the same name never reaches this gate.
        own = OPEN_AGENTS_TOOL if tool_name == OPEN_AGENTS_CALL else own_cli_tool(tool_name)
        if grant is not None and own is not None:
            grant.pre_approved.append((own, copy.deepcopy(args)))

    def take_cli_approval(self, ref: str, name: str, args: dict[str, Any]) -> bool:
        """Whether the vendor CLI just asked the person about exactly this call of one of the
        app's own tools, for a tool that does not pass the executor; its yes is used up."""
        grant = self._grants.get(ref)
        return grant is not None and grant.take_cli_approval(name, args)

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
                # A call that outlived its turn (a browser task that went on in the background):
                # nobody would see its card, so the chat's mode answers, for its own work alone.
                chat = (ref or "").removeprefix(REF_PREFIX)
                if event.bypass_counts and made_in(chat) and self.chat_stance(chat) == "bypass":
                    await self._bus.publish(
                        ActionApproved(
                            trace_id=event.trace_id,
                            tool_name=event.tool_name,
                            approved_by="chat-bypass",
                        )
                    )
                return
            args = self._args.get(event.trace_id)
            if args is None:
                args = self._args[event.trace_id] = {ARGS_LOST: event.args_preview}
            decision = self._decide_inline(
                replace(grant, stance=self._stance_now(grant)),
                event.tool_name, args, event.folder, bypass_counts=event.bypass_counts,
            )
            if event.reason == "reversibility" and not has_a_yes(decision):
                # The call runs without the owner and cannot simply be taken back: "accept
                # edits" is no answer to that (ADR-0040).
                decision = None
            if decision is not None:
                self.take_grant(grant.session_id, event.tool_name, args)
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
        grant: ChatGrant,
        tool_name: str,
        args: dict[str, Any] | None = None,
        folder: str = "",
        *,
        bypass_counts: bool = True,
    ) -> str | None:
        """The ``approved_by`` label when the stance decides without a card, else None."""
        name = _bare(tool_name)
        # Fixed-human tools (admin elevation, plugin install, MCP server mutations)
        # always require an explicit human confirmation per call, even in bypass.
        if _requires_fixed_human(tool_name, args or {}):
            return None
        # Bypass means what it says (maintainer, 2026-11-13): nothing asks in
        # this stance — no hard limit, no saved ask rule, no new recipient.
        # Two exceptions (the person, 2026-11-18): a call that moves money and
        # a catastrophic shell command (wiping a disk, reading stored
        # passwords) ask in every stance (``action_policy.tool_call_risk``).
        # The blacklist and the dark web stop a call before any approval.
        if grant.stance == "bypass":
            return None if _always_asks(tool_name, args or {}) else "chat-bypass"
        if grant.stance == "always_ask" or grant.force_ask(name, args or {}):
            return None
        if rules_never_cover(tool_name, args, folder):
            return None
        if _bare(approval_key(name, args)) in grant.always_allowed or grant.take_cli_approval(
            name, args
        ):
            return "user"
        return "chat-accept-edits" if grant.accepts_edit(name, args) else None

    async def _ask_and_answer(self, grant: ChatGrant, event: ActionApprovalRequired) -> None:
        args = self._args.pop(event.trace_id, None) or {}
        summary = _summary(event.tool_name, args, event.args_preview)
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
            # Nobody clicks a card in Bypass: the switch to it answered this one.
            switched = (
                decision == "allow" and args == before
                and event.bypass_counts and self._stance_now(grant) == "bypass"
            )
            await self._bus.publish(
                ActionApproved(
                    trace_id=event.trace_id, tool_name=event.tool_name,
                    approved_by="chat-bypass" if switched else "user",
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


def rules_never_cover(tool_name: str, args: dict[str, Any], folder: str = "") -> bool:
    """Whether this call asks the person each time, whatever was allowed before.

    A hard limit (money, credentials, deleting for good, a new recipient), a
    doubtful send, a ``confirm`` action of docs/risky-actions.md, a fixed-human
    tool, and a call nobody can judge. Every place that answers from an earlier
    "Always allow" asks this first. ``folder`` is where the call starts its commands.
    """
    return (
        ARGS_LOST in args
        or _requires_fixed_human(tool_name, args)
        or before_execute(tool_name, args).needs_person
        or _always_asks(tool_name, args, folder)
    )


async def off_the_loop(args: Any, judge: Callable[[], _T]) -> _T:
    """``judge()``, on a thread where ``args`` hold a long text: reading a script takes a while,
    and chats, clicks and voice share the loop (as in ``ToolExecutor._evaluate_policy``)."""
    from dodaios.safety.tool_executor import is_long

    if isinstance(args, dict) and is_long(args):
        return await asyncio.to_thread(judge)
    return judge()


def _always_asks(tool_name: str, args: dict[str, Any], folder: str = "") -> bool:
    """Money and catastrophic commands: no "Always allow" covers them (``action_policy``). Nor
    what the table refuses: here a coding CLI asks about a tool of its own."""
    from dodaios.safety.action_policy import Severity, tool_call_risk

    try:
        finding = tool_call_risk(tool_name, args, folder)
    except Exception:  # noqa: BLE001 — fail closed so a broken check never silently approves
        log.warning(
            "chat approval bridge: risk check failed for %s; failing closed",
            tool_name,
            exc_info=True,
        )
        return True
    return finding is not None and finding.severity in (Severity.CONFIRM, Severity.BLOCK)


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
    from dodaios.app_actions.catalog import live_catalog

    if approval_key(tool_name, args) == tool_name:
        return ""
    entry = live_catalog().get(str(args.get("action_id") or ""))
    return entry.title if entry is not None else ""


def _summary(tool_name: str, args: dict[str, Any], preview: str) -> str:
    if title := action_title(tool_name, args):
        return title
    for key in ("command", "file_path", "pattern", "path", "query", "title", "to"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().splitlines()[0][:200]
    return (preview or "")[:200]


__all__ = [
    "ARGS_LOST",
    "EDIT_TOOLS",
    "REF_PREFIX",
    "AskFn",
    "ChatApprovalBridge",
    "ChatGrant",
    "action_title",
    "approval_key",
    "approval_ref",
    "off_the_loop",
    "rules_never_cover",
]
