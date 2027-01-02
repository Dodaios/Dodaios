"""Approval cards, standing rules and their persistence."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import TYPE_CHECKING, Any

from dodaios.agent_chat import service as _s
from dodaios.agent_chat.approval_bridge import action_title, approval_key, off_the_loop
from dodaios.agent_chat.plan_review import PlanReview
from dodaios.core.mcp_names import OPEN_AGENTS_TOOL
from dodaios.safety.bypass import bypass_counts
from dodaios.trust.hooks import refusal_without_card

if TYPE_CHECKING:
    from dodaios.agent_chat.service_parts._host_state import AgentChatHostState as _HostBase
else:
    _HostBase = object

#: The longest a timed "allow always" may run (the phone offers 30m/1h/chat;
#: a day is the ceiling so a typo cannot wave a tool through for a week).
_TIMED_ALWAYS_MAX_S: float = 24 * 3600.0


def _as_shown_only(card: dict[str, Any]) -> dict[str, Any]:
    """The card with nothing to edit: what it shows is what runs, or nothing."""
    preview = card.get("preview")
    if not preview:
        return card
    fields = [{**field, "editable": False} for field in preview.get("fields", [])]
    return {**card, "preview": {**preview, "fields": fields}}


def _record_acp_options(service: Any, approval_id: str) -> frozenset[str] | None:
    from dodaios.agent_runtimes.acp import current_permission_option_kinds

    option_kinds = current_permission_option_kinds()
    bag = getattr(service, "_approval_options", None)
    if option_kinds is not None and isinstance(bag, dict):
        bag[approval_id] = option_kinds
    return option_kinds


def _clear_acp_options(service: Any, approval_id: str) -> None:
    bag = getattr(service, "_approval_options", None)
    if isinstance(bag, dict):
        bag.pop(approval_id, None)


def _never_remembered(name: str, args: dict[str, Any], session: Any) -> bool:
    """Whether an "Always allow" on this call answers it once and saves nothing.

    Money, credentials, deleting for good, a tool only a person starts and the
    ``confirm`` actions of docs/risky-actions.md. (A new recipient asks anyway; the
    rule itself is fine to keep.)
    """
    from dodaios.agent_chat.approval_bridge import _always_asks, _requires_fixed_human
    from dodaios.app_actions.catalog import deletes_for_good
    from dodaios.core.mcp_names import own_cli_tool
    from dodaios.trust.hard_limits import NO_RULE_LIMITS, hard_limit_for

    an_app_action = approval_key(name, args) != name
    return (
        hard_limit_for(name, args) in NO_RULE_LIMITS
        or an_app_action and deletes_for_good(str(args.get("action_id") or ""))
        or _requires_fixed_human(name, args)
        or _always_asks(own_cli_tool(name) or name, args, _folder_of(session))
    )


def _app_keeps_always(session: Any, name: str) -> bool:
    """Whether an "Always allow" in a coding thread is the app's to remember. Claude Code
    remembers its own, but not that of a card the app itself showed."""
    if session is None:
        return False
    return name == OPEN_AGENTS_TOOL or _s.session_runner(session) not in ("claude-cli", "glm-cli")


def _named(name: str, args: dict[str, Any]) -> str:
    """What a rule for this call covers, as its card and the Trust page say it."""
    from dodaios.agent_chat.approval_bridge import _bare
    from dodaios.agent_chat.approval_card import app_label

    return action_title(name, args) or app_label(_bare(name))


def _folder_of(session: Any) -> str:
    """Where the shell lines of this chat start, ``""`` if nobody knows."""
    return str(getattr(session, "cwd", "") or "")


def _note_allowed_elsewhere(name: str, args: dict[str, Any]) -> None:
    """The person allowed a connector of their own CLI: the executor never sees that call.

    Each agent spells such a name its own way; ``server/tool`` is one the executor runs.
    """
    from dodaios.trust.hard_limits import may_touch_a_limit
    from dodaios.trust.hooks import after_allowed

    if "/" not in name and may_touch_a_limit(name):
        after_allowed(name, args)


def _cli_rule_names(rule: dict[str, Any], tool: str) -> bool:
    """Whether a Claude Code session rule lets ``tool`` (a standing rule's, lower case) run."""
    from dodaios.agent_chat.runner_cli.claude import _CLAUDE_EDIT_TOOLS
    from dodaios.trust.rules import rule_tool_key

    if rule.get("type") == "setMode":
        return tool in {name.lower() for name in _CLAUDE_EDIT_TOOLS}
    return any(
        rule_tool_key(str(entry.get("toolName") or "")).lower() == tool
        for entry in rule.get("rules") or ()
        if isinstance(entry, dict)
    )


def _wants_the_person(name: str, args: dict[str, Any]) -> bool:
    """A sign-in page a server in the cloud sends: nobody else can go there."""
    return name == "CloudElicitation" and bool(args.get("url"))


class ApprovalsMixin(_HostBase):
    """Approval cards, standing rules and their persistence."""

    # ------------------------------------------------------------ approvals

    async def ask_in_turn(self, session_id: str, name: str, args: dict[str, Any]) -> str:
        """Ask the person on a card in the running turn: ``""`` once they allow it, else why not,
        for the agent to read."""
        turn_id, call_id = self.running_turn_id(session_id), uuid.uuid4().hex
        if not turn_id:
            return "The turn that asked has ended."
        decision = await self._ask(session_id, turn_id, call_id, name, args, "")
        said = self.take_deny_feedback(session_id, call_id)
        if decision in ("allow", "allow_always"):
            return ""
        return said or "The person declined this."

    def asked_by_cli(self, session_id: str, name: str, args: dict[str, Any]) -> bool:
        """Whether the person said yes to exactly this call on a card of the thread's own CLI.
        It counts once."""
        from dodaios.agent_chat.approval_bridge import approval_ref

        bridge = self._bridge
        return bridge is not None and bridge.take_cli_approval(
            approval_ref(session_id), name, args
        )

    async def _ask(
        self,
        session_id: str,
        turn_id: str,
        call_id: str,
        name: str,
        args: dict[str, Any],
        summary: str,
    ) -> str:
        from dodaios.agent_chat.approval_card import opened_agents

        session = self.store.get_session(session_id)
        mode = session.permission_mode if session is not None else ""
        summary = opened_agents(name, args, summary)
        if self.deferred_approvals.take_grant(session_id, name, args):
            # The person approved exactly this call on a card they had set aside
            # (approval_defer.py): their click, given earlier, answers it.
            if refusal := await off_the_loop(args, lambda: refusal_without_card(name, args)):
                self._deny_feedback[(session_id, call_id)] = refusal
                return "deny"
            _note_allowed_elsewhere(name, args)
            return "allow"
        if self._saved_rules_may_answer(session_id, name, args) and self._rule_allows(
            session_id, name, args
        ):
            # A rule the person saved earlier answers instead of a new card:
            # their own narrow rule, a standing "always", or a timed grant.
            return "allow"
        held = self._unanswered.pop((session_id, turn_id, call_id), "") if call_id else ""
        approval_id = held if held and held not in self._approvals else uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[str] = loop.create_future()
        self._approvals[approval_id] = fut
        self._approval_session[approval_id] = session_id
        self._approval_call[approval_id] = (name, args)
        option_kinds = _record_acp_options(self, approval_id)
        self._note_answerable(session_id, approval_id)
        await self._emit(
            session_id,
            _s.make_event(
                "approval_required",
                {
                    "turn_id": turn_id,
                    "approval_id": approval_id,
                    "call_id": call_id,
                    "name": name,
                    "input": args,
                    "summary": summary,
                },
            ),
        )

        async def withdraw() -> None:
            # Nobody will answer this card any more (the ticket expired or was
            # decided elsewhere, or the turn stopped). Close it, so it cannot
            # take a click that would no longer reach anything.
            try:
                await self._emit(
                    session_id,
                    _s.make_event(
                        "approval_resolved",
                        {"turn_id": turn_id, "approval_id": approval_id, "decision": "cancel"},
                    ),
                )
            except Exception:  # noqa: BLE001 — the cancellation must still propagate
                _s.log.warning("agent chat: could not close approval card %s", approval_id)

        try:
            decision = await fut
        except asyncio.CancelledError:
            await withdraw()
            raise
        finally:
            self._approvals.pop(approval_id, None)
            self._approval_session.pop(approval_id, None)
            self._approval_call.pop(approval_id, None)
            _clear_acp_options(self, approval_id)
            bypass_answers = approval_id in self._bypass_may_answer
            self._bypass_may_answer.discard(approval_id)
            edits = self._approval_edits.pop(approval_id, None)
            choice = self._approval_choice.pop(approval_id, None)
            timed_s = self._approval_timed.pop(approval_id, 0.0)
            feedback = self._approval_feedback.pop(approval_id, "")
            if feedback:
                # A gate reached over MCP has no timeline row, so no call id: its bridge
                # asks for the reason under the empty one.
                self._deny_feedback[(session_id, call_id)] = feedback
        if decision == "defer":
            # The person moved on: the call is refused with the reason, the card
            # stays open, and its later answer continues the work.
            await self.deferred_approvals.set_aside(
                _s.Deferred(
                    session_id,
                    turn_id,
                    approval_id,
                    call_id,
                    name,
                    dict(args),
                    summary,
                    option_kinds=option_kinds,
                )
            )
            self._deny_feedback[(session_id, call_id)] = _s.DEFER_NOTICE
            return "deny"
        decision, changed = self._apply_ask_edits(session_id, call_id, name, args, edits, decision)
        if decision == "allow_always":
            from dodaios.trust.hard_limits import NO_RULE_LIMITS, hard_limit_for

        def answered() -> tuple[str, dict[str, dict[str, str]]]:
            told, edited = self._apply_ask_edits(session_id, call_id, name, args, edits, decision)
            if told == "allow_always" and (
                mode == "always_ask" or _never_remembered(name, args, session)
            ):
                # Always ask, money, credentials, deleting for good: this call runs
                # once and nothing is remembered, whatever the answer asked for.
                told = "allow"
            return told, edited

        try:
            decision, changed = await off_the_loop(args, answered)
        except asyncio.CancelledError:
            await withdraw()
            raise
        if decision in ("allow", "allow_always"):
            _note_allowed_elsewhere(name, args)
        await self._emit(
            session_id,
            _s.make_event(
                "approval_resolved",
                {
                    "turn_id": turn_id,
                    "approval_id": approval_id,
                    "decision": decision,
                    **({"scope": choice[0]} if decision == "allow_always" and choice else {}),
                    **({"timed_s": int(timed_s)} if timed_s else {}),
                    **({"edited": changed} if changed else {}),
                    # The plan that is built, whole: the timeline shows it in
                    # place of the agent's own (``edited`` clips long texts).
                    **(
                        {"plan": str(args.get("plan") or "")}
                        if "plan" in changed and _s.plan_review.is_plan_tool(name)
                        else {}
                    ),
                },
            ),
        )
        if decision == "allow_always":
            key = approval_key(name, args)
            session = self.store.get_session(session_id)
            if choice is not None and session is not None:
                scope, breadth, narrow = choice
                try:
                    saved = await self._rule_from_card(
                        session,
                        approval_id,
                        turn_id,
                        name,
                        args,
                        "always_allow",
                        scope,
                        breadth,
                        narrow,
                    )
                except Exception:  # noqa: BLE001 — falls back to the surface's own "always"
                    _s.log.warning(
                        "agent chat: rule from the card failed for %s", name, exc_info=True
                    )
                    saved = None
                if saved is not None:
                    if narrow:
                        # Only the narrow rule was asked for: the runtime that
                        # asked must not widen it to the whole tool.
                        return "allow"
                    if choice[0] == "agent":
                        from dodaios.agent_chat.approval_bridge import _bare

                        self._ruled_on_agent.setdefault(session_id, set()).add(_bare(name))
                    return decision
                if narrow:
                    # A narrow rule that could not be saved never widens to the
                    # whole tool or the whole chat: this call runs once.
                    return "allow"
            handled = False
            hook = _s.kit_for(session.surface).session_always_allow if session is not None else None
            if hook is not None:
                # A surface with its own memory for "always allow" (a society
                # agent's approval rules) keeps the session's stance untouched.
                try:
                    handled = bool(await hook(session, name, args))
                except Exception:  # noqa: BLE001 — falls back to the session-wide default below
                    _s.log.warning(
                        "agent chat: always-allow hook failed for %s", name, exc_info=True
                    )
            if handled:
                pass
            elif session is not None and session.surface in ("jarvis", "society"):
                # A society chat whose tool no agent rule governs (a runtime's
                # own Edit or Bash) stops asking for that one tool, never for
                # the whole chat.
                self._always_allowed.setdefault(session_id, set()).add(key)
            elif _app_keeps_always(session, name):
                # "Always allow" stops asking for this tool, as in a terminal;
                # the thread's access mode stays what the person picked.
                self._tool_always.setdefault(session_id, set()).add(key)
            # Claude Code: the runner hands the CLI the rule it offered
            # (:meth:`cli_session_rules`); nothing else changes.
        return decision

    def _bypass_answers(self, session_id: str) -> bool:
        """Whether this chat stands in Bypass now, for work that covers, in a turn that may
        change something."""
        return self._stance_now(session_id) == "bypass" and self._own_work(session_id)

    def _own_work(self, session_id: str) -> bool:
        """Whether nobody whose work asks ordered the running turn, or something in it."""
        from dodaios.agent_chat.approval_bridge import approval_ref

        ordered = self._bridge.ordered(approval_ref(session_id)) if self._bridge else ""
        return bypass_counts(in_chat=session_id) and not ordered

    def _note_answerable(self, session_id: str, approval_id: str) -> None:
        """Whether a switch to Bypass answers this new card (:meth:`_settle_in_bypass`). Not a
        plan, which the person is reading, and not the card of work that asks whatever the
        chat's mode (``safety.bypass``)."""
        name, args = self._approval_call[approval_id]
        reads_it = _wants_the_person(name, args) or _s.plan_review.is_plan_tool(name)
        if self._own_work(session_id) and not reads_it:
            self._bypass_may_answer.add(approval_id)

    def _settle_in_bypass(self, session_id: str) -> None:
        """The person switched the chat to Bypass: an open card, also one set aside, gets the
        answer the next such call would."""
        if self._stance_now(session_id) != "bypass":
            return
        for approval_id in self._bypass_may_answer:
            name, _ = self._approval_call[approval_id]
            fut = self._approvals[approval_id]
            if self._approval_session[approval_id] == session_id and not fut.done():
                _s.log.info("agent chat %s: the switch to Bypass answers %s", session_id, name)
                fut.set_result("allow")
        for approval_id in self.deferred_approvals.pending(session_id):
            item = self.deferred_approvals.get(approval_id)
            if item.bypass_answers:
                _s.log.info("agent chat %s: the switch to Bypass answers %s", session_id, item.name)
                self.deferred_approvals.answer(approval_id, "allow", {}, item.args)

    async def _rules_answer(
        self, session_id: str, name: str, args: dict[str, Any], folder: str
    ) -> bool:
        """Whether something the person allowed before lets this call run without a card.

        What always needs the person, a change in Plan and everything in Always
        ask show their card: no rule, however it was saved, answers them.
        """
        from dodaios.agent_chat.approval_bridge import rules_never_cover
        from dodaios.agent_chat.runner_cli.claude import _mode_blocks_auto_allow
        from dodaios.core.tool_read_only import chat_is_read_only

        def ruled() -> bool | None:
            if rules_never_cover(name, args, folder):
                return None
            return self._standing_rule_allows(session_id, name, args)

        if (standing := await off_the_loop(args, ruled)) is None:
            return False
        # The mode is looked at last: the person may have changed it while the call was read.
        # A review or a meeting only reads, in a chat whose own mode is not Plan.
        session = self.store.get_session(session_id)
        mode = session.permission_mode if session is not None else ""
        modes = (mode, "plan") if chat_is_read_only(session_id) else (mode,)
        if any(_mode_blocks_auto_allow(m, name) for m in modes):
            return False
        return (
            standing
            or self._narrow_allows(session_id, name, args)
            or approval_key(name, args) in self._tool_always.get(session_id, ())
        )

    async def _settle_unwatched(self, session_id: str, name: str, args: dict[str, Any]) -> str:
        """A turn in an agent's chat that nobody watches never waits for a click."""
        session = self.store.get_session(session_id)
        if session is None or session.surface != "society" or _s.plan_review.is_plan_tool(name):
            return ""
        from dodaios.society.parked_calls import settle_unwatched

        return await settle_unwatched(session, name, args)

    def cli_session_rules(self, session_id: str) -> list[dict[str, Any]]:
        """The Claude Code session rules "Always allow" collected in this session."""
        return self._cli_rules.setdefault(session_id, [])

    def take_deny_feedback(self, session_id: str, call_id: str) -> str:
        """What the person typed when declining the card of ``call_id``, once."""
        return self._deny_feedback.pop((session_id, call_id), "")

    def always_allowed(self, session_id: str) -> set[str]:
        """The tools waved through with "always allow" in this session (Jarvis surface)."""
        return self._always_allowed.setdefault(session_id, set())

    def resolve_approval(
        self,
        session_id: str,
        approval_id: str,
        decision: str,
        *,
        scope: str = "",
        breadth: str = "",
        narrow: str = "",
        feedback: str = "",
        edits: dict[str, Any] | None = None,
        review: PlanReview | None = None,
        ttl_s: float = 0.0,
    ) -> bool:
        """Answer an open card. ``scope``/``breadth`` say where an "Always allow"
        lives (the card's rule editor), ``narrow`` how far a chat rule reaches;
        without them it does what it always did.

        ``edits`` maps an editable preview field to the person's new text (a
        mail's subject or body, an event's title or time). An edit that the
        action does not allow raises ``ValueError`` and the card stays open;
        an accepted one is what runs (``_ask`` amends the call's arguments).

        ``review`` is the person's review of a plan (``plan_review``): approved,
        the plan runs as they left it, their comments as its closing notes;
        declined, their comments and their version are the reason the agent
        reads. Only a plan card takes one."""
        self._refuse_unsendable_edits(session_id, edits)
        if decision not in _s.DECISIONS:
            raise ValueError(f"decision must be one of {_s.DECISIONS}")
        if scope and scope not in _s.RULE_SCOPES:
            raise ValueError(f"scope must be one of {_s.RULE_SCOPES}")
        if breadth and breadth not in _s.RULE_BREADTHS:
            raise ValueError(f"breadth must be one of {_s.RULE_BREADTHS}")
        if narrow and narrow not in _s.RULE_NARROWS:
            raise ValueError(f"narrow must be one of {_s.RULE_NARROWS}")
        if narrow and scope != "chat":
            raise ValueError("a narrow rule lives in this chat")
        deferred = self.deferred_approvals.session_of(approval_id) == session_id
        decision = self._apply_timed_grant(
            approval_id, session_id, deferred, decision, ttl_s
        )
        feedback_limit = 2000
        if review is not None:
            item = self.deferred_approvals.get(approval_id) if deferred else None
            call = (item.name, item.args) if item else self._approval_call.get(approval_id)
            if call is None:
                return False
            if not _s.plan_review.is_plan_tool(call[0]):
                raise ValueError("only a plan takes a review")
            original = str(call[1].get("plan") or "")
            if decision == "deny":
                # The typed reason is the review's note on the whole plan.
                said = _s.replace(review, note=review.note or feedback.strip()[:2000])
                feedback = _s.plan_review.changes_wanted(original, said) or feedback
                feedback_limit = _s.plan_review.PLAN_CHARS + 20_000
            else:
                approved = _s.plan_review.approved_plan(original, review)
                if approved != original:
                    edits = {**(edits or {}), "plan": approved}
        if deferred:
            return self._answer_deferred(approval_id, decision, edits)
        if self._approval_session.get(approval_id) != session_id:
            return False
        fut = self._approvals.get(approval_id)
        if fut is None or fut.done():
            return False
        if not self._validate_resolve_action(approval_id, decision, edits):
            return False
        if decision == "allow_always" and scope:
            self._approval_choice[approval_id] = (scope, breadth or "action", narrow)
        if decision == "deny" and feedback.strip():
            self._approval_feedback[approval_id] = feedback.strip()[:feedback_limit]
        fut.set_result(decision)
        return True

    def _apply_ask_edits(
        self,
        session_id: str,
        call_id: str,
        name: str,
        args: dict[str, Any],
        edits: dict[str, Any] | None,
        decision: str,
    ) -> tuple[str, dict[str, dict[str, str]]]:
        """Apply inline card edits and rewrite the action for ``save_draft``."""
        changed: dict[str, dict[str, str]] = {}
        if not edits and decision in ("allow", "allow_always"):
            if refusal := refusal_without_card(name, args):
                self._deny_feedback[(session_id, call_id)] = refusal
                return "deny", {}
        if edits and decision in ("allow", "allow_always", "save_draft"):
            from dodaios.agent_chat.approval_preview import EditRejected, apply_edits
            from dodaios.trust.hooks import before_execute as _gate

            try:
                new_args, changed = apply_edits(name, args, edits)
                gate = _gate(name, new_args)
            except EditRejected as exc:
                _s.log.info("agent chat: inline edit of %s rejected: %s", name, exc)
                self._deny_feedback[(session_id, call_id)] = f"The edit was rejected: {exc}."
                return "deny", {}
            if gate.blocked:
                self._deny_feedback[(session_id, call_id)] = (
                    f"The edited version was blocked: {gate.block_reason()}."
                )
                return "deny", {}
            if changed:
                # The runner that asked sends these very arguments on: the
                # edit is what runs (and the executor checks it again).
                args.clear()
                args.update(new_args)
        if decision == "save_draft":
            args["action"] = "create_draft"
        return decision, changed

    def _validate_resolve_action(
        self, approval_id: str, decision: str, edits: dict[str, Any] | None
    ) -> bool:
        """Validate ``save_draft`` and inline edits before settling the waiting future."""
        call = self._approval_call.get(approval_id)
        if decision == "save_draft":
            if call is None:
                return False
            from dodaios.agent_chat.approval_preview import build_preview

            preview = build_preview(call[0], call[1], recipients_known=lambda _r: True)
            if not ((preview or {}).get("draft") or {}).get("can_save_draft"):
                raise ValueError("save_draft is not supported for this action")
        if edits and decision in ("allow", "allow_always", "save_draft") and call is not None:
            from dodaios.agent_chat.approval_preview import EditRejected, apply_edits
            from dodaios.trust.hooks import before_execute

            try:
                new_args, _ = apply_edits(call[0], call[1], edits)
            except EditRejected as exc:
                raise ValueError(str(exc)) from exc
            gate = before_execute(call[0], new_args)
            if gate.blocked:
                raise ValueError(f"The edited version was blocked: {gate.block_reason()}.")
            self._approval_edits[approval_id] = dict(edits)
        return True

    def _answer_deferred(
        self, approval_id: str, decision: str, edits: dict[str, Any] | None
    ) -> bool:
        """The person answers a card that was set aside while they wrote on."""
        from dodaios.agent_chat.approval_preview import EditRejected, apply_edits, build_preview

        item = self.deferred_approvals.get(approval_id)
        if decision == "save_draft":
            preview = build_preview(item.name, item.args, recipients_known=lambda _r: True)
            if not ((preview or {}).get("draft") or {}).get("can_save_draft"):
                raise ValueError("save_draft is not supported for this action")
        new_args: dict[str, Any] = dict(item.args)
        changed: dict[str, dict[str, str]] = {}
        if edits and decision != "deny":
            try:
                new_args, changed = apply_edits(item.name, item.args, edits)
            except EditRejected as exc:
                raise ValueError(str(exc)) from exc
            from dodaios.trust.hooks import before_execute

            gate = before_execute(item.name, new_args)
            if gate.blocked:
                raise ValueError(f"The edited version was blocked: {gate.block_reason()}.")
        if decision == "save_draft":
            new_args["action"] = "create_draft"
            changed["_saved_as_draft"] = {"before": "send", "after": "draft"}
        return self.deferred_approvals.answer(approval_id, decision, changed, new_args)

    def defer_open_approvals(self, session_id: str) -> int:
        """Set aside every card this chat's running turn waits on (the person moved on)."""
        count = 0
        for approval_id, sid in list(self._approval_session.items()):
            fut = self._approvals.get(approval_id)
            if sid == session_id and fut is not None and not fut.done():
                fut.set_result("defer")
                count += 1
        return count

    def _approval_card(
        self, session_id: str, name: str, args: dict[str, Any], summary: str
    ) -> dict[str, Any]:
        """The card's display fields (approval_card.py); empty when unavailable."""
        from dodaios.agent_chat.approval_card import describe_call, rule_offer

        try:
            session = self.store.get_session(session_id)
            surface = session.surface if session is not None else ""
            agent_rule = None
            if surface == "society":
                from dodaios.society.approvals import card_rule
                from dodaios.society.roster import LEAD_AGENT_ID
                from dodaios.society.surface import agent_id_of

                agent_rule = card_rule(name, args or {})
            devin = self._answers_devin(session)
            rule = None if devin else rule_offer(surface, name, args or {}, agent_rule)
            cwd = str(session.cwd or "") if session is not None else ""
            card = describe_call(name, args, summary, cwd=cwd, rule=rule)
            return _as_shown_only(card) if devin else card
        except Exception:  # noqa: BLE001 — the card still asks with its name and summary
            _s.log.warning(
                "agent chat: approval card fields unavailable for %s", name, exc_info=True
            )
            return {}

    async def _rule_from_card(
        self,
        session: Any,
        approval_id: str,
        turn_id: str,
        name: str,
        args: dict[str, Any],
        kind: str,
        scope: str,
        breadth: str,
        narrow: str = "",
    ) -> dict[str, Any] | None:
        """Save the rule a card asked for and note it on the card; ``None`` if none fits.

        ``agent``: the society agent's own approval rules (persistent).
        ``chat``: this conversation stops asking for this tool until the app
        restarts (the Jarvis and society surfaces, whose tools ask through the
        approval bridge). Nothing else is ever widened from here.
        """
        from dodaios.agent_chat.approval_bridge import _bare
        from dodaios.trust.rules import rule_tool_key

        if kind == "always_allow" and (
            session.permission_mode == "always_ask"
            or await off_the_loop(args, lambda: _never_remembered(name, args or {}, session))
        ):
            return None
        rule: dict[str, Any] | None = None
        if narrow:
            rule = self._narrow_rule_from_card(session, name, args or {}, kind, scope, narrow)
        elif scope == "agent" and session.surface == "society":
            from dodaios.society.approvals import save_card_rule

            rule = await save_card_rule(
                session.session_id, name, args or {}, kind=kind, breadth=breadth
            )
        elif (
            scope == "chat" and kind == "always_allow" and session.surface in ("society", "jarvis")
        ):
            key = approval_key(name, args)
            self._always_allowed.setdefault(session.session_id, set()).add(rule_tool_key(key))
            rule = {"kind": kind, "pattern": _bare(key), "app": _named(name, args), "verb": ""}
        if rule is None:
            return None
        if scope == "chat" and kind == "always_allow":
            # A chat rule outlives the chat: it is the person's standing rule,
            # listed and revocable on the Trust page (dodaios/trust/rules.py).
            standing = self._persist_standing_rule(session, name, args or {}, rule)
            if standing is not None:
                rule["rule_id"] = standing["id"]
        await self._emit(
            session.session_id,
            _s.make_event(
                "notice",
                {
                    "kind": "approval_rule",
                    "turn_id": turn_id,
                    "approval_id": approval_id,
                    "rule_kind": rule["kind"],
                    "scope": scope,
                    "pattern": rule["pattern"],
                    "app": rule.get("app", ""),
                    "verb": rule.get("verb", ""),
                    "still_asks": bool(rule.get("still_asks")),
                    **({"rule_id": rule["rule_id"]} if rule.get("rule_id") else {}),
                    **(
                        {"narrow": rule["narrow"], "target": rule.get("target", "")}
                        if rule.get("narrow")
                        else {}
                    ),
                },
            ),
        )
        return rule

    # ------------------------------------------------------------ standing rules

    def _persist_standing_rule(
        self, session: Any, name: str, args: dict[str, Any], rule: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Write a chat rule into the person's standing rules; ``None`` if that failed."""
        from dodaios.agent_chat.approval_bridge import _bare
        from dodaios.agent_chat.approval_card import narrow_tool
        from dodaios.trust.rules import trust_rules

        try:
            narrow = str(rule.get("narrow") or "")
            if narrow:
                return trust_rules().add(
                    tool=narrow_tool(name),
                    kind=narrow,
                    target=str(rule["value"]),
                    label=str(rule.get("target") or rule["value"]),
                    app=str(rule.get("app") or ""),
                )
            key = approval_key(name, args)
            return trust_rules().add(
                tool=key,
                kind="tool",
                label=str(rule.get("app") or _bare(key)),
                app=str(rule.get("app") or ""),
            )
        except Exception:  # noqa: BLE001 — the chat still remembers for this run
            _s.log.warning(
                "agent chat: could not persist a standing rule for %s", name, exc_info=True
            )
            return None

    def _standing_rule_allows(self, session_id: str, name: str, args: dict[str, Any]) -> bool:
        """Whether one of the person's standing rules (Trust page) covers this call."""
        from dodaios.trust.rules import trust_rules

        session = self.store.get_session(session_id)
        cwd = str(session.cwd or "") if session is not None else ""
        try:
            key = approval_key(name, args)
            return trust_rules().allows(name, args or {}, cwd=cwd, kept_as=key) is not None
        except Exception:  # noqa: BLE001 — no match: the card asks as usual
            _s.log.warning("agent chat: standing rule check failed for %s", name, exc_info=True)
            return False

    def forget_standing_rule(self, rule: dict[str, Any]) -> None:
        """A rule revoked on the Trust page stops covering calls in every open chat."""
        tool = str(rule.get("tool") or "").lower()
        kind = str(rule.get("kind") or "")
        target = str(rule.get("target") or "")
        if not tool:
            return
        if kind == "tool":
            self._forget_tool(tool)
        elif kind in ("folder", "command"):
            for rules in self._narrow_rules.values():
                rules[:] = [
                    r
                    for r in rules
                    if not (
                        r.get("kind") == kind
                        and r.get("tool", "").lower() == tool
                        and r.get("value", "") == target
                    )
                ]

    def _forget_tool(self, tool: str) -> None:
        """Drop ``tool`` (lower case) from every memory of "Always allow" the chats keep."""
        from dodaios.trust.rules import rule_tool_key

        grants = list(self._bridge._grants.values()) if self._bridge is not None else []
        for names in (
            *self._always_allowed.values(),
            *self._tool_always.values(),
            *(grant.always_allowed for grant in grants),
        ):
            for name in [n for n in names if rule_tool_key(n).lower() == tool]:
                names.discard(name)
        for cli_rules in self._cli_rules.values():
            cli_rules[:] = [r for r in cli_rules if not _cli_rule_names(r, tool)]

    # ------------------------------------------------------------ undo

    def _on_undo_recorded(self, entry: dict[str, Any]) -> None:
        """The undo ledger kept an inverse: tell the chat it came from (a quiet notice)."""
        session_id = str(entry.get("session_id") or "")
        if not session_id or self.store.get_session(session_id) is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # recorded off the loop (a sync test): no chat to tell
            return
        task = loop.create_task(
            self._emit(
                session_id,
                _s.make_event(
                    "notice",
                    {
                        "kind": "undo_available",
                        "undo_id": entry.get("id"),
                        "tool": entry.get("tool"),
                        "text": entry.get("label") or "",
                        "expires_ms": entry.get("expires_ms"),
                        **({"turn_id": t} if (t := self._running_turn_id(session_id)) else {}),
                    },
                ),
            ),
            name=f"agent-chat-undo-notice-{session_id[:8]}",
        )
        self._question_tasks.add(task)
        task.add_done_callback(self._question_tasks.discard)

    def _narrow_rule_from_card(
        self,
        session: Any,
        name: str,
        args: dict[str, Any],
        kind: str,
        scope: str,
        narrow: str,
    ) -> dict[str, Any] | None:
        """Remember "only this folder" / "only this command" for this chat."""
        from dodaios.agent_chat.approval_card import (
            app_label,
            narrow_options,
            narrow_tool,
            source_of,
        )

        if kind != "always_allow" or scope != "chat":
            return None
        cwd = str(session.cwd or "")
        offered = narrow_options(source_of(name, args)["kind"], args, cwd)
        match = next((o for o in offered if o["kind"] == narrow), None)
        if match is None:
            return None
        # The same name narrow_matches compares against later.
        bare = narrow_tool(name)
        rules = self._narrow_rules.setdefault(session.session_id, [])
        entry = {"tool": bare, "kind": narrow, "value": match["value"]}
        if entry not in rules:
            rules.append(entry)
        return {
            "kind": kind,
            "pattern": f"{narrow}:{match['value']}",
            "app": app_label(bare),
            "verb": "",
            "narrow": narrow,
            "value": match["value"],
            "target": match["label"],
        }

    def _saved_rules_may_answer(self, session_id: str, name: str, args: dict[str, Any]) -> bool:
        """Whether a rule the person saved earlier may answer instead of a card.

        A hard limit (money, credentials, deleting for good, a new recipient)
        always asks, and so does every request Devin makes.
        """
        from dodaios.trust.hooks import before_execute

        if before_execute(name, args).needs_person:
            return False
        return not self._answers_devin(self.store.get_session(session_id))

    @staticmethod
    def _answers_devin(session: Any) -> bool:
        return getattr(session, "provider", "") in ("devin", "devin-cloud")

    def _refuse_unsendable_edits(self, session_id: str, edits: dict[str, Any] | None) -> None:
        """Devin only hears allow or refuse: an edit would never reach it."""
        if edits and self._answers_devin(self.store.get_session(session_id)):
            raise ValueError("Devin cannot take an edited request: approve it as shown or refuse.")

    def _narrow_allows(self, session_id: str, name: str, args: dict[str, Any]) -> bool:
        """Whether a narrow chat rule saved from an earlier card covers this call."""
        rules = self._narrow_rules.get(session_id)
        if not rules:
            return False
        from dodaios.agent_chat.approval_card import narrow_matches

        session = self.store.get_session(session_id)
        cwd = str(session.cwd or "") if session is not None else ""
        try:
            return any(narrow_matches(rule, name, args or {}, cwd) for rule in rules)
        except Exception:  # noqa: BLE001 — no match: the card asks as usual
            _s.log.warning("agent chat: narrow rule check failed for %s", name, exc_info=True)
            return False

    # -------------------------------------------------------- timed grants

    def _apply_timed_grant(
        self,
        approval_id: str,
        session_id: str,
        deferred: bool,
        decision: str,
        ttl_s: float,
    ) -> str:
        """Validate a timed "always" and record the grant; returns the decision.

        The grant, not a standing rule, answers the same tool until it expires:
        this card itself only runs once, so its decision becomes a plain allow.
        """
        if not ttl_s:
            return decision
        if decision != "allow_always":
            raise ValueError("a timed grant only rides on allow_always")
        if not 0 < ttl_s <= _TIMED_ALWAYS_MAX_S:
            raise ValueError(f"ttl_s must be between 1 and {int(_TIMED_ALWAYS_MAX_S)}")
        tool_name = self._timed_grant_tool(approval_id, session_id, deferred)
        if tool_name:
            self._grant_timed(session_id, tool_name, ttl_s)
            if not deferred:
                self._approval_timed[approval_id] = ttl_s
            return "allow"
        return decision

    def _rule_allows(self, session_id: str, name: str, args: dict[str, Any]) -> bool:
        """Any saved rule — narrow, standing or timed — that covers this call."""
        return (
            self._narrow_allows(session_id, name, args)
            or name in self._tool_always.get(session_id, ())
            or self._broad_rules_allow(session_id, name, args)
        )

    def _broad_rules_allow(self, session_id: str, name: str, args: dict[str, Any]) -> bool:
        """Standing and timed "always" rules that answer without a new card."""
        return self._timed_allows(session_id, name) or self._standing_rule_allows(
            session_id, name, args
        )

    def _timed_grant_tool(self, approval_id: str, session_id: str, deferred: bool) -> str:
        """The tool a timed grant covers, from the card's recorded call."""
        if deferred:
            item = self.deferred_approvals.get(approval_id)
            return str(getattr(item, "name", "") or "")
        call = self._approval_call.get(approval_id)
        return str(call[0]) if call else ""

    def _timed_allows(self, session_id: str, name: str) -> bool:
        """Whether a timed "allow always" still covers this tool in this chat."""
        rules = self._timed_always.get(session_id)
        if not rules:
            return False
        from dodaios.agent_chat.approval_bridge import _bare

        now = time.time()
        live = [r for r in rules if float(r.get("expires_at") or 0) > now]
        if len(live) != len(rules):
            rules[:] = live
        return any(str(r.get("tool") or "") == _bare(name) for r in live)

    def _grant_timed(self, session_id: str, name: str, ttl_s: float) -> None:
        """Remember "this tool, until the clock runs out" for one chat."""
        from dodaios.agent_chat.approval_bridge import _bare

        tool = _bare(name)
        rules = self._timed_always.setdefault(session_id, [])
        kept = [r for r in rules if str(r.get("tool") or "") != tool]
        if len(kept) != len(rules):
            rules[:] = kept
        rules.append({"tool": tool, "expires_at": time.time() + ttl_s})

    async def save_approval_rule(
        self,
        session_id: str,
        approval_id: str,
        *,
        kind: str,
        scope: str,
        breadth: str = "action",
        narrow: str = "",
    ) -> dict[str, Any]:
        """A rule from a card already answered (or expired): "Allow every
        time", "Check with me every time". Raises KeyError for an unknown
        card and LookupError when no rule fits that card in that scope."""
        if scope not in _s.RULE_SCOPES:
            raise ValueError(f"scope must be one of {_s.RULE_SCOPES}")
        if narrow and narrow not in _s.RULE_NARROWS:
            raise ValueError(f"narrow must be one of {_s.RULE_NARROWS}")
        session = self.store.get_session(session_id)
        if session is None:
            raise KeyError(session_id)
        asked: dict[str, Any] | None = None
        for event in await asyncio.to_thread(self.store.list_events, session_id):
            payload = event.get("payload") or {}
            if (
                event.get("kind") == "approval_required"
                and payload.get("approval_id") == approval_id
            ):
                asked = payload
        if asked is None:
            raise KeyError(approval_id)
        args: dict[str, Any] = asked["input"] if isinstance(asked.get("input"), dict) else {}
        rule = await self._rule_from_card(
            session,
            approval_id,
            str(asked.get("turn_id") or ""),
            str(asked.get("name") or ""),
            args,
            kind,
            scope,
            breadth,
            narrow,
        )
        if rule is None:
            raise LookupError("no rule fits this card")
        return rule

    async def close_stale_approval(self, session_id: str, approval_id: str) -> bool:
        """Close a card the transcript still shows open but nothing waits on.

        Its asker is gone — an app restart took the waiting call with it, or
        the CLI asked again under another card. Answering it can change
        nothing, so the card is closed for good instead of offering buttons
        that fail on every click and come back on every reload. Returns
        whether such a card was found.
        """
        if approval_id in self._approvals:
            return False
        turn_id = ""
        for event in await asyncio.to_thread(self.store.list_events, session_id):
            payload = event.get("payload") or {}
            if str(payload.get("approval_id") or "") != approval_id:
                continue
            if event.get("kind") == "approval_resolved":
                return False
            if event.get("kind") == "approval_required":
                turn_id = str(payload.get("turn_id") or "")
        if not turn_id:
            return False
        for key in [k for k, v in self._unanswered.items() if v == approval_id]:
            self._unanswered.pop(key, None)
        await self._emit(
            session_id,
            _s.make_event(
                "approval_resolved",
                {"turn_id": turn_id, "approval_id": approval_id, "decision": "expired"},
            ),
        )
        return True
