"""Does this utterance address a terminal of the open workspace?

The Agentic IDE's whole promise is that you *talk* to the agents instead of
typing at them. That only works if "tell Kai to review the wake path" reaches
Kai. Live failure 2026-07-25 (voice session 15:47): it did not — the utterance
contained the depth marker "deep dive", the router's deterministic force-spawn
heuristic recognised it as heavy work, and a background mission worker was
dispatched into a fresh git worktree while Kai's terminal sat idle. The user
saw nothing happen.

The root cause is a routing-precedence bug, not a missing feature: two
deterministic paths claimed the same turn and the older one ran first. This
module is the tie-breaker, and it is deliberately a *detector*, not a policy —
it answers one question ("which open terminal is this turn about, and does the
user want it to DO something or REPORT something?") and lets the callers decide.

Precedence, as implemented by the callers:

1. The user naming the spawn vehicle ("spawn an agent", "im Hintergrund") still
   wins — asking for a background worker *while* a workspace is open is a
   legitimate, unambiguous request, and the workspace must not swallow it.
2. Otherwise, an addressed terminal wins over force-spawn: "let Kai do a deep
   dive" means *Kai* does it, not a new invisible worker.
3. An utterance that names no terminal is none of this module's business.

Why matching is conservative: a false positive here silently withholds a
background mission the user wanted, so a bare mention of a name is not enough.
The utterance must both name a running terminal AND carry an addressing shape
(an imperative aimed at it, a "tell X to …" construction, or a question about
what it is doing). Everything is derived from the *configured* call-signs, never
from a fixed word list — a workspace whose panes are called "Bruno" and "Vega"
behaves exactly like one with the defaults.

Cost: pure regex + an in-memory registry read, no IO, no LLM (AP-9 / AP-11), so
it is safe on the voice hot path.
"""

from __future__ import annotations

import re

from dodaios.agentic_ide.intent_parts.agent_names import (
    _agent_alternation,
)
from dodaios.agentic_ide.intent_parts.agent_names import (
    _canonical_agent as _canonical_agent,
)
from dodaios.agentic_ide.intent_parts.agent_names import (
    _closest_clis as _closest_clis,
)
from dodaios.agentic_ide.intent_parts.agent_names import (
    canonical_agent as canonical_agent,
)
from dodaios.agentic_ide.intent_parts.fleet_phrases import (
    detect_close_fleet,
    references_recent_fleet,
    reports_undelivered,
)
from dodaios.agentic_ide.intent_parts.shared import (
    _PANE_NOUN_RE,
    KIND_PROMPT,
    KIND_REPORT,
    CloseTerminalsRequest,
    SpawnGroup,
    SpawnTerminalsRequest,
    TerminalIntent,
)
from dodaios.agentic_ide.intent_parts.shared import (
    _QUESTION_DISCOURSE_PREFIX_RE as _QUESTION_DISCOURSE_PREFIX_RE,
)
from dodaios.agentic_ide.intent_parts.shared import (
    UncertainCli as UncertainCli,
)
from dodaios.agentic_ide.intent_parts.spawn_brief import (
    _GROUP_TASK_TRIM_RE as _GROUP_TASK_TRIM_RE,
)
from dodaios.agentic_ide.intent_parts.spawn_brief import (
    spawn_group_tasks,
    spawn_instruction,
)
from dodaios.agentic_ide.intent_parts.spawn_detect import (
    detect_spawn,
    distributes_tasks,
    expects_several,
    spawn_includes_task,
    spawn_vehicle_outranks_workspace,
    wants_split,
)
from dodaios.agentic_ide.intent_parts.spawn_parse import (
    _fleet_brief_search as _fleet_brief_search,
)
from dodaios.agentic_ide.intent_parts.terminal_detect import (
    _COORDINATION_RE as _COORDINATION_RE,
)
from dodaios.agentic_ide.intent_parts.terminal_detect import (
    _TRAILING_NEGATION_RE as _TRAILING_NEGATION_RE,
)
from dodaios.agentic_ide.intent_parts.terminal_detect import (
    detect,
    detect_all,
    detect_visible,
)

#: The patterns below are built from the LIVE registry, which changes while the
#: app runs: a CLI the user adds in the workspace dialog has to be openable by
#: name ("open five Cursor terminals") in the same session, not after a
#: restart. :func:`refresh_agent_patterns` rebuilds them; the registry calls it
#: whenever its entries change.
_AGENT_ALTERNATION = _agent_alternation()

_AGENT_RE = re.compile(rf"\b(?P<agent>{_AGENT_ALTERNATION})\b", re.IGNORECASE)


#: A count followed by an agent name — "5 Codex", "drei neue Claude Code",
#: "tres terminales de Codex". The filler between them covers the words people
#: actually put there: the pane noun itself (Spanish and English both say
#: "three terminals of Codex" as often as "three Codex terminals") plus the
#: usual qualifiers. Bounded at two words so the count and the agent cannot
#: drift into different clauses of the sentence.
_COUNT_AGENT_PREFIX = (
    r"\b(?P<count>\d{1,3}|[a-zäöüñêç]+)\s+"  # i18n-allow: input vocab
    r"(?:(?:neue|weitere|zus[aä]tzliche|more|new|extra|"  # i18n-allow: input vocab
    r"additional|de|del|do|"
    r"otros|otras|m[aá]s|terminals?|terminales|panes?|tabs?|"
    r"novos|novas|outros|outras|mais|terminais)\s+){0,2}"  # i18n-allow: input vocab
)
_COUNT_AGENT_RE = re.compile(
    rf"{_COUNT_AGENT_PREFIX}(?P<agent>{_AGENT_ALTERNATION})\b",
    re.IGNORECASE,
)

#: How many words may sit between the article and the thing it sizes. Two, the
#: same bound ``_COUNT_AGENT_RE`` allows between a count and its CLI: enough for
#: "ein weiteres neues Terminal", too few to reach across into another clause.
_ARTICLE_FILLER_WORDS = 2

#: What an article must be sizing to count as a number: panes, or a coding CLI
#: standing in for them ("mach noch einen Codex auf"). Anchored at the article
#: and bounded by the filler above, so the evidence has to be adjacent — an
#: article whose noun is a Deep Dive sizes nothing here.
_ARTICLE_SIZES_RE = re.compile(
    rf"\s*(?:[^\W\d_]+\s+){{0,{_ARTICLE_FILLER_WORDS}}}"
    rf"(?:{_PANE_NOUN_RE.pattern}|{_AGENT_RE.pattern})",
    re.IGNORECASE,
)


def _compile_agent_patterns(alternation: str) -> None:
    """Rebind every module pattern that spells out the registered CLI names."""
    global _AGENT_ALTERNATION, _AGENT_RE, _COUNT_AGENT_RE, _ARTICLE_SIZES_RE
    _AGENT_ALTERNATION = alternation
    _AGENT_RE = re.compile(rf"\b(?P<agent>{alternation})\b", re.IGNORECASE)
    _COUNT_AGENT_RE = re.compile(
        rf"{_COUNT_AGENT_PREFIX}(?P<agent>{alternation})\b",
        re.IGNORECASE,
    )
    _ARTICLE_SIZES_RE = re.compile(
        rf"\s*(?:[^\W\d_]+\s+){{0,{_ARTICLE_FILLER_WORDS}}}"
        rf"(?:{_PANE_NOUN_RE.pattern}|{_AGENT_RE.pattern})",
        re.IGNORECASE,
    )


def refresh_agent_patterns() -> None:
    """Re-read the registry's spoken names into this parser's patterns.

    Called by :mod:`dodaios.workspace.agents` whenever an entry is added,
    edited or removed. Cheap when nothing changed — the alternation is
    compared before anything is recompiled.
    """
    alternation = _agent_alternation()
    if alternation != _AGENT_ALTERNATION:
        _compile_agent_patterns(alternation)


def owns_turn(user_text: str, *, names: list[str] | None = None) -> bool:
    """True when the open workspace should handle this turn instead of a spawn.

    Used by the router's force-spawn guard AND by ``spawn_gate`` — both already
    call this before they look for the delegation marker, which is why the
    precedence lives here and not in either of them: one answer, no drift.

    Order:

    1. A request for MORE TERMINALS is the workspace's, even though it names the
       spawn vehicle ("spawne … Terminals"). The mandatory pane noun is what
       makes claiming it safe, and it holds with no workspace open too — the
       feature then opens one, so a background mission would be just as wrong.
    2. Otherwise an utterance that explicitly names the spawn vehicle is NOT
       owned here — asking for a background agent while a workspace happens to
       be open is a real request, and stealing it would be the mirror image of
       the bug this module fixes. That holds INSIDE coding mode too: the mode
       is not a reason to refuse a delegation the user asked for. The one
       exception is an utterance whose spawn words describe a PANE's work; see
       ``_spawn_words_describe_pane_work``.
    """
    text = (user_text or "").strip()
    if not text:
        return False
    if detect_close_fleet(text) is not None:
        return True
    if detect_spawn(text, names=names) is not None:
        return True
    if spawn_vehicle_outranks_workspace(text, names=names):
        return False
    if detect(text, names=names) is not None:
        return True
    # Only the process-wide form can honestly consult the active UI surface.
    # Injected candidate lists are used by pure detector tests and must not
    # acquire hidden global state.
    return names is None and detect_visible(text) is not None


__all__ = [
    "KIND_PROMPT",
    "KIND_REPORT",
    "CloseTerminalsRequest",
    "SpawnGroup",
    "SpawnTerminalsRequest",
    "TerminalIntent",
    "detect",
    "detect_all",
    "detect_visible",
    "detect_close_fleet",
    "detect_spawn",
    "distributes_tasks",
    "expects_several",
    "owns_turn",
    "references_recent_fleet",
    "reports_undelivered",
    "spawn_group_tasks",
    "spawn_includes_task",
    "spawn_instruction",
    "spawn_vehicle_outranks_workspace",
    "wants_split",
]
