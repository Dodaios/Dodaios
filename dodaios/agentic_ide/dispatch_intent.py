"""Bind coding dispatch to the user's request, never to a model-written brief."""

from __future__ import annotations

import hashlib
import json
import re

_NEW_PANE = re.compile(
    r"\b(?:new|fresh|neu(?:e[nsrm]?|en)?|weiteren?)\s+"
    r"(?P<cli>(?:[\w-]+\s+){0,4}?)"
    r"(?:agents?|agenten|sessions?|terminals?|panes?)\b",
    re.IGNORECASE,
)
_NEGATED = re.compile(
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
    r"los\s+schicken|iniciar))\b",
    re.IGNORECASE,
)  # i18n-allow: caption vocabulary


def is_coding_agent_inspection(utterance: str) -> bool:
    """Recognize a clear read of an existing agent from the latest caption.

    This is a veto on inferred dispatch, not a general action classifier. A
    positive launch clause keeps mixed orders available to the tool model.
    """
    if not (_AGENT_REFERENCE.search(utterance) and _INSPECTION.search(utterance)):
        return False
    for match in _LAUNCH.finditer(utterance):
        before = utterance[max(0, match.start() - 80):match.start()]
        if not _NEGATED.search(before) and not _NEGATED.search(match[0]):
            return False
    return True


def dispatch_context(utterance: str, config: dict, trace_id: str) -> dict:
    """Keep retries in one request scope; earlier voice requests are not intent.

    Live supplies the latest caption separately from its rolling context. Other
    callers already provide the current user turn as their execution context.
    This guard deliberately never examines the generated task prompt.
    """
    current = str(config.get("workspace_user_utterance", utterance) or "")
    from .intent import canonical_agent, detect_spawn

    match = _NEW_PANE.search(current)
    cli = match.group("cli").strip() if match else ""
    vehicle = not cli or cli.casefold() in {"coding", "cli"} or canonical_agent(cli) is not None
    requires_new = bool(
        (
            match
            and vehicle
            and not _NEGATED.search(current[max(0, match.start() - 80) : match.start()])
        )
        or detect_spawn(current, names=[]) is not None
    )
    conversation = str(config.get("live_session_id") or config.get("chat_session_id") or "")
    # A host-owned turn ID takes precedence over wording and model call IDs.
    turn = config.get("task_revision", config.get("turn_id", trace_id))
    seed = json.dumps([conversation, turn], ensure_ascii=False)
    scopes = {"_dispatch_scope": hashlib.sha256(seed.encode()).hexdigest()}
    # A chat's MCP calls each have a trace of their own. What the turn was last
    # told recognises its repeated creations; it must not widen the guards on
    # existing agents, which read the dispatch scope only.
    if order := str(config.get("creation_order") or ""):
        scopes["_creation_scope"] = hashlib.sha256(f"chat:{order}".encode()).hexdigest()
    return {**scopes, "_requires_new": requires_new}
