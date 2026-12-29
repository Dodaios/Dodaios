"""The unattended ask-queue (MASTERPLAN §2.9, agent-definition §3.4).

An action an agent may not run on its own — above its permission ceiling,
or matched by one of its ``require_approval`` rules — lands here as data.
The chat card, the world's gate, the Jarvis bar badge and voice are
projections of this table. Expiry NEVER drops work: an expired item flips
to ``blocked`` and re-surfaces on the next app focus or voice turn until a
person decides.

Rule evaluation (``decide``), in order: global blacklist (not here — the
ToolExecutor raises before anything), the agent's ``require_approval``
patterns (queue) unless the chat is in Bypass, its explicit approval mode, then
the legacy ``always_allow`` patterns and risk ceiling. Bypass asks nothing, the
agent's own ask-first rules included, and still blocks actions above an
inherited ceiling; Always ask queues even safe reads. Work of an event from outside
or of a chat that asks is asked about in Bypass too (``dodaios.safety.bypass``).
Patterns are capability ids (``plugin:gmail``), ``capability:verb``
(``plugin:gmail:send``) or ``capability:*``. A standing yes is read to the letter
(``matches``), an ask-first rule by what the call does (``must_ask``).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from dodaios.missions.ids import uuid7_str
from dodaios.safety.bypass import bypass_counts
from dodaios.safety.reversibility import unattended_origin

from .command_lines import action_words, command_words, runs
from .events import ApprovalState, MsgType, PermissionCeiling, SocietyEnvelope, now_ms
from .roster import AgentRecord
from .store import SocietyStore

log = logging.getLogger(__name__)

__all__ = [
    "RULE_BREADTHS",
    "RULE_KINDS",
    "VERB_KEYS",
    "Approval",
    "Approvals",
    "Verdict",
    "apply_rule",
    "card_rule",
    "covers_shell_lines",
    "decide",
    "matches",
    "must_ask",
    "rule_text",
    "save_card_rule",
]

DEFAULT_TTL_MS: Final[int] = 24 * 60 * 60 * 1000
#: The capability of a configuration proposal (``proposals.CAPABILITY_PREFIX``).
CONFIG_CAPABILITY_PREFIX: Final[str] = "core:config:"
_TIER_RANK: Final[dict[str, int]] = {"safe": 0, "monitor": 1, "ask": 2, "block": 3}


class Verdict(StrEnum):
    RUN = "run"
    QUEUE = "queue"
    BLOCK = "block"


def matches(pattern: str, capability_id: str, verb: str = "") -> bool:
    """``plugin:gmail`` matches the capability; ``plugin:gmail:send`` one verb;
    ``plugin:gmail:*`` every verb; ``plugin:*`` every plugin. Case never counts."""
    pattern, capability_id = pattern.strip().lower(), capability_id.lower()
    if not pattern:
        return False
    if pattern == capability_id:
        return True
    if pattern.endswith(":*"):
        prefix = pattern[:-2]
        return capability_id == prefix or capability_id.startswith(prefix + ":")
    if verb and pattern == f"{capability_id}:{verb.lower()}":
        return True
    return False


#: The agent's own shell, whose lines are also read as the app command lines they run.
SHELL_CAPABILITY: Final[str] = "plugin:society_shell"
#: Argument keys that name WHAT a mixed-action tool does (``gmail: send``).
VERB_KEYS: Final[tuple[str, ...]] = ("action", "operation", "method", "command", "mode")
#: What else the apps and command lines call a rule's verb.
_SAME_VERB: Final[dict[str, frozenset[str]]] = {
    "send": frozenset({"reply", "forward", "post"}),
    "create": frozenset({"new", "add", "insert", "quickadd", "import", "post"}),
    "update": frozenset({"edit", "patch", "move", "modify", "put"}),
    "delete": frozenset({"remove", "rm", "clear"}),
    "deploy": frozenset({"redeploy", "promote"}),
}


def _asks_first(pattern: str, capability_id: str, action: str) -> bool:
    """Whether an ask-first rule covers a call that does ``action``.

    ``plugin:gmail:send`` covers the tool's own ``send_message`` and the command line of
    the same service (``gws gmail users messages send``), ``cli:gh:merge`` the command
    ``gh pr merge 12`` and the GitHub server's ``merge_pull_request``.
    """
    from dodaios.clis.capability_provider import PLUGIN_CLI_OVERLAP

    if matches(pattern, capability_id, action):
        return True
    kind, _, rest = pattern.strip().lower().partition(":")
    app, _, verb = rest.partition(":")
    call_kind, _, target = capability_id.partition(":")
    service, _, tool = target.partition("/")
    service = service.lower()
    if "core" in (kind, call_kind) or not app or "/" in app:
        return False
    if service not in (app, PLUGIN_CLI_OVERLAP.get(app)) and (
        kind != "cli" or PLUGIN_CLI_OVERLAP.get(service) != app
    ):
        return False
    words = (
        command_words(action) if call_kind == "cli"
        else {*action_words(action), *action_words(tool)}
    )
    if service != app and list(PLUGIN_CLI_OVERLAP.values()).count(service) > 1:
        # One command line for several apps: the command names the app it means.
        if app.rsplit("_", 1)[-1] not in words:
            return False
    if verb in ("", "*"):
        return True
    if "*" in words:
        return True
    # Another vehicle has its own names for the object, so there only the verb counts.
    wanted = action_words(verb)[: None if service == app else 1]
    if app in ("gh", "github") and "add" not in wanted:
        words = words - {"add"}  # ``add_label`` and ``add_issue_comment`` create no issue
    return bool(wanted) and all(
        word in words or not words.isdisjoint(_SAME_VERB.get(word, ())) for word in wanted
    )


def must_ask(rules: Iterable[str], capability_id: str, args: Mapping[str, Any]) -> bool:
    """Whether one of the agent's ask-first ``rules`` covers a call with ``args``.

    Every argument that can name the action counts, so an unused ``action="list"`` hides
    nothing. A shell line is also judged as the app command lines it runs.
    """
    rules = list(rules)
    values = [v for key in VERB_KEYS if isinstance(v := args.get(key), str) and v.strip()]
    actions = [(capability_id, value.strip()) for value in values] or [(capability_id, "")]
    if capability_id == SHELL_CAPABILITY:
        actions += [
            (f"cli:{name}", run)
            for name in _programs(rules) for value in values for run in runs(value, name)
        ]
    return any(_asks_first(rule, *action) for rule in rules for action in actions)


def _programs(rules: Iterable[str]) -> set[str]:
    """The programs whose command lines the ask-first ``rules`` are about."""
    from dodaios.clis.capability_provider import PLUGIN_CLI_OVERLAP

    rows = [rule.strip().lower().split(":") for rule in rules]
    return {
        app if kind == "cli" else PLUGIN_CLI_OVERLAP.get(app, "")
        for kind, app, *_ in (row for row in rows if len(row) > 1)
    } - {"", "*"}


def covers_shell_lines(rules: Iterable[str]) -> bool:
    """Whether an ask-first rule can cover a shell line, so only a shell that reads the
    rules (``society_shell``) may run one."""
    rules = list(rules)
    return bool(_programs(rules)) or any(
        matches(rule, shell) for rule in rules for shell in (SHELL_CAPABILITY, "core:shell")
    )


def _in_bypass(tool_tier: str, *, answers: bool, above: bool) -> Verdict:
    """Bypass removes prompts, not an inherited risk ceiling: ``above`` it an action is denied
    instead of being silently escalated. For work it does not answer for (``answers``) it is
    judged as in Ask; in a run nobody watches the executor asks for whatever changes something,
    so there only what asks by its tier is held here."""
    if above:
        return Verdict.BLOCK
    looks = tool_tier == "safe" or (tool_tier != "ask" and bool(unattended_origin(None)))
    return Verdict.RUN if answers or looks else Verdict.QUEUE


def decide(
    agent: AgentRecord,
    capability_id: str,
    tool_tier: str,
    *,
    verb: str = "",
    approval_mode: str | None = None,
    args: Mapping[str, Any] | None = None,
) -> Verdict:
    """What happens to one intended action under the bound chat's mode.

    ``verb`` is the action the tool reads, ``args`` the whole call when there is one.
    """
    if tool_tier == "block":
        return Verdict.BLOCK
    rules = agent.approval_rules
    mode = (
        approval_mode
        if approval_mode is not None
        else str(agent.approval_mode) if agent.approval_mode is not None else ""
    )
    answers = mode == "bypass" and bypass_counts()
    if not answers and must_ask(
        rules.get("require_approval", []), capability_id, {"action": verb} if args is None else args
    ):
        return Verdict.QUEUE
    if mode == "always_ask":
        return Verdict.QUEUE
    if any(matches(p, capability_id, verb) for p in rules.get("always_allow", [])):
        # The person's explicit standing yes can authorize this action up to
        # the ask tier. Always ask above intentionally ignores standing yes.
        return Verdict.RUN if _TIER_RANK.get(tool_tier, 1) <= 2 else Verdict.QUEUE
    ceiling = _TIER_RANK[str(agent.permission_ceiling)]
    tier = _TIER_RANK.get(tool_tier, 1)
    if mode == "bypass":
        return _in_bypass(tool_tier, answers=answers, above=tier > ceiling)
    if mode == "ask":
        return Verdict.RUN if tool_tier == "safe" else Verdict.QUEUE
    if tier <= ceiling and tool_tier != str(PermissionCeiling.ASK):
        return Verdict.RUN
    return Verdict.QUEUE


@dataclass(slots=True)
class Approval:
    id: str
    agent_id: str
    trace_id: str
    capability: str
    action: dict[str, Any]
    summary: str
    state: ApprovalState
    created_ms: int
    expires_ms: int
    resolved_ms: int | None
    note: str

    def to_dict(self) -> dict[str, Any]:
        """The row as a client reads it: the exact call of a parked one with its secrets masked."""
        from dodaios.agent_chat.approval_card import mask_secrets

        call = self.action.get("call")
        return {
            "id": self.id,
            "agent_id": self.agent_id,
            "trace_id": self.trace_id,
            "capability": self.capability,
            "action": {**self.action, "call": mask_secrets(call)} if call else self.action,
            "summary": self.summary,
            "state": str(self.state),
            "created_ms": self.created_ms,
            "expires_ms": self.expires_ms,
            "resolved_ms": self.resolved_ms,
            "note": self.note,
        }

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Approval:
        try:
            action = json.loads(row.get("action_json") or "{}")
        except ValueError:
            action = {}
        return cls(
            id=str(row["id"]),
            agent_id=str(row["agent_id"]),
            trace_id=str(row.get("trace_id") or ""),
            capability=str(row.get("capability") or ""),
            action=action if isinstance(action, dict) else {},
            summary=str(row.get("summary") or ""),
            state=ApprovalState(str(row.get("state") or "pending")),
            created_ms=int(row.get("created_ms") or 0),
            expires_ms=int(row.get("expires_ms") or 0),
            resolved_ms=row.get("resolved_ms"),
            note=str(row.get("note") or ""),
        )


class Approvals:
    def __init__(
        self,
        store: SocietyStore,
        *,
        ttl_ms: int = DEFAULT_TTL_MS,
        on_parked_answer: Callable[[Approval], Any] | None = None,
    ) -> None:
        self._store = store
        self._ttl = ttl_ms
        self._on_parked_answer = on_parked_answer

    async def enqueue(
        self,
        *,
        agent_id: str,
        trace_id: str,
        capability: str,
        action: dict[str, Any],
        summary: str,
        call: dict[str, Any] | None = None,
    ) -> Approval:
        """``call``: the exact call a yes runs (``parked_calls``). It is never taken from
        ``action``, which can come from outside with a summary that says something else. It is
        kept until the person answers, also past the expiry: the item still waits then."""
        action = {key: value for key, value in action.items() if key != "call"}
        if call is not None:
            action["call"] = call
        now = now_ms()
        approval_id = uuid7_str()
        await self._store.insert_approval(
            {
                "id": approval_id,
                "agent_id": agent_id,
                "trace_id": trace_id,
                "capability": capability,
                "action_json": json.dumps(action, ensure_ascii=False),
                "summary": summary[:500],
                "state": str(ApprovalState.PENDING),
                "created_ms": now,
                "expires_ms": now + self._ttl,
                "resolved_ms": None,
                "note": "",
            }
        )
        await self._store.append_and_publish(
            SocietyEnvelope(
                msg_type=MsgType.HOLD,
                from_agent=agent_id,
                to_agent="user",
                trace_id=trace_id,
                payload={
                    "approval_id": approval_id,
                    "capability": capability,
                    "text": summary[:500],
                },
            )
        )
        got = await self.get(approval_id)
        assert got is not None
        return got

    async def get(self, approval_id: str) -> Approval | None:
        row = await self._store.get_approval_row(approval_id)
        return Approval.from_row(row) if row else None

    async def items(
        self, *, state: ApprovalState | None = None, agent_id: str | None = None
    ) -> list[Approval]:
        rows = await self._store.list_approval_rows(
            state=str(state) if state else None, agent_id=agent_id
        )
        return [Approval.from_row(r) for r in rows]

    async def pending(self) -> list[Approval]:
        """Everything a person still has to decide — pending AND blocked."""
        pending = await self.items(state=ApprovalState.PENDING)
        blocked = await self.items(state=ApprovalState.BLOCKED)
        return sorted(pending + blocked, key=lambda a: a.created_ms)

    async def resolve(self, approval_id: str, *, approve: bool, note: str = "") -> Approval:
        current = await self.get(approval_id)
        if current is None:
            raise KeyError(approval_id)
        if current.state in (ApprovalState.APPROVED, ApprovalState.DENIED):
            return current
        state = ApprovalState.APPROVED if approve else ApprovalState.DENIED
        fields = {"state": str(state), "resolved_ms": now_ms(), "note": note[:500]}
        call = current.action.get("call")
        if call:  # it was kept for this answer alone, a whole mail or command: the row drops it
            rest = {key: value for key, value in current.action.items() if key != "call"}
            fields["action_json"] = json.dumps(rest, ensure_ascii=False)
        if not await self._store.update_approval(
            approval_id,
            fields,
            still=(ApprovalState.PENDING, ApprovalState.BLOCKED),
        ):
            # Somebody else answered in the meantime: that answer stands, and counts once.
            return await self.get(approval_id) or current
        await self._store.append_and_publish(
            SocietyEnvelope(
                msg_type=MsgType.RELEASE if approve else MsgType.VETO,
                from_agent="user",
                # Inline workers already await this row. A RELEASE addressed to
                # the agent would enqueue an extra chat turn and repeat the task.
                # A configuration proposal is applied by the app itself; the
                # agent reads the outcome on its next turn (``proposals.
                # decision_context``) instead of being woken by a fake message.
                # A parked call is run by the app (``parked_calls.answered``).
                to_agent=(
                    "user"
                    if current.action.get("resume_in_place")
                    or call
                    or current.capability.startswith(CONFIG_CAPABILITY_PREFIX)
                    else current.agent_id
                ),
                trace_id=current.trace_id,
                payload={
                    "approval_id": approval_id,
                    "capability": current.capability,
                    "agent_id": current.agent_id,
                    "approved": approve,
                    # The one who asked reads this without the queue in sight.
                    "text": note or f"{'approved' if approve else 'denied'}: {current.summary}",
                    **({"reason": "blocked_by_policy"} if not approve else {}),
                },
            )
        )
        got = await self.get(approval_id)
        assert got is not None
        if call and self._on_parked_answer is not None:
            got.action["call"] = call  # the run a yes starts takes it from here
            self._on_parked_answer(got)
        return got

    async def wait_decision(
        self, approval_id: str, *, timeout_s: float = 600.0, poll_s: float = 0.5
    ) -> str:
        """Wait for the person's answer to one item: ``approved``, ``declined`` or ``timeout``.

        For a caller that holds its work in place until the card is answered.
        A wait that runs out closes the item, so no card stays open for a call
        that has already returned; the caller says what is still wanted.
        """
        import asyncio

        try:
            async with asyncio.timeout(timeout_s):
                while True:
                    row = await self.get(approval_id)
                    if row is None:
                        return "declined"
                    if row.state is ApprovalState.APPROVED:
                        return "approved"
                    if row.state in (ApprovalState.DENIED, ApprovalState.BLOCKED):
                        return "declined"
                    await asyncio.sleep(poll_s)
        except TimeoutError:
            log.info(
                "approvals: nobody answered %s within %.0f s; the item is closed", approval_id,
                timeout_s,
            )
            row = await self.get(approval_id)
            if row is not None and row.state is ApprovalState.PENDING:
                await self.resolve(approval_id, approve=False, note="No answer in time")
            return "timeout"

    async def expire_due(self, *, now: int | None = None) -> int:
        """Pending items past their expiry become ``blocked`` — parked, never
        dropped. Returns how many flipped."""
        now = now if now is not None else now_ms()
        flipped = 0
        for item in await self.items(state=ApprovalState.PENDING):
            if item.expires_ms <= now:
                flipped += await self._store.update_approval(
                    item.id, {"state": str(ApprovalState.BLOCKED)}, still=(ApprovalState.PENDING,)
                )
        return flipped

    async def resurface(self) -> list[Approval]:
        """On app focus / a voice turn: blocked items become pending again with
        a fresh expiry, so the person is asked once more."""
        revived: list[Approval] = []
        for item in await self.items(state=ApprovalState.BLOCKED):
            await self._store.update_approval(
                item.id, {"state": str(ApprovalState.PENDING), "expires_ms": now_ms() + self._ttl},
                still=(ApprovalState.BLOCKED,),
            )
            got = await self.get(item.id)
            if got is not None:
                revived.append(got)
        return revived


# ------------------------------------------------------------ rules from the card
#
# The chat's approval card can turn one answer into a standing rule on the
# agent's own ``approval_rules`` (``always_allow`` / ``require_approval``). The
# patterns stay the source of truth: a rule's readable text is derived from its
# pattern for display, never stored. Nothing below changes ``decide()``.

#: The two lists a card may write to.
RULE_KINDS: Final[tuple[str, ...]] = ("always_allow", "require_approval")
#: ``action``: only this verb of the app (``plugin:gmail:send``); ``app``: every
#: action of the app (``plugin:gmail``).
RULE_BREADTHS: Final[tuple[str, ...]] = ("action", "app")


def card_rule(
    tool_name: str, args: dict[str, Any], *, lead: bool = False
) -> dict[str, str] | None:
    """The rule an approval card for this call can save on the agent, if any.

    Only a tool the agent's own rules govern qualifies: one of the capability
    catalog's rows, reached bare or through this app's MCP server. A runtime's
    or another server's own tool (Claude's ``Bash``, an ACP terminal) answers
    ``None``; its "always" stays the runtime's business. ``lead``: the card is in one of
    the lead's own runs, which keep tools that are in no agent's catalog.
    """
    from dodaios.agent_chat.approval_card import action_verb, app_label
    from dodaios.core.mcp_names import own_cli_tool

    from .capabilities import LEAD_ONLY, capability_id_for_tool
    from .runtime import current_runtime

    if tool_name.startswith("mcp__") and own_cli_tool(tool_name) is None:
        return None
    bare = own_cli_tool(tool_name) or tool_name
    capability = capability_id_for_tool(bare, lead=lead)
    rt = current_runtime()
    if capability is None or rt is None:
        return None
    try:
        rows = rt.catalog()
    except Exception:  # noqa: BLE001 — no catalog, no rule offer; the card still asks
        log.warning("approval card: capability catalog unavailable", exc_info=True)
        return None
    row = next((r for r in rows if r.id == capability), None)
    if row is None and not (lead and bare in LEAD_ONLY):
        return None
    verb = action_verb(args)
    return {
        "capability": capability,
        "app": app_label((row.label if row else "") or bare),
        "verb": verb,
        "pattern": f"{capability}:{verb}" if verb else capability,
        "broad": capability,
    }


def rule_text(kind: str, app: str, verb: str = "") -> str:
    """A rule as a sentence, for logs and notices (the card localizes its own)."""
    what = f"{verb} with {app}" if verb else app
    if kind == "require_approval":
        return f"Ask first before {what}"
    return f"Always allow {what}"


def apply_rule(rules: dict[str, list[str]], kind: str, pattern: str) -> dict[str, list[str]]:
    """``rules`` with ``pattern`` added to ``kind`` and taken out of the other list.

    A person who says "always allow" for exactly this pattern withdraws the
    same "ask first", and the other way round. A broader opposite pattern is
    left alone: :func:`decide` still reads ``require_approval`` first.
    """
    if kind not in RULE_KINDS:
        raise ValueError(f"kind must be one of {RULE_KINDS}")
    other = "require_approval" if kind == "always_allow" else "always_allow"
    out = {
        "require_approval": list(rules.get("require_approval", [])),
        "always_allow": list(rules.get("always_allow", [])),
    }
    if pattern not in out[kind]:
        out[kind] = sorted([*out[kind], pattern])
    out[other] = [p for p in out[other] if p != pattern]
    return out


async def save_card_rule(
    session_id: str, tool_name: str, args: dict[str, Any], *, kind: str, breadth: str = "action"
) -> dict[str, Any] | None:
    """Write a rule from the approval card onto the society agent of ``session_id``.

    Returns ``{kind, pattern, app, verb, text, still_asks}`` or ``None`` when no
    rule fits (not a society chat, not an agent's own tool). ``still_asks`` is
    true when a broader ``require_approval`` keeps asking anyway.
    """
    from .roster import LEAD_AGENT_ID
    from .runtime import current_runtime
    from .surface import agent_id_of

    if kind not in RULE_KINDS or breadth not in RULE_BREADTHS:
        raise ValueError("unknown rule kind or breadth")
    rt = current_runtime()
    agent_id = agent_id_of(session_id)
    offer = card_rule(tool_name, args, lead=agent_id == LEAD_AGENT_ID)
    if rt is None or agent_id is None or offer is None:
        return None
    agent = await rt.roster.get(agent_id)
    if agent is None:
        return None
    pattern = offer["broad"] if breadth == "app" else offer["pattern"]
    verb = "" if breadth == "app" else offer["verb"]
    rules = apply_rule(agent.approval_rules, kind, pattern)
    if rules != agent.approval_rules:
        updated = await rt.roster.update(agent.agent_id, {"approval_rules": rules})
        rt.cache_agent(updated)
    still_asks = kind == "always_allow" and must_ask(
        rules["require_approval"], offer["capability"], args
    )
    return {
        "kind": kind,
        "pattern": pattern,
        "app": offer["app"],
        "verb": verb,
        "text": rule_text(kind, offer["app"], verb),
        "still_asks": still_asks,
    }
