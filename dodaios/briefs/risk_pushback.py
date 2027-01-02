"""One pre-start question from the assignment and the kit, without further I/O."""

from __future__ import annotations

import re

from dodaios.agentic_ide.task_kind import KIND_IMPLEMENT, KIND_NEUTRAL
from dodaios.briefs import gaps
from dodaios.briefs.kit import Kit
from dodaios.briefs.model import Order
from dodaios.orchestrator.verification.senior_contracts import PushbackWarning
from dodaios.rsi import domains

# Include directory targets and root configs outside the domain tagger's
# filename vocabulary. Only the assignment names targets, not suggested
# starting points, logs, or the user's other tasks in a split order.
_PATH = re.compile(
    r"(?i)(?<![\w./:-])(?:[\w.-]+/[\w./-]*"
    r"|[\w.-]+\.[a-z]\w{0,7}\b|\.env\b|Jenkinsfile\b)"
)
_EXCLUDED = re.compile(
    r"(?i)\b(?:do not|don't|never|avoid|without)\s+"
    r"(?:(?:touch|chang|edit|modify)\w*\s+)?[`@'\"]*$"
)
_SENSITIVE = re.compile(
    r"(?i)(?:^|[/_.-])(?:auth|authentication|authorization|oauth|security|config|settings"
    r"|env|secrets?|permissions?|ci|schemas?|migrations?)(?:[/_.-]|$)"
)
_VAGUE = re.compile(
    r"(?i)\b(?:fix|improve|tidy|update|clean up|refactor|rewrite|change|overhaul|better)\b"
)


def targets(task: str, folder: str = "") -> tuple[str, ...]:
    from dodaios.orchestrator.verification.scope_guard import assignment_text

    text = assignment_text(task).replace("\\", "/")
    root = folder.replace("\\", "/").rstrip("/")
    if root:
        text = text.replace(root + "/", "./")
    return tuple(dict.fromkeys(
        m[0].rstrip(".").removeprefix("./") for m in _PATH.finditer(text)
        if not _EXCLUDED.search(text[max(0, m.start() - 48):m.start()])
    ))


def _sensitive(path: str) -> bool:
    domain = domains.domain_of(path)
    if domain in ("testing", "docs"):
        return False
    return domain in ("database", "infra_ci") or bool(_SENSITIVE.search(path))


def _wide(order: Order, paths: tuple[str, ...]) -> bool:
    prompt = order.person_words.strip() or order.draft.task
    if (
        len(paths) < 3 or len(prompt.split(None, 12)) > 12
        or not _VAGUE.search(prompt) or gaps.has_expectation(prompt)
    ):
        return False
    modules = {p.rpartition("/")[0] or p for p in paths}
    return len(modules) >= 3


def assess(order: Order, kit: Kit, brief_id: str, paths: tuple[str, ...]) -> PushbackWarning | None:
    """Prefer a concrete conflict over a broader concern. Ask at most once."""
    if not order.recipient.first_order or kit.kind not in (KIND_IMPLEMENT, KIND_NEUTRAL):
        return None
    conflicts = tuple(c for c in kit.conflicts if c.decision.status == "active")
    if conflicts:
        return PushbackWarning(
            brief_id, "decision_conflict",
            "Should the change preserve the recorded rule or explicitly replace it?",
            paths[:6], conflicts,
        )
    sensitive = tuple(p for p in paths if _sensitive(p))
    if sensitive:
        return PushbackWarning(
            brief_id, "high_risk",
            "What behavior must stay unchanged, and which check will prove it?",
            sensitive[:6],
        )
    if _wide(order, paths):
        return PushbackWarning(
            brief_id, "wide_scope",
            "Which modules need to change for this outcome, and which can stay untouched?",
            paths[:6],
        )
    draft = order.draft
    if gaps.scope_fork(draft.task):
        return PushbackWarning(
            brief_id, "ambiguous", "Should this be a minimal fix or a structural refactor?",
            paths[:6],
        )
    if gaps.missing_intent(draft.text()) and (
        not order.person_words.strip() or gaps.missing_intent(order.person_words)
    ):
        return PushbackWarning(
            brief_id, "missing_intent", "What should change, and how will we know it works?",
        )
    return None
