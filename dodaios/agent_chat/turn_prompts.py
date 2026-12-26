"""What a coding agent asks the person at the end of its turn — for every CLI.

Claude Code (and GLM, which runs its binary) can stop mid-turn and ask: its
control protocol hands Jarvis ``AskUserQuestion`` and ``ExitPlanMode``, and the
chat's cards answer them on stdin (``runner_cli``). Every other coding CLI —
Codex, Antigravity, Grok Build, OpenCode, Kimi, Cursor, DeepSeek Harness — runs
headless here, with no channel to ask on. Three end-of-turn prompts give all of
them the same moments, without any vendor cooperation:

* **Questions.** The agent is told (:data:`ASK_PROTOCOL`, in front of every
  prompt) to end its reply with one fenced ``jarvis-ask`` block when a decision
  genuinely belongs to the person, and to stop there. When the turn finished,
  the service turns that block into the chat's ordinary question card
  (``question_required`` with ``deferred: true``). Nothing waits on it: the
  answers go back to the agent as the next message, and its vendor session
  resumes with the context it had.
* **Plan approval.** A turn that finished while the session is in plan mode
  gets a ``plan_ready`` card. *Build* switches the session to the runner's
  build mode and sends the go-ahead as the next message; *Keep planning* just
  closes the card. Claude's own ``ExitPlanMode`` still asks mid-turn; when it
  is approved the session leaves plan mode, so no second card follows. Either
  answer can carry the person's review of the plan, their edits and comments
  (``plan_review``).
* **The next message.** The agent is told (:data:`NEXT_PROTOCOL`) to end its
  reply with one fenced ``jarvis-next`` block holding what the person would
  most likely write next. :func:`take_next_message` takes the block out of the
  reply before anyone reads it and turns it into the ``prompt_suggestion``
  event Claude Code sends natively. It costs no model call of its own.

Both cards are event-sourced. A card is open while its event has no closing
event and no later turn started — a reopened chat, or an app restart, answers
the same card the person sees.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from dodaios.agent_chat.events import prompt_suggestion_event
from dodaios.agent_chat.questions import (
    DECLINED,
    DELEGATOR,
    DELEGATOR_NOTE,
    MAX_OPTIONS,
    MAX_QUESTIONS,
    MIN_OPTIONS,
    MOVED_ON,
    PERSON,
    SKIPPED,
    QuestionAnswer,
    QuestionSpec,
    answer_from,
    answer_from_payload,
    as_line,
    parse_questions,
    recommended_answer,
)

#: The fence language of an end-of-turn question block. The frontend hides
#: these blocks from the rendered reply (``ASK_FENCE`` in
#: ``src/components/agentchat/askFence.ts``) — a parity test keeps both equal.
ASK_FENCE: Final[str] = "jarvis-ask"

#: In front of every prompt of a CLI that cannot ask mid-turn.
ASK_PROTOCOL: Final[str] = (
    "No one can answer you mid-turn. If a decision belongs to the person (taste, priorities, "
    "money, accounts, an irreversible trade-off), end your reply with one fenced "
    f"{ASK_FENCE} block: "
    '{"questions": [{"question": "...", "options": [{"label": "...", "description": "..."}], '
    f'"recommendation_reason": "..."}}]}} with 1-{MAX_QUESTIONS} questions, '
    f"{MIN_OPTIONS}-{MAX_OPTIONS} options each, recommended option first. Where no option is "
    'really better (a plain fact or taste only the person knows), add "recommended": null so '
    'none is marked. Add "multi": true '
    "where several options may be picked. Then stop; the answers arrive as your next message.\n\n"
)

#: The fence language of a reply's guess at the person's next message. The
#: frontend hides it while it streams in (``nextFence.ts``).
NEXT_FENCE: Final[str] = "jarvis-next"

#: For every runner whose CLI predicts no next message itself. One line without
#: quotes: Claude Code on another vendor's endpoint gets it on argv.
NEXT_PROTOCOL: Final[str] = (
    "When you finish a turn and the person's next message is easy to guess, end your reply with "
    f"one fenced {NEXT_FENCE} block that holds only that message: 2 to 12 words, first person, "
    "in their language and style, as they would type it to you. It is offered greyed in their "
    "message box and never sent by itself. If you end on a question, write the answer they would "
    "most likely give; otherwise the obvious next step, such as running the tests. Do not mention "
    "the block. Leave it out when nothing is obvious, after an error, next to a "
    f"{ASK_FENCE} block, or when an exact output format was asked for."
)

#: The thread renders ordinary progress messages as soon as the runner emits them.
PROGRESS_GUIDE: Final[str] = (
    "For multi-step work, send brief progress messages while you work, in the person's "
    "language. Before the first group of tools, say what you will check and why. When a "
    "result changes or confirms the next step, report what you found and what you will "
    "do with it before starting that step. Use an ordinary interim assistant message "
    "with a concrete sentence that names the relevant file, check, or result. Keep simple "
    "answers direct and respect requests for silence or an exact output format.\n\n"
)

#: What the agent is told when the person approved its plan.
PLAN_GO_AHEAD: Final[str] = "The plan is approved. Implement it now."

#: What the timeline shows as the person's message when they send a plan back
#: with comments or edits (``plan_review.shown``).
PLAN_KEEP_SHOWN: Final[str] = "Keep planning."

#: The answers to a plan card.
PLAN_BUILD: Final[str] = "build"
PLAN_KEEP: Final[str] = "keep"
PLAN_DECISIONS: Final[tuple[str, ...]] = (PLAN_BUILD, PLAN_KEEP)

_FENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"```[ \t]*" + re.escape(ASK_FENCE) + r"[ \t]*\r?\n(?P<body>.*?)\r?\n?```",
    re.DOTALL,
)


#: A finished reply: a block the model forgot to close ends with the text.
_NEXT_RE: Final[re.Pattern[str]] = re.compile(
    r"\s*```[ \t]*" + re.escape(NEXT_FENCE) + r"\s+(?P<body>.*?)(?:```|\Z)", re.DOTALL
)


def split_next_message(text: str) -> tuple[str, str]:
    """``(reply, guess)``: the reply without its ``jarvis-next`` blocks, and the last one's text."""
    if NEXT_FENCE not in text:
        return text, ""
    bodies = [match.group("body").strip() for match in _NEXT_RE.finditer(text)]
    return (_NEXT_RE.sub("", text), bodies[-1]) if bodies else (text, "")


def take_next_message(event: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """``event`` without its ``jarvis-next`` block, and that block as its own event.

    No guess is offered beside a question card, which asks for the answer
    itself, nor from a sub-agent, which does not talk to the person.
    """
    payload = event.get("payload") or {}
    if event.get("kind") != "assistant_text":
        return event, None
    text = str(payload.get("text") or "")
    reply, guess = split_next_message(text)
    if reply == text:
        return event, None
    event = {**event, "payload": {**payload, "text": reply}}
    if payload.get("agent_id") or parse_ask_block(reply):
        return event, None
    return event, prompt_suggestion_event(guess, payload.get("turn_id"))


def tell_claude_code(plan: Any, session: Any) -> None:
    """Have a Claude Code thread write its own guess, unless ``plan`` asks the CLI for one."""
    from dodaios.agent_chat.thread_visuals import tell_claude_code as tell

    if "promptSuggestions" not in (plan.control_init or ""):
        tell(plan.argv, session, NEXT_PROTOCOL)


def parse_ask_block(text: str) -> tuple[QuestionSpec, ...] | None:
    """The questions of the reply's last ``jarvis-ask`` block, or ``None``.

    A block that is not valid JSON, or whose questions do not validate, is no
    question at all: the reply still reads as text and the person answers it in
    the composer, exactly as before this card existed.
    """
    matches = list(_FENCE_RE.finditer(text or ""))
    if not matches:
        return None
    try:
        payload = json.loads(matches[-1].group("body"))
    except ValueError:  # a malformed fence is ordinary model text, not a question card
        return None
    if isinstance(payload, list):
        payload = {"questions": payload}
    if not isinstance(payload, dict):
        return None
    try:
        return parse_questions(payload)
    except ValueError:  # an invalid question block is shown as plain text instead
        return None


def turn_reply(events: Iterable[dict[str, Any]], turn_id: str) -> tuple[str, str]:
    """``(status, text)`` of a finished turn: its ``turn_finished`` status and
    every finished text block it wrote, joined. ``("", ...)`` while unfinished."""
    status = ""
    parts: list[str] = []
    for event in events:
        payload = event.get("payload") or {}
        if payload.get("turn_id") != turn_id:
            continue
        kind = event.get("kind")
        if kind == "assistant_text":
            text = str(payload.get("text") or "")
            if text.strip():
                parts.append(text)
        elif kind == "turn_finished":
            status = str(payload.get("status") or "")
    return status, "\n\n".join(parts)


@dataclass(frozen=True, slots=True)
class OpenAsk:
    """An end-of-turn question card that still waits for the person."""

    question_id: str
    turn_id: str
    specs: tuple[QuestionSpec, ...]
    answers: tuple[QuestionAnswer | None, ...]


@dataclass(frozen=True, slots=True)
class OpenPlan:
    """A plan card that still waits for the person."""

    turn_id: str
    build_mode: str


def _answers_from(raw: Any, count: int) -> list[QuestionAnswer | None]:
    rows = raw if isinstance(raw, list) else []
    return [answer_from_payload(rows[i] if i < len(rows) else None) for i in range(count)]


def newest_open_ask(events: Sequence[dict[str, Any]]) -> OpenAsk | None:
    """The newest end-of-turn card that still waits for the person, or ``None``."""
    newest = ""
    for event in events:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if kind == "question_required" and payload.get("deferred"):
            newest = str(payload.get("question_id") or "")
        elif kind == "turn_started":
            newest = ""
        elif kind == "question_resolved" and payload.get("question_id") == newest:
            newest = ""
    return open_ask(events, newest) if newest else None


def open_ask(events: Sequence[dict[str, Any]], question_id: str) -> OpenAsk | None:
    """The deferred card ``question_id`` if it is still open, else ``None``."""
    found: OpenAsk | None = None
    answers: list[QuestionAnswer | None] = []
    for event in events:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if found is None:
            if (
                kind == "question_required"
                and payload.get("deferred")
                and payload.get("question_id") == question_id
            ):
                try:
                    specs = parse_questions({"questions": payload.get("questions") or []})
                except ValueError:  # a corrupt stored ask is treated as no open question
                    return None
                found = OpenAsk(question_id, str(payload.get("turn_id") or ""), specs, ())
                answers = [None] * len(specs)
            continue
        if kind == "turn_started":
            return None  # the person moved on; the card closed with it
        if payload.get("question_id") != question_id:
            continue
        if kind == "question_resolved":
            return None
        if kind == "question_progress":
            answers = _answers_from(payload.get("answers"), len(found.specs))
    if found is None:
        return None
    return OpenAsk(found.question_id, found.turn_id, found.specs, tuple(answers))


def open_plan(events: Sequence[dict[str, Any]], turn_id: str) -> OpenPlan | None:
    """The plan card of ``turn_id`` if it is still open, else ``None``."""
    found: OpenPlan | None = None
    for event in events:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if found is None:
            if kind == "plan_ready" and payload.get("turn_id") == turn_id:
                found = OpenPlan(turn_id, str(payload.get("build_mode") or ""))
            continue
        if kind == "turn_started":
            return None
        if kind == "plan_resolved" and payload.get("turn_id") == turn_id:
            return None
    return found


def answer(
    card: OpenAsk,
    index: int,
    *,
    option_index: int | None,
    text: str | None,
    option_indices: list[int] | None = None,
    source: str = PERSON,
) -> list[QuestionAnswer | None]:
    """The card's answers with question ``index`` answered by the person (or ``source``).

    Raises ``ValueError`` for an answer that does not fit, ``IndexError`` for a
    question that does not exist or was already answered.
    """
    if not 0 <= index < len(card.specs) or card.answers[index] is not None:
        raise IndexError(index)
    answers = list(card.answers)
    answers[index] = answer_from(
        card.specs[index], option_index=option_index, text=text, option_indices=option_indices,
        source=source,
    )
    return answers


def skipped(card: OpenAsk) -> list[QuestionAnswer]:
    """Every open question left to the agent's recommendation."""
    return [
        a if a is not None else recommended_answer(spec, SKIPPED)
        for spec, a in zip(card.specs, card.answers, strict=True)
    ]


def answers_prompt(specs: Sequence[QuestionSpec], answers: Sequence[QuestionAnswer]) -> str:
    """The next message the agent receives once the card closed."""
    lines = ["Answers to your questions:"]
    for spec, picked in zip(specs, answers, strict=True):
        answer_text = as_line(picked.answer)
        if picked.source in (SKIPPED, MOVED_ON):
            lines.append(
                f"- {spec.question} -> left to you; go with your recommendation ({answer_text})."
            )
        elif picked.source == DECLINED or not answer_text:
            lines.append(f"- {spec.question} -> skipped; decide it yourself.")
        elif picked.source == DELEGATOR:
            lines.append(f"- {spec.question} -> {answer_text} ({DELEGATOR_NOTE})")
        else:
            lines.append(f"- {spec.question} -> {answer_text}")
    return "\n".join(lines)


def answers_display(specs: Sequence[QuestionSpec], answers: Sequence[QuestionAnswer]) -> str:
    """What the timeline shows as the person's message: the picks, in their words."""
    return "\n".join(
        f"{spec.question} — {as_line(picked.answer) or '—'}"
        for spec, picked in zip(specs, answers, strict=True)
    )


__all__ = [
    "ASK_FENCE",
    "ASK_PROTOCOL",
    "NEXT_FENCE",
    "NEXT_PROTOCOL",
    "PLAN_BUILD",
    "PLAN_DECISIONS",
    "PLAN_GO_AHEAD",
    "PLAN_KEEP",
    "PLAN_KEEP_SHOWN",
    "OpenAsk",
    "OpenPlan",
    "answer",
    "answers_display",
    "answers_prompt",
    "newest_open_ask",
    "open_ask",
    "open_plan",
    "parse_ask_block",
    "skipped",
    "split_next_message",
    "take_next_message",
    "tell_claude_code",
    "turn_reply",
]
