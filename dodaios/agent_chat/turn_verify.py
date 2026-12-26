"""The lead's two-stage answer verification: deterministic claim check + quality audit.

The tool-use loop calls this where it would otherwise finish
(:class:`dodaios.brain.loop_control.LoopControl.verify`):

1. **Deterministic claim check** (zero model calls): an answer that says
   "I sent / created / started ..." while no successful tool of that kind ran
   is sent back immediately with a corrective instruction.
2. **Substantive quality & completeness audit** (one bounded call on the turn's
   own ``Ask``): runs only on ``attempt == 0`` when the turn warrants it — a
   substantive multi-step/deliverable request, a multi-tool work turn, or a
   turn with a failed/blocked tool. Trivial turns skip it completely so quick
   questions pay zero extra latency. Any audit error fails open with a warning.
"""

from __future__ import annotations

import logging
import re
from typing import Final

from dodaios.brain.loop_control import Ask, LoopControl, ToolRecord, VerifyOutcome, VerifyRequest

log = logging.getLogger(__name__)

__all__ = [
    "claimed_actions",
    "lead_loop_control",
    "needs_quality_audit",
    "verify_answer",
    "verify_answer_sync",
]

#: action family -> (first-person past-tense claim, tool-name words that satisfy it)
_FAMILIES: Final[dict[str, tuple[re.Pattern[str], tuple[str, ...]]]] = {
    "sent": (
        re.compile(
            r"\b(?:i(?:'ve| have)?|i just) (?:sent|emailed|messaged|replied|posted)\b"
            r"|\bich habe\b[^.\n]{0,80}\b(?:gesendet|geschickt|verschickt|gepostet|beantwortet)\b",
            re.I,
        ),
        ("send", "mail", "message", "reply", "post", "slack", "chat", "notify", "whatsapp"),
    ),
    "created": (
        re.compile(
            r"\b(?:i(?:'ve| have)?|i just) "
            r"(?:created|saved|wrote|written|added|scheduled|booked|updated|edited)\b"
            r"|\bich habe\b[^.\n]{0,80}\b(?:erstellt|angelegt|gespeichert|geschrieben|hinzugefügt|"  # i18n-allow  # noqa: E501
            r"geplant|gebucht|aktualisiert|geändert)\b",  # i18n-allow
            re.I,
        ),
        (
            "create", "write", "save", "upsert", "add", "edit", "update", "note", "schedule",
            "book", "routine", "memory", "remember", "bash", "shell", "run", "exec", "patch",
            "file", "artifact", "page",
        ),
    ),
    "deleted": (
        re.compile(
            r"\b(?:i(?:'ve| have)?|i just) (?:deleted|removed|cancelled|canceled|archived)\b"
            r"|\bich habe\b[^.\n]{0,80}\b(?:gelöscht|entfernt|abgesagt|archiviert)\b",  # i18n-allow
            re.I,
        ),
        ("delete", "remove", "cancel", "archive", "bash", "shell", "run", "exec"),
    ),
    "started": (
        re.compile(
            r"\b(?:i(?:'ve| have)?|i just) "
            r"(?:started|launched|delegated|dispatched|spawned|opened|assigned)\b"
            r"|\bich habe\b[^.\n]{0,80}\b(?:gestartet|delegiert|beauftragt|geöffnet|zugewiesen)\b",  # i18n-allow  # noqa: E501
            re.I,
        ),
        (
            "start", "launch", "delegate", "dispatch", "spawn", "open", "assign", "run", "task",
            "mission", "agent", "worker", "computer", "bash", "shell", "exec",
        ),
    ),
}

_REVISE: Final = (
    "Your draft says you {claims}, but this turn's tool log has no successful tool call of "
    "that kind{failed}. Do not claim work that did not happen. Either run the missing tool "
    "now, or rewrite the answer to say plainly what was done and what was not (an action "
    "from an earlier turn may stay as history, say so)."
)

#: Minimum word count before a request with work/deliverable verbs triggers the
#: quality audit (keeps trivial turns like "do it" or "hi" at zero model calls).
_MIN_AUDIT_WORDS: Final = 6

#: Signals that a user request asks for real multi-step or deliverable work.
_SUBSTANTIVE_REQUEST: Final[re.Pattern[str]] = re.compile(
    r"\b(?:create|write|build|research|compare|analyze|analyse|investigate|audit|review|"
    r"fix|repair|refactor|draft|prepare|compile|summarize|summarise|report|implement|"
    r"erstelle|schreib\w*|baue?|recherchier\w*|vergleich\w*|analysier\w*|pr[uü]f\w*|"  # i18n-allow
    r"reparier\w*|entwirf|bereite|zusammenfass\w*|bericht|umsetz\w*|mach\w*|"  # i18n-allow
    r"crea|escribe|investiga|compara|analiza|prepara|resume|"  # i18n-allow
    r"cria|escreve|pesquisa|compara|analisa|prepara|resume)\b",  # i18n-allow
    re.I,
)

_QUALITY_AUDIT_SYSTEM: Final = (
    "You are a strict chief-of-staff quality gate checking a draft reply before it reaches "
    "the user. Compare the user's request, the tool log, and the draft answer.\n"
    "Reply with EXACTLY ONE line:\n"
    "- PASS — if the draft actually completed what was asked with concrete, grounded "
    "results (or plainly stated a genuine blocker / asked one truly unavoidable question).\n"
    "- REVISE: <one crisp sentence> — ONLY if: (1) an explicit part of the request was "
    "skipped or left as homework for the user, (2) the draft stopped halfway and asked "
    "whether to continue, (3) a tool failed and the draft gave up without trying an "
    "obvious fallback or stating the blocker clearly, or (4) the draft is generic filler "
    "instead of concrete results.\n"
    "When in doubt, reply PASS."
)

_QUALITY_REVISE: Final = (
    "Quality check found a gap before sending: {reason} "
    "Finish the missing work now (run any needed tools) and deliver the concrete, "
    "verified result directly — no filler, no asking whether to continue."
)

_MAX_AUDIT_USER_CHARS: Final = 1_200
_MAX_AUDIT_ANSWER_CHARS: Final = 2_400
_MAX_AUDIT_TOOLS: Final = 12


def needs_quality_audit(request: VerifyRequest) -> bool:
    """Whether ``request`` warrants a model-backed completeness/quality check."""
    if request.attempt > 0:
        return False
    if not (request.answer or "").strip():
        return False
    if any(not r.ok or r.blocked for r in request.tool_log):
        return True
    if len(request.tool_log) >= 2:
        return True
    words = (request.user_text or "").split()
    return len(words) >= _MIN_AUDIT_WORDS and bool(_SUBSTANTIVE_REQUEST.search(request.user_text))


def _build_quality_audit_prompt(request: VerifyRequest) -> str:
    """Compact, bounded input for the chief-of-staff quality audit."""
    if request.tool_log:
        tool_lines = []
        for rec in request.tool_log[:_MAX_AUDIT_TOOLS]:
            status = "blocked" if rec.blocked else ("ok" if rec.ok else "error")
            preview = f" — {rec.preview[:120]}" if rec.preview else ""
            tool_lines.append(f"- {rec.name} [{status}]{preview}")
        tools_summary = "\n".join(tool_lines)
    else:
        tools_summary = "(none)"
    return (
        f"USER REQUEST:\n{(request.user_text or '')[:_MAX_AUDIT_USER_CHARS]}\n\n"
        f"TOOLS RUN:\n{tools_summary}\n\n"
        f"DRAFT ANSWER:\n{(request.answer or '')[:_MAX_AUDIT_ANSWER_CHARS]}"
    )


def _parse_quality_verdict(raw: str) -> VerifyOutcome:
    """Parse ``PASS`` or ``REVISE: <reason>``; anything else fails open."""
    first = ""
    for line in (raw or "").splitlines():
        stripped = line.strip()
        if stripped:
            first = stripped
            break
    if first.upper().startswith("REVISE:"):
        reason = first[len("REVISE:") :].strip()
        if len(reason) >= 5:
            return VerifyOutcome(
                accepted=False,
                instruction=_QUALITY_REVISE.format(reason=reason),
                detail=f"quality audit: {reason}",
            )
    return VerifyOutcome(accepted=True)


def claimed_actions(answer: str) -> list[str]:
    """The action families the answer claims to have performed (first person, past tense)."""
    return [name for name, (pattern, _) in _FAMILIES.items() if pattern.search(answer or "")]


def _satisfied(family: str, log: tuple[ToolRecord, ...]) -> bool:
    """Whether a successful tool of this kind ran AND, where the executor gave
    receipts, the receipt backs the claim: a call without a side effect backs
    nothing, and "I sent" needs a send receipt with hard evidence (a message id),
    not just a tool that returned ok. A record with no receipt state (a path that
    does not go through the executor) is judged by its name, as before."""
    words = _FAMILIES[family][1]
    return any(
        record.ok
        and not record.blocked
        and any(w in record.name.lower() for w in words)
        and record.receipt != "read"
        and not (family == "sent" and record.receipt == "none")
        for record in log
    )


def verify_answer_sync(
    answer: str, tool_log: tuple[ToolRecord, ...]
) -> VerifyOutcome:
    """The deterministic verdict; the lead's post-turn contract calls it on every seat."""
    missing = [f for f in claimed_actions(answer) if not _satisfied(f, tool_log)]
    if not missing:
        return VerifyOutcome(accepted=True)
    failed = [r.name for r in tool_log if not r.ok or r.blocked]
    names = ", ".join(sorted(set(failed))[:6])
    note = f" (these failed or were blocked: {names})" if failed else ""
    claims = "; ".join(f"{m} something" for m in missing)
    return VerifyOutcome(
        accepted=False,
        instruction=_REVISE.format(claims=claims, failed=note),
        detail="claimed actions without a matching successful tool call: " + ", ".join(missing),
    )


async def verify_answer(request: VerifyRequest, ask: Ask) -> VerifyOutcome:
    """Run deterministic claim verification, then quality audit when warranted."""
    deterministic = verify_answer_sync(request.answer, request.tool_log)
    if not deterministic.accepted:
        return deterministic
    if not needs_quality_audit(request):
        return deterministic
    try:
        raw = await ask(_QUALITY_AUDIT_SYSTEM, _build_quality_audit_prompt(request))
    except Exception:  # broad-except: verifier failure must never break a user turn
        log.warning("lead turn quality audit failed; accepting answer", exc_info=True)
        return VerifyOutcome(accepted=True)
    return _parse_quality_verdict(raw)


def lead_loop_control(drain_steer) -> LoopControl:  # type: ignore[no-untyped-def]
    """The lead's hooks: the deterministic check (one revision) and the steering inbox."""
    return LoopControl(drain_steer=drain_steer, verify=verify_answer, max_verify=1)
