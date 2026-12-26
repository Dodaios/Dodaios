"""Shared lower-layer definitions for agent/coding-workspace orchestration guards.

Lives in ``dodaios.core`` so ``brain``, ``realtime``, ``live``, and
``agentic_ide`` share one canonical view of agent handoff tools and coding-agent
inspection intent without introducing cross-package cycles.
"""

from __future__ import annotations

import re

# Handing work to one of the user's own agents, coding workspaces, or team
# threads is never a query against an external connected system: asking a
# coding or research agent to analyze or investigate something is the intended
# route, so external-system research guards must never deny it.
AGENT_HANDOFF_TOOLS: frozenset[str] = frozenset({
    "delegate",
    "delegate_to_agent",
    "message_agent",
    "ask_agent",
    "workspace_orchestrate",
    "workspace_git",
    "team_thread",
    "spawn_worker",
    "multi_spawn",
    "coding_session",
    "follow_thread",
    "handback_event",
    "society_handback_event",
    "society_message_agent",
    "society_team_assign",
    "society_team_board",
    "society_team_report",
    "society_propose_change",
    "society_shell",
    "society_invoke_routine",
})

# Internal Dodaios app, desktop, and job-control tools also set
# ``is_action_tool = True`` for receipt/side-effect tracking, not because they
# query an external connected system. They carry their own guards/approvals
# and must not be hijacked by the external-system research redirect.
NON_EXTERNAL_SYSTEM_TOOLS: frozenset[str] = AGENT_HANDOFF_TOOLS | frozenset({
    "computer",
    "run_app_action",
    "job_stop",
    "watchdog_act",
    "society_browser",
    "society_browser_action",
})

_NEGATED_LAUNCH = re.compile(
    r"\b(?:no|not|never|don't|do not|kein\w*|nicht)\b[^.!?;]{0,60}$",  # i18n-allow
    re.IGNORECASE,
)

# Caption vocabulary. In German the lookup verb can be split by the thread
# title, or the ASR can insert spaces and fillers before the final verb.
_AGENT_REFERENCE = re.compile(r"\b(?:agents?|agenten|panes?|threads?)\b", re.IGNORECASE)
_INSPECTION = re.compile(
    r"\b(?:drauf\s*(?:schauen|gucken|sehen|schau|guck)|"
    r"an\s*schauen|nach\s*schauen|"
    r"(?:schau|guck|sieh|schauen|gucken)\b[^.!?;]{0,100}\b(?:an|nach|drauf)|"
    r"wie\s+weit|was\s+macht|"
    r"look\s+(?:at|in\s+on)|check(?:\s+in)?\s+on|inspect|"
    r"mirar|revisar|consultar|verificar|olhar)\b",
    re.IGNORECASE,
)  # i18n-allow: caption vocabulary
_LAUNCH = re.compile(
    r"\b(?:(?:start|launch|spawn|create|open|send|starte[ns]?|"
    r"erstell\w*|öffne\w*|schick\w*|lanz\w*|cri\w*)\b"  # i18n-allow: caption vocabulary
    r"[^.!?;]{0,75}\b(?:agents?|agenten|panes?|threads?)|"
    r"(?:agents?|agenten)\b[^.!?;]{0,35}\b(?:losschicken|starten|erstellen|"
    r"spawnen|spawn\w*|oeffnen|öffnen|schicken|delegieren|anlegen|"  # i18n-allow: caption vocab
    r"los\s+schicken|iniciar))\b",
    re.IGNORECASE,
)  # i18n-allow: caption vocabulary


def normalized_tool_name(name: object) -> str:
    """Lowercase underscore-normalized tool name for guard membership checks."""
    return str(name or "").strip().lower().replace("-", "_")


def is_agent_orchestration_tool(tool_name: str) -> bool:
    """True when ``tool_name`` dispatches or steers Dodaios/coding agents."""
    return normalized_tool_name(tool_name) in AGENT_HANDOFF_TOOLS


def is_coding_agent_inspection(utterance: str) -> bool:
    """Recognize a clear read of an existing agent from the latest caption.

    This is a veto on inferred dispatch, not a general action classifier. A
    positive launch clause keeps mixed orders available to the tool model.
    """
    if not (_AGENT_REFERENCE.search(utterance) and _INSPECTION.search(utterance)):
        return False
    for match in _LAUNCH.finditer(utterance):
        before = utterance[max(0, match.start() - 80):match.start()]
        if not _NEGATED_LAUNCH.search(before) and not _NEGATED_LAUNCH.search(match[0]):
            return False
    return True


__all__ = [
    "AGENT_HANDOFF_TOOLS",
    "NON_EXTERNAL_SYSTEM_TOOLS",
    "is_agent_orchestration_tool",
    "is_coding_agent_inspection",
    "normalized_tool_name",
]
