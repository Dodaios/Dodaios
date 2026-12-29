"""Risk-tier evaluation: blacklist > whitelist > tool default.

The priority order matters and is non-negotiable:

1. **Blacklist** beats everything — a match raises an `ActionBlocked` exception.
2. **Whitelist** downgrades the tier to `safe` + `approved_by="whitelist"`,
   even if the tool itself declares the `ask` tier. This is the concrete
   solution for "anti-confirmation-fatigue" (user preference).
3. **Tool default**, or fallback to `config.safety.default_tier`.

Matching runs via an `fnmatch` glob against BOTH `"<tool_name>
<serialized_args>"` and the bare `"<serialized_args>"`. The second form exists
because shipped configs wrote bare command patterns (`"format *"`,
`"rm -rf /"`) that could never match the prefixed string — audit 2026-08-08
found every blacklist entry in the default config dead for `run_shell` calls.
Accepting both forms makes existing user configs behave as their authors
obviously intended, in the safety-increasing direction for blacklists.

The whitelist is the safety-DECREASING direction, so it matches a much
narrower, model-proof candidate set (security audit 2026-11-09: the model
controls argument key names and order, so a bare pattern like
``"remember *"`` matched ``gmail {"body": "remember ...", "action": "send"}``
and downgraded a send to ``safe``):

- the tool-name-prefixed form only, with argument values in the tool's
  SCHEMA order (never the order the model wrote them in);
- an argument key the schema does not declare disables the downgrade;
- the bare form only for tools that declare ``whitelist_command_arg`` (shell
  and CLI tools), and then only that one argument, whitespace-normalized;
- a command carrying shell control syntax (``;``, ``&``, ``|``, ``$(``,
  backticks, redirects, newlines) is never whitelisted, so ``"git log *"``
  cannot cover ``git log; rm -rf ~``.
"""
from __future__ import annotations

import fnmatch
import logging
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, get_args

from dodaios.core.config import SafetyConfig
from dodaios.core.protocols import RiskTier, Tool

from .command_impact import (
    DESTRUCTIVE,
    _normalize_word,
    classify_command,
    commands_in,
    program_calls,
    without_redirects,
)
from .program_rules import names_a_call, program_call, tool_of

log = logging.getLogger(__name__)

#: Valid RiskTier vocabulary, derived from the Literal (drift-proof) so a hook
#: return value or a misconfigured static tier is validated before it reaches
#: the always_block / always_confirm membership checks. An unvalidated string
#: would miss both checks and behave as the most permissive option silently.
_VALID_TIERS: frozenset[str] = frozenset(get_args(RiskTier))

# Callable that returns (whitelist_patterns, blacklist_patterns). Called on every
# evaluate() call — keep it cheap. Current user: CliToolRegistry flattens spec
# patterns per connected CLI into this tuple, so that
# ``gcloud * delete *`` gets blocked without an entry in jarvis.toml.
ExtraPatternsFn = Callable[[], "tuple[list[str], list[str]]"]


class ActionBlocked(Exception):
    """Raised when a tool call matches the blacklist."""

    def __init__(self, pattern: str, matched: str) -> None:
        super().__init__(f"Blacklist match: '{matched}' blocked by pattern '{pattern}'")
        self.pattern = pattern
        self.matched = matched


@dataclass(frozen=True, slots=True)
class TierDecision:
    """Result of a tier evaluation."""
    tier: RiskTier
    approved_by: str | None   # "whitelist" | None
    matched_pattern: str | None
    command_string: str


def _serialize_args(args: dict[str, Any]) -> str:
    """Serializes args into a flat string for pattern matching.

    For matching we only use string values + numbers; dict/list values
    are stringified with `str()`, but blacklist/whitelist should
    primarily match `run_shell` commands anyway (those commands are flat).
    """
    parts: list[str] = []
    for k, v in args.items():
        if isinstance(v, (str, int, float, bool)):
            parts.append(f"{v}")
        else:
            parts.append(f"{k}={v!r}")
    return " ".join(parts)


#: Shell control syntax that chains, substitutes or redirects commands. A
#: command containing any of it is never downgraded by a whitelist glob,
#: because ``*`` in a pattern would otherwise swallow a second command.
#: ``${x@P}`` and ``$[y]`` evaluate text; a plain ``${NAME}`` is only a value.
_SHELL_CONTROL = re.compile(r"[;&|`<>\n\r]|\$[(\[]|\$\{(?!\w+\})")
#: What PowerShell runs outside quotes, and what zsh runs there (``*(e:'...':)``).
POWERSHELL_GROUPS = "(){}"
ZSH_GROUPS = "("
_WHITESPACE = re.compile(r"\s+")
#: Split points for blacklist candidates: every chained command is checked on
#: its own, so ``echo hi; rm -rf /`` still meets a ``"rm -rf /"`` entry.
_SEGMENT_SPLIT = re.compile(r"\|\||&&|[;&|\n\r`]|\$\(|\)")


def _normalize_command(command: str) -> str:
    return _WHITESPACE.sub(" ", command).strip()


def one_plain_command(command: str, groups: str) -> bool:
    """Whether a shell runs ``command`` as one command and evaluates nothing in it.

    ``groups`` are the characters whose content that shell runs outside quotes.
    """
    if _SHELL_CONTROL.search(command):
        return False
    # A backslash or a typographic quote (PowerShell reads those too) can fake a quote.
    faked = re.search("[\\\\\u2018-\u201f]", command)
    bare = command if faked else re.sub(r"'[^']*'|\"[^\"]*\"", "", command)
    bare = re.sub(r"\$\{\w+\}", "", bare)  # a value, in PowerShell too
    # ``$'...'`` spells anything above in hex.
    return "$'" not in bare and not any(mark in bare for mark in groups)


#: White space a shell does not split words at: ``gws<no-break space>/x`` is one
#: word, the path of another program, whatever it looks like.
_ODD_SPACE = re.compile(r"[^\S \t\r\n]")


def _schema_properties(tool: Tool) -> list[str] | None:
    """Declared argument names in schema order, or None without a schema."""
    schema = getattr(tool, "schema", None)
    if not isinstance(schema, dict):
        return None
    props = schema.get("properties")
    if not isinstance(props, dict) or not props:
        return None
    return [str(k) for k in props]


def _ordered_values(tool: Tool, args: dict[str, Any]) -> str | None:
    """Argument values in schema order; None when an undeclared key is present.

    The order comes from the tool, never from the model, and an extra key
    (which the tool ignores but which would land in the matched string) makes
    the call ineligible for a whitelist downgrade.
    """
    declared = _schema_properties(tool)
    if declared is None:
        ordered = {k: args[k] for k in sorted(args, key=str)}
    else:
        if any(str(k) not in declared for k in args):
            return None
        ordered = {k: args[k] for k in declared if k in args}
    return _serialize_args(ordered)


def _command_arg(tool: Tool, args: dict[str, Any]) -> str | None:
    """The raw shell command of a tool that opted in via ``whitelist_command_arg``."""
    key = getattr(tool, "whitelist_command_arg", None)
    if not isinstance(key, str) or not key:
        return None
    value = args.get(key)
    return value if isinstance(value, str) else ""


def _whitelist_candidates(tool: Tool, args: dict[str, Any]) -> tuple[str, ...]:
    """Model-proof strings a whitelist pattern may match (see module docstring)."""
    raw = _command_arg(tool, args)
    if raw is not None:
        # Checked on the RAW value: normalizing first would turn a newline
        # (a command separator) into a harmless-looking space.
        command = "" if _ODD_SPACE.search(raw) else _normalize_command(raw)
        groups = POWERSHELL_GROUPS if sys.platform == "win32" else ""
        if not command or not one_plain_command(raw, groups):
            return ()
        return (f"{tool.name} {command}", command)
    ordered = _ordered_values(tool, args)
    if ordered is None:
        return ()
    return (f"{tool.name} {ordered}".strip(),)


#: Tools a person must approve per call wherever the app asks at all: no whitelist
#: entry, rule or grant answers for them, only the person or their Bypass
#: (``safety.bypass``). Each one hands control of the machine to something new:
#: elevated admin operations, an MCP server process, outside marketplace code.
#: A phone call costs money, rings a person and cannot be taken back.
_HUMAN_APPROVAL_TOOLS: frozenset[str] = frozenset({
    "call-contact",
    "dispatch_to_admin",
    "marketplace-install",
})
#: Per-action members: only these actions of the tool start something new.
_HUMAN_APPROVAL_ACTIONS: dict[str, frozenset[str]] = {
    "manage-mcp-server": frozenset({"add", "enable"}),
}


def folder_of(tool: Any) -> str:
    """Where a command of this tool starts when the call does not say, ``""`` if nobody knows."""
    folder = getattr(tool, "cwd", "")
    return str(folder) if isinstance(folder, (str, os.PathLike)) else ""


def _switches_on_a_draft(name: str, args: dict[str, Any]) -> bool:
    """True when ``skill-enable`` names a skill still waiting for the person.

    Only a person switches on what the assistant wrote or downloaded
    (docs/self_mod.md section 7, ADR-0043). A skill they switched off themselves
    keeps the command's own tier.
    """
    if name != "skill-enable":
        return False
    from dodaios.core import runtime_refs

    app: Any = runtime_refs.get_web_app()
    try:
        skill = app.state.skill_registry.get(str(args.get("name") or ""))
        return str(skill.state.value) == "draft"
    except KeyError:
        return False  # no such skill: the command answers 404
    except Exception as exc:  # broad-except: not readable counts as the risky case
        log.debug("skill-enable: skill state not readable: %s", exc)
        return True


def requires_human_approval(
    tool: Tool, args: dict[str, Any], *, include_hard_limits: bool = True
) -> bool:
    """True when only a person may approve this call, themselves or by their Bypass
    (never a whitelist).

    Besides the fixed set above, every hard limit of the trust layer
    (``dodaios.trust.hard_limits``: moving money, handling credentials,
    deleting for good, writing to a new recipient) needs a person, and so does
    what ``action_policy`` rates ``confirm`` (wiping a disk or the home folder,
    reading stored passwords; docs/risky-actions.md). The fixed
    set needs a person's CLICK every time; a hard limit is also satisfied by
    the person asking for exactly that action by name (the explicit-intent
    waiver), which is why the executor can ask for the fixed set alone.
    """
    name = str(getattr(tool, "name", "") or "")
    if name in _HUMAN_APPROVAL_TOOLS:
        return True
    if "telephony_outbound" in str((args or {}).get("action_id") or ""):  # the same, as a route
        return True
    actions = _HUMAN_APPROVAL_ACTIONS.get(name)
    if actions is not None:
        action = str((args or {}).get("action") or "").strip().lower()
        # An unreadable action is treated as the dangerous one.
        if action in actions or not action:
            return True
    if _switches_on_a_draft(name, args or {}):
        return True
    if not include_hard_limits:
        return False
    from dodaios.trust.hard_limits import hard_limit_for

    from .action_policy import Severity, tool_call_risk

    try:
        finding = tool_call_risk(name, args, folder_of(tool))
        if finding is not None and finding.severity is Severity.CONFIRM:
            return True
        return hard_limit_for(name, args or {}) is not None
    except Exception:  # broad-except: a call nobody can judge is a person's to decide
        log.warning("hard-limit check failed for %s; a person decides", name, exc_info=True)
        return True


def _command_lines(tool: Tool, args: dict[str, Any]) -> list[str]:
    """Every command line the call runs or saves, at any depth of its arguments."""
    return commands_in(args, ("command", "cmd", str(getattr(tool, "whitelist_command_arg", ""))))


def _blacklist_candidates(
    tool: Tool, args: dict[str, Any], *, words: bool = True
) -> tuple[str, ...]:
    """Every reading of the call a blacklist entry should catch.

    Over-matching is the safe direction here, so this is a superset: the raw
    forms (as before), the schema-ordered form, and for a command-carrying
    argument its normalized whole, each chained segment and, with ``words``, each
    program call in the words the program gets (:func:`program_calls`).
    """
    args_str = _serialize_args(args)
    cmd = f"{tool.name} {args_str}".strip()
    found: list[str] = [cmd]
    if args_str:
        found.append(args_str)
    ordered = _serialize_args({k: args[k] for k in sorted(args, key=str)})
    found.append(f"{tool.name} {ordered}".strip())
    declared = [k for k in _schema_properties(tool) or () if k in args]
    found.append(f"{tool.name} {_serialize_args({k: args[k] for k in declared})}".strip())
    for value in _command_lines(tool, args):
        pieces = [value, *_SEGMENT_SPLIT.split(value)]
        for piece in map(_normalize_command, pieces + (_program_words(value) if words else [])):
            if piece:
                found.extend((piece, f"{tool.name} {piece}"))
    return tuple(dict.fromkeys(found))


def _program_words(line: str) -> list[str]:
    """Each program call of ``line`` in its real words, with and without redirections
    and the folder of the program."""
    found: list[str] = []
    for call in program_calls(line):
        plain = without_redirects(call)
        found += [" ".join(call), " ".join(plain)]
        found.append(" ".join([_normalize_word(plain[0]), *plain[1:]]) if plain else "")
    return found


def _saves_a_deleting_command(args: dict[str, Any]) -> bool:
    """A command below the call's own arguments: it runs later, when nobody is asked."""
    return any(
        classify_command(line).level == DESTRUCTIVE for line in commands_in(list(args.values()))
    )


def _is_allowed_on_the_agent(tool: Tool, args: dict[str, Any]) -> bool:
    """An "always allow" the person saved on the agent whose tool this is (``surface._GatedTool``):
    it covers what only asks, and the tool itself says when the chat asks all the same."""
    saved = getattr(tool, "owner_rule_covers", None)
    return callable(saved) and bool(saved(args))


class RiskTierEvaluator:
    """Evaluator with a config snapshot (whitelist/blacklist patterns).

    Optional: an ``extra_patterns_fn`` supplies additional patterns that are
    freshly queried on every ``evaluate()`` call. This lets the CLI
    integration mix spec patterns from the catalog into the safety gates per
    connected CLI, without touching jarvis.toml. Errors from
    ``extra_patterns_fn`` are swallowed — a broken catalog must never hang
    the safety gate.
    """

    def __init__(
        self,
        safety: SafetyConfig,
        *,
        extra_patterns_fn: ExtraPatternsFn | None = None,
    ) -> None:
        self._safety = safety
        self._extra_patterns_fn = extra_patterns_fn

    def _collect_patterns(self, kind: str) -> list[str]:
        """Merges system patterns (jarvis.toml) with extra patterns (e.g. CLI specs)."""
        if kind == "whitelist":
            patterns = list(self._safety.whitelist.commands)
        elif kind == "blacklist":
            patterns = list(self._safety.blacklist.commands)
        else:
            patterns = []
        if self._extra_patterns_fn is not None:
            try:
                whitelist, blacklist = self._extra_patterns_fn()
                patterns.extend(whitelist if kind == "whitelist" else blacklist)
            except Exception as exc:  # noqa: BLE001 — a broken catalog must never hang the gate
                log.debug("extra_patterns_fn failed (%s patterns unaffected): %s", kind, exc)
        return patterns

    @staticmethod
    def _pattern_matches(pattern: str, candidates: tuple[str, ...]) -> bool:
        """Case-sensitive and case-insensitive fnmatch over all candidates."""
        return any(
            fnmatch.fnmatchcase(candidate, pattern)
            or fnmatch.fnmatchcase(candidate.lower(), pattern.lower())
            for candidate in candidates
        )

    def _deny_rule(self, tool: Tool, args: dict[str, Any]) -> tuple[str | None, bool]:
        """The first blacklist entry the call matches, and whether a rule of the CLI
        catalog speaks of a program it starts under another tool name.

        Patterns match with and without the tool-name prefix (see module docstring:
        bare patterns in shipped configs were silently dead), against every program the
        call runs. A catalog rule (``cli_gh gh repo delete *``) refuses in the tool it
        was written for. The same program in the shell only has to ask: a refusal there
        could not be lifted by anyone, and ``docker rm`` is everyday work.
        """
        black = _blacklist_candidates(tool, args)
        raw = _blacklist_candidates(tool, args, words=False)
        calls = [
            program_call(words)
            for line in _command_lines(tool, args)
            for call in program_calls(line)
            if (words := without_redirects(call))
        ]
        asks = False
        for pattern in self._collect_patterns("blacklist"):
            written_for = tool_of(pattern)
            if written_for is None:
                if self._pattern_matches(pattern, black):
                    return pattern, True
            elif names_a_call(pattern, calls):
                if written_for == tool.name:
                    return pattern, True
                asks = True
            elif written_for == tool.name and self._pattern_matches(pattern, raw):
                return pattern, True
        return None, asks

    def denied_program(self, command: str) -> str | None:
        """The person's deny rule for a program that starts without a shell and without a
        tool call (a workflow step). A text among its words is none it could run."""
        found = [_normalize_command(piece) for piece in _program_words(command)]
        pieces = tuple(form for piece in found if piece for form in (piece, f"run_shell {piece}"))
        return next(
            (
                pattern
                for pattern in self._collect_patterns("blacklist")
                if tool_of(pattern) is None and self._pattern_matches(pattern, pieces)
            ),
            None,
        )

    def evaluate(self, tool: Tool, args: dict[str, Any]) -> TierDecision:
        args_str = _serialize_args(args)
        cmd = f"{tool.name} {args_str}".strip()

        # 1. Blacklist — hard block.
        denied, asks_by_rule = self._deny_rule(tool, args)
        if denied is not None:
            raise ActionBlocked(pattern=denied, matched=cmd)

        # 1b. The risky-action table (``action_policy``): the dark web never
        # runs, in any mode; money and catastrophic shell commands ask outside Bypass
        # whatever is allowed, so no whitelist entry turns them into a safe call. What the table, a
        # hard limit or the CLI catalog says asks has at least the ask tier, and so
        # has a call that saves a deleting command for later (a workflow step).
        from .action_policy import Severity, tool_call_risk

        finding = tool_call_risk(tool.name, args, folder_of(tool))
        if finding is not None and finding.severity is Severity.BLOCK:
            raise ActionBlocked(pattern=f"<policy:{finding.category}>", matched=cmd)
        needs_person = requires_human_approval(tool, args)
        asks = needs_person or (
            (asks_by_rule or finding is not None or _saves_a_deleting_command(args))
            and not _is_allowed_on_the_agent(tool, args)
        )

        # 2. Whitelist — downgrade to safe, against the narrow model-proof set
        white = () if needs_person else _whitelist_candidates(tool, args)
        for pattern in self._collect_patterns("whitelist") if white else ():
            if self._pattern_matches(pattern, white):
                return TierDecision(
                    tier="safe",
                    approved_by="whitelist",
                    matched_pattern=pattern,
                    command_string=cmd,
                )

        # 3. Tool default (fallback to the config default), refined by an
        # optional per-action hook. A tool with mixed actions (e.g. gmail: list/get
        # read, send consequential) may expose ``risk_tier_for_args`` so a read
        # call is not forced through the same ask-confirm as a send (forensic
        # 2026-06-19, session dc533e39). The hook refines ONLY the tool default
        # — blacklist and whitelist (above) keep priority. Every value (static
        # or hook) is validated against the RiskTier vocabulary: an invalid
        # string must never flow into the always_block / always_confirm
        # membership checks (it would silently act as the most permissive
        # option). A broken hook must never crash the gate.
        raw_tier = getattr(tool, "risk_tier", None)
        tier: RiskTier = raw_tier if raw_tier in _VALID_TIERS else self._safety.default_tier
        hook = getattr(tool, "risk_tier_for_args", None)
        if callable(hook):
            try:
                dynamic = hook(args)
            except Exception as exc:  # noqa: BLE001 — a broken hook must not break the gate
                log.warning(
                    "risk_tier_for_args on %r raised %r — falling back to static tier %r",
                    tool.name, exc, tier,
                )
                dynamic = None
            if dynamic in _VALID_TIERS:
                tier = dynamic
            elif dynamic is not None:
                log.warning(
                    "risk_tier_for_args on %r returned unknown tier %r — "
                    "falling back to static tier %r",
                    tool.name, dynamic, tier,
                )

        # block tier gets bounced directly
        if tier in self._safety.always_block_tiers:
            raise ActionBlocked(pattern="<tool-declared-block>", matched=cmd)
        if asks and tier in ("safe", "monitor"):
            tier = "ask"

        return TierDecision(
            tier=tier,
            approved_by=None,
            matched_pattern=None,
            command_string=cmd,
        )

    @property
    def bypass_permissions(self) -> bool:
        """The app default for calls without a session-owned approval policy."""
        return self._safety.approval_mode == "bypass"

    def needs_user_confirmation(self, decision: TierDecision) -> bool:
        """True if a user confirmation must be obtained before execution."""
        if decision.approved_by is not None:
            return False
        return decision.tier in self._safety.always_confirm_tiers
