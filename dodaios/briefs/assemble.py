"""The last step before a brief leaves: the text the agent actually reads.

The writer's brief is not changed. Five things are added around it, each for
a reason the writer cannot be relied on to remember every time:

* **the order of its parts** for the receiving model: outcome first for most,
  long context first and the task last where the vendor's guide says so;
* **the terms of the person's field** for what they described in everyday
  words, when the brief does not name the thing yet (``dodaios.briefs.field_terms``):
  the term is what the code, its tests and its documentation call it, so the
  agent knows which thing is meant and what to look for;
* **the person's own words**, verbatim, after the brief. The brief is a
  reading of them, and a reading can be wrong; the agent can then see what was
  really said;
* **that its project was assumed**, when the request named none and the agent
  starts in the active one (``dodaios.agentic_ide.place_check``);
* **one closing line** where the receiving model's guide asks for it, and the
  **standing rules** when this is the first order in a conversation that has
  no other way to get them (``dodaios.briefs.standing``).

What the person sees in the thread stays the writer's brief; this text is what
is sent.
"""

from __future__ import annotations

import re
from typing import Final

from dodaios.agentic_ide.task_kind import KIND_IMPLEMENT, KIND_NEUTRAL
from dodaios.briefs import field_terms, standing
from dodaios.briefs.model import WRITER_SYNTHESIZER, Order
from dodaios.briefs.profiles import Profile

__all__ = ["MAX_QUOTE_CHARS", "assemble", "field_terms_of", "quote_of"]

#: A longer message of the person covers more than one order: it is not appended.
MAX_QUOTE_CHARS: Final[int] = 1_500
# The words were said to the assistant, often as "send an agent to ...". Read
# as an order, they made a coding agent start an agent of its own (a real run
# on 2026-11-22), so the head says whom they were said to and who that agent is.
_QUOTE_HEAD: Final[str] = (
    "For reference: what the person said to Dodaios, their assistant, word for word. Your "
    "order is the brief above, which Dodaios wrote from these words. Where they ask for an "
    "agent to be sent or started, that agent is you."
)
# A request that names no project starts its agent in the active one. The
# agent is the last one who can notice that the order is about another.
_ASSUMED_PLACE: Final[str] = (
    "The person named no project, so Dodaios started you in {project}, the project active "
    "in its IDE. If the order is plainly about another project, ask before you change "
    "anything here."
)
_BRIDGE: Final[str] = "Based on the context above:"
_ASKS_TO_VERIFY = re.compile(r"(?i)\b(?:verify|say what you checked|what you checked)\b")
_TRAILING_REFERENCE = re.compile(r"[@/][\w./\\-]*$")


def _squash(text: str) -> str:
    return " ".join((text or "").split()).casefold()


def quote_of(order: Order) -> str:
    """The person's words as the block appended to a brief, ``""`` when none is added.

    Nothing is added for synthesized briefs (the synthesizer already grounded
    the brief in the conversation and repository), or when the words are
    unknown, too long to belong to one order, or already in the brief.
    """
    if order.writer == WRITER_SYNTHESIZER:
        return ""
    words = (order.person_words or "").strip()
    if not words or len(words) > MAX_QUOTE_CHARS:
        return ""
    if _squash(words) in _squash(order.draft.text()):
        return ""
    quoted = "\n".join(f"> {line}" if line.strip() else ">" for line in words.splitlines())
    return f"{_QUOTE_HEAD}\n{quoted}"


def field_terms_of(order: Order) -> str:
    """The terms of the person's field the brief leaves unnamed, ``""`` when none.

    Only phrases of the person's own words are mapped; the brief may show the
    field. A synthesized brief gets none: its writer had the reading and chose
    the terms it kept after reading the code.
    """
    words = (order.person_words or "").strip()
    if order.writer == WRITER_SYNTHESIZER or not words:
        return ""
    brief = order.draft.text()
    return field_terms.reading_for(words, context=brief).block(brief)


def _body(order: Order, profile: Profile) -> str:
    draft = order.draft
    task, context, criteria = draft.task.strip(), draft.context.strip(), draft.criteria.strip()
    if profile.task_last and context:
        parts = ["Context:\n" + context, f"{_BRIDGE}\n{task}"]
    else:
        parts = [task]
        if context:
            parts.append("Context:\n" + context)
    if criteria:
        parts.append("Done when:\n" + criteria)
    return "\n\n".join(part for part in parts if part)


def assemble(
    order: Order,
    profile: Profile,
    *,
    kind: str = KIND_NEUTRAL,
    rules_in_message: bool = False,
) -> str:
    """The text sent to the agent for ``order``.

    ``kind`` is the kind of work (a closing line about verifying belongs to a
    change, not to a question); ``rules_in_message`` asks for the standing
    rules at the end, for a conversation that gets them no other way.
    """
    parts = [_body(order, profile)]
    named = field_terms_of(order)
    if named:
        parts.append(named)
    quote = quote_of(order)
    if quote:
        parts.append(quote)
    if order.recipient.assumed_project:
        parts.append(_ASSUMED_PLACE.format(project=order.recipient.assumed_project))
    has_synthesized_criteria = (
        order.writer == WRITER_SYNTHESIZER and bool(order.draft.criteria.strip())
    )
    if (
        profile.closing
        and kind in (KIND_IMPLEMENT, KIND_NEUTRAL)
        and not has_synthesized_criteria
        and not rules_in_message
        and not standing.has_rules(parts[0])
        and not _ASKS_TO_VERIFY.search(parts[0][-600:])
    ):
        parts.append(profile.closing)
    if rules_in_message and not standing.has_rules(parts[0]):
        parts.append(standing.WORK_ORDER_RULES)
    text = "\n\n".join(part for part in parts if part.strip())
    if _TRAILING_REFERENCE.search(text.rstrip()):
        # A trailing file reference keeps a terminal CLI's completion popup open,
        # and the Enter that follows picks a suggestion instead of sending.
        text = text.rstrip() + "\n\nThat is the whole order."
    return text
