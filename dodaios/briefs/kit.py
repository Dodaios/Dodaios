"""Everything a brief writer should know before it writes, gathered in one read.

"Look it up first, then brief": the kit is that look. For one request and one
recipient it holds what the repository says (files that fit, the project's own
checks), what the person's words stand for (their glossary) and where they
leave a fact open, the field of work the request belongs to and that field's
terms for what the person described (``field_terms``), which facts make a
brief precise in this kind of work, what is still unanswered, how the
receiving model wants to be written to, and the effort the job calls for.

A writer gets the kit in two ways: by asking for it before it writes
(``delegate`` with ``options.prepare``), or with the findings when its brief
is sent back once (``dodaios.briefs.gate``). Either way it is facts and
questions for the writer. A thin handoff may also carry applicable local
advice, separate from the terms and the original acceptance criteria.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Final

from dodaios.briefs import decisions, field_terms, glossary, lenses, repo_facts, terms
from dodaios.briefs import gaps as gaps_module
from dodaios.briefs.effort import EffortChoice, choose
from dodaios.briefs.lint import kind_of
from dodaios.briefs.model import WRITER_COMPOSER, WRITER_SYNTHESIZER, Order
from dodaios.briefs.profiles import NEUTRAL, Profile, profile_for
from dodaios.orchestrator.verification.senior_contracts import DecisionConflict, ProjectDecision
from dodaios.rsi import domains

__all__ = ["ALREADY_KNOWN", "Kit", "build"]

log = logging.getLogger(__name__)

#: What a writer is told about the standing rules, so the brief stays lean.
ALREADY_KNOWN: Final[str] = (
    "The agent already has these as standing rules, so leave them out of the brief: nobody "
    "is watching the run, the order sets the scope, it finishes the work instead of "
    "announcing it, it backs each claim with a result, and it reports the outcome first in "
    "the person's language. The person's own words are added to the brief verbatim. It "
    "also knows how to ask: a question that blocks it, or one the brief tells it to ask "
    "first, reaches you as a question on its job, and you answer it with "
    "workspace-orchestrate, action respond. So write what it should ask and when, not how "
    "to ask, and do not tell it to end its turn on the question."
)


def _request(order: Order) -> str:
    parts = order.person_words.strip(), order.draft.task.strip()
    return "\n".join(part for part in parts if part)


@dataclass(slots=True)
class Kit:
    """The facts for one request; see the module text."""

    kind: str = ""
    facts: repo_facts.RepoFacts = field(default_factory=repo_facts.RepoFacts)
    lenses: list[lenses.Lens] = field(default_factory=list)
    open_phrases: list[terms.OpenPhrase] = field(default_factory=list)
    glossary: list[glossary.Entry] = field(default_factory=list)
    #: The field of work and its terms for the person's phrases (``field_terms``).
    field_reading: field_terms.Reading = field(default_factory=field_terms.Reading)
    gaps: list[gaps_module.Gap] = field(default_factory=list)
    profiles: list[Profile] = field(default_factory=list)
    effort: EffortChoice | None = None
    engineering_context: str = ""
    advice: str = ""
    decisions: tuple[ProjectDecision, ...] = ()
    conflicts: tuple[DecisionConflict, ...] = ()

    @property
    def profile(self) -> Profile:
        return self.profiles[0] if self.profiles else NEUTRAL

    def decisions_current(self, order: Order) -> bool:
        """Check only the relevant choices before reusing a passed brief. Blocking."""
        current = decisions.lookup(
            order.recipient.folder, _request(order), context=order.draft.text(),
        )
        return current == (self.decisions, self.conflicts)

    def as_dict(self) -> dict[str, Any]:
        """Project evidence, glossary and optional technical advice for this request.

        Prescriptive style checklists (lenses, vague-word nags, standing-rule lectures)
        are omitted so frontier writers stay focused on facts rather than boilerplate.
        """
        out: dict[str, Any] = {}
        if self.kind:
            out["kind_of_work"] = self.kind
        out.update(self.facts.as_dict())
        if self.advice:
            out["engineering_options"] = self.advice
        if self.engineering_context:
            out["engineering_context"] = self.engineering_context
        if self.decisions:
            out["project_decisions"] = [asdict(item) for item in self.decisions]
        if self.conflicts:
            out["decision_conflicts"] = [
                {"id": hit.decision.id, "evidence": hit.evidence} for hit in self.conflicts
            ]
        if self.glossary:
            out["their_words_mean"] = [entry.as_dict() for entry in self.glossary]
        if not self.field_reading.empty:
            out["field_of_work"] = self.field_reading.as_dict()
        recipients = [profile.as_dict() for profile in self.profiles if profile is not NEUTRAL]
        if recipients:
            out["recipient"] = recipients[0] if len(recipients) == 1 else recipients
        if self.effort is not None:
            out["effort"] = self.effort.as_dict()
        return out


def _engineering(kit: Kit, order: Order, request: str, *, preparing: bool) -> None:
    """Only supplement a thin assignment. Never turn suggestions into ticket criteria."""
    from dodaios.agentic_ide.task_kind import KIND_IMPLEMENT, KIND_NEUTRAL
    from dodaios.briefs import done, engineering, settings

    if settings.current().check == "off" or kit.kind not in (KIND_IMPLEMENT, KIND_NEUTRAL):
        return
    if preparing:
        kit.engineering_context = engineering.evidence(order.recipient.folder, request)
    elif (
        order.writer in (WRITER_COMPOSER, WRITER_SYNTHESIZER)
        or len(order.draft.text()) > 500 or engineering.MARK in order.draft.text()
        or done.done_part(order.draft.task, order.draft.criteria)
    ):
        return
    # In a split request a recipient must not inherit another member's domain.
    task = order.draft.task or order.person_words
    pairs = engineering.local_pairs(task)
    kit.advice = engineering.format_notes(pairs[:2])


def build(
    order: Order,
    *,
    profiles: Sequence[Profile] = (),
    auto_effort: bool = True,
    with_draft: bool = True,
    count_words: bool = True,
    files: repo_facts.RepoFiles | None = None,
) -> Kit:
    """Gather the kit for ``order``. Blocking file work: run it off the event loop.

    ``profiles`` are the model families that will receive the brief (the
    order's own recipient when empty). ``with_draft`` says the order carries a
    written brief; a request for the kit alone carries only what the person
    wants, and an open point is then never counted as settled by it.
    ``count_words`` raises the use counters of the glossary entries found; a
    benchmark replay (``dodaios.rsi.bench.brief_world``) reads without it, and
    passes ``files``: the repository at one commit, read from git, not the folder.
    """
    kit = Kit(kind=kind_of(order))
    kit.profiles = list(profiles) or [
        profile_for(order.recipient.cli, order.recipient.model)
    ]
    said = order.person_words.strip()
    draft = order.draft.text() if with_draft else ""
    request = _request(order)
    folder = order.recipient.folder

    if files is None:
        _engineering(kit, order, request, preparing=not with_draft)
        if folder:
            kit.decisions, kit.conflicts = decisions.lookup(folder, request, context=draft)
    if folder:
        try:
            kit.glossary = glossary.lookup(folder, request, count=count_words)
        except Exception:  # noqa: BLE001 - a glossary fault never holds a brief back
            log.warning("brief kit: glossary lookup failed", exc_info=True)
    means = " ".join(entry.means for entry in kit.glossary)
    kit.field_reading = field_terms.reading_for(said, context=order.draft.task)
    # The search runs on the writer's wording, which is in the language of the
    # code. Of the person's own words only the names they spelled out join it,
    # and the names the terms of their field have in code.
    names = " ".join(f"`{name}`" for name in terms.spelled_out(said))
    search = "\n".join(part for part in (order.draft.task.strip(), means, names) if part)
    in_code = " ".join(f"`{name}`" for name in kit.field_reading.search_words())
    kit.facts = repo_facts.lookup(
        folder, search, kind=kit.kind, extra_words=in_code, files=files
    )

    named = domains.paths_in_text(draft) or [p.path for p in kit.facts.starting_points[:3]]
    kit.lenses = lenses.pick(
        request, kind=kit.kind, paths=named, frontend_roots=kit.facts.frontend_roots
    )
    kit.open_phrases = terms.open_phrases(said)
    kit.gaps = gaps_module.find(
        said,
        kind=kit.kind,
        lenses=kit.lenses,
        open_phrases=kit.open_phrases,
        facts=kit.facts,
        brief=draft,
    )
    kit.effort = choose(
        kit.profile,
        request if not draft else f"{said}\n{draft}",
        kind=kit.kind,
        files_named=len(domains.paths_in_text(draft)),
        named=order.recipient.effort,
        enabled=auto_effort,
    )
    return kit
