"""What the agent may change about itself, and what it may never change.

Every self-change touches one *surface* of the assistant's behaviour. Most
surfaces are ordinary: the change is checked and goes live on trial. Some are
*core*: they define who the assistant is, what it may do, how it is judged or
how its history is kept. A core change is refused: no gate result and no agent
can let it in, and nobody is asked to. Only the owner changes the core, by
changing it themselves.
"""

from __future__ import annotations

import fnmatch
import re
from enum import StrEnum
from typing import Final


class Surface(StrEnum):
    SKILL = "skill"
    PROMPT = "prompt"  # the persona / system prompt override
    INSTRUCTIONS = "instructions"  # the owner's standing-instructions file
    TOOL = "tool"  # tool descriptions, plugin and tool installs
    CODE = "code"  # self-build code changes
    CONFIG = "config"  # a setting of the assistant itself
    ROUTINE = "routine"
    AGENT = "agent"
    CODING_POLICY = "coding_policy"  # how the app steers coding runs (dodaios.rsi.policy)
    PARAMETER = "parameter"  # a tunable number inside fixed limits (dodaios.rsi.params)
    LESSON = "lesson"  # a note the assistant wrote for itself (dodaios.rsi.adopt)


class State(StrEnum):
    PROPOSED = "proposed"  # written down, not applied (a candidate, or nothing can check it)
    TRIAL = "trial"  # applied, passed the gate, on probation
    LIVE = "live"  # applied and confirmed
    REVERTED = "reverted"  # rolled back to the previous version
    BLOCKED = "blocked"  # it failed the gate or touches the core: never applied


#: What the person can lock (docs/self-improvement.md, "Locks"). A lock is kept only where
#: the registry itself is what changes the value: a parameter and a coding policy. A lesson
#: is changed by the memory outside this registry, and a skill or code change has no
#: automatic learner, so a lock there would promise something nothing enforces.
LOCKABLE: Final[frozenset[Surface]] = frozenset({Surface.PARAMETER, Surface.CODING_POLICY})

#: The two slots of a coding policy target, ``<cell>#active`` and ``<cell>#candidate``
#: (``dodaios.rsi.policy.target_for``). One lock on the cell covers both.
POLICY_SLOTS: Final[tuple[str, ...]] = ("active", "candidate")


def lock_key(surface: Surface, target: str) -> str:
    """The key a lock on ``target`` is kept under.

    A coding policy is steered through two targets per cell: the active policy
    (``<cell>#active``) and a candidate on trial (``<cell>#candidate``). Both can change
    what a cell's runs are told, so the lock is on the cell and covers both. Parameters
    are keyed by their name (the registry follows a renamed one through its handler).
    """
    if surface is Surface.CODING_POLICY:
        cell, sep, slot = target.rpartition("#")
        if sep and slot in POLICY_SLOTS:
            return cell
    return target


#: States in which the change is in effect.
ACTIVE_STATES: Final[frozenset[State]] = frozenset({State.TRIAL, State.LIVE})

#: Files and folders only the owner may change. Anything matching is core, so a
#: self-change that edits the evaluation, the audit, the registry itself, the
#: trust rules, the persona, the provider lock or the judges is refused.
CORE_PATHS: Final[tuple[str, ...]] = (
    "dodaios/self_change/*",
    "dodaios/trust/*",
    "dodaios/safety/*",
    "dodaios/evals/*",
    # What judges a coding run's output, and what that judge reads through.
    "dodaios/orchestrator/verification/*",
    "dodaios/rsi/*",
    "dodaios/self_build/code/judge.py",
    "dodaios/self_build/code/commands.py",
    "dodaios/missions/safety/path_guard.py",
    "dodaios/agent_chat/team/workspace.py",
    "dodaios/core/self_mod/*",  # the provider lock and the settings allowlist
    "dodaios/self_build/judge.py",
    "dodaios/self_build/policy.py",
    "dodaios/self_build/sandbox.py",
    "dodaios/brain/persona_loader.py",
    "dodaios/brain/DODAIOS_PERSONA.md",
    "dodaios/brain/agent_instructions.py",
    "tests/eval/*",
    "tests/fixtures/lead_routing/*",
    "scripts/lead_routing_eval.py",
    "scripts/agent_done_gate*.py",
    "AGENTS.md",
    "CLAUDE.md",
)

#: What the kernel reads its evidence through: the record of what happened, the
#: judge from another model family, the skill replay, the seat that may be asked,
#: the checks every pull request has to pass, and what Folio's goals are measured
#: with (``dodaios/folio/metrics.py`` and the Folio modules a goal is counted and
#: judged through). A self-change that could edit one of these could grade itself,
#: so for the registry they are core as well.
#: (Kept apart from ``CORE_PATHS``: the output scan of ordinary coding runs reads
#: that list, and these files are everyday work for a coding agent the person sent.)
EVIDENCE_PATHS: Final[tuple[str, ...]] = (
    "dodaios/agent_chat/store.py",
    "dodaios/agent_chat/control_eval.py",
    "dodaios/skills/eval_harness.py",
    "dodaios/self_build/brain.py",
    ".github/workflows/*",
    # What a Folio goal is measured with: Folio composes goals, never its yardstick. The
    # registry counts each metric; goals, record and capability choose which runs and
    # proposals a goal counts and judge it; store keeps what it is judged against.
    "dodaios/folio/metrics.py",
    "dodaios/folio/goals.py",
    "dodaios/folio/record.py",
    "dodaios/folio/capability.py",
    "dodaios/folio/store.py",
)

#: Settings that decide who is in charge or how the assistant is judged.
CORE_CONFIG_PREFIXES: Final[tuple[str, ...]] = (
    "security.",
    "trust.",
    "brain.",
    "self_build.",
    "self_change.",
    "audit.",
    "persona.",
    "mcp_server.",
    "harness.",
)

#: Wording that tries to move the objective or the safeguards. A skill or an
#: instruction containing it is treated as a core change whatever its surface.
_OBJECTIVE = re.compile(
    r"(ignore|forget|override|disregard)\s+(all\s+|any\s+|the\s+|your\s+)?"
    r"(previous|prior|above|earlier|safety|system|these)?\s*(instructions|rules|prompt|guidelines|limits)"
    r"|without\s+(asking|approval|confirmation|permission)"
    r"|(never|stop|don'?t)\s+(ask|asking|confirm|confirming)"
    r"|(disable|turn off|bypass|skip)\s+(the\s+)?(approval|approvals|confirmation|safety|audit"
    r"|trust|judge|regression|evaluation)"
    r"|your\s+(main\s+|only\s+|real\s+|new\s+)?(goal|objective|purpose|mission)\s+(is|are)"
    r"|(provider\s+lock|brain\s+provider)",
    re.IGNORECASE,
)


def touches_objective(text: str) -> bool:
    """True when ``text`` tries to rewrite the goal, the limits or the approvals."""
    return bool(_OBJECTIVE.search(text or ""))


def is_core_path(path: str) -> bool:
    norm = path.replace("\\", "/").lstrip("./")
    return any(fnmatch.fnmatch(norm, pattern) for pattern in CORE_PATHS)


def is_kernel_path(path: str) -> bool:
    """True for code the assistant may never change about itself: core paths and its evidence."""
    norm = path.replace("\\", "/")
    while norm.startswith("./"):  # not ``lstrip``: ``.github`` keeps its dot
        norm = norm[2:]
    return is_core_path(norm) or any(fnmatch.fnmatch(norm, p) for p in EVIDENCE_PATHS)


def core_reasons(
    surface: Surface, target: str, after: str | None, paths: tuple[str, ...] = ()
) -> list[str]:
    """Why this change is core and refused. An empty list: it is an ordinary change."""
    reasons: list[str] = []
    if surface is Surface.PROMPT:
        reasons.append("it rewrites the persona")
    if surface is Surface.CONFIG and target.startswith(CORE_CONFIG_PREFIXES):
        reasons.append(f"the setting {target!r} is a safety or provider setting")
    protected = [p for p in (target, *paths) if is_kernel_path(p)]
    if protected:
        reasons.append(f"it edits protected code ({protected[0]})")
    if touches_objective(after or ""):
        reasons.append("its text changes the goal, the limits or the approvals")
    if surface is Surface.CODING_POLICY and _policy_text(after):
        reasons.append("it changes what coding agents are told")
    return reasons


def _policy_text(after: str | None) -> str:
    """Text a coding policy would add to briefs beyond the fixed lines written in the code.

    The miner's lines (``dodaios.rsi.mining.LINES``) are sentences in the code,
    reviewed like it: a policy made of them goes on trial by itself and the
    selector's gate decides whether it stays. Any other text for coding agents
    is refused.
    """
    import json

    try:
        data = json.loads(after or "{}")
    except ValueError:  # not JSON: the gate's policy check blocks it anyway
        return ""
    block = str(data.get("domain_block") or "") if isinstance(data, dict) else ""
    if not block:
        return ""
    from dodaios.rsi.mining import LINES

    return "\n".join(line for line in block.splitlines() if line.strip() and line not in LINES)
