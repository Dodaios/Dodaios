"""One resumable, read-only research step at a time until a build order is justified.

Its second kind of investigation is the opportunity round (:mod:`.opportunities`):
capabilities the project does not have yet, from outside its code. It takes the
slot of a discovery when one is due.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any, Final

from loguru import logger

from . import explore, sources
from . import investigate as inv
from . import opportunities as opp
from .context import Deps
from .store import Investigation, Project, Proposal, new_id, now_ms
from .words import lang_of

ReadSources = Callable[[str], Awaitable[list[dict[str, Any]]]]
#: This many words in a row are a quote of a team message, not a mention of its subject.
_QUOTE_WORDS: Final[int] = 6


def _own(proposal: Proposal) -> bool:
    """Not drawn from team talk, or approved by the person since."""
    return proposal.source != "signal" or proposal.sealed


def repeats(draft: Any, team: list[str]) -> bool:
    """Does the model's answer quote a team message? Those are never stored."""

    def runs(text: str) -> set[tuple[str, ...]]:
        words = re.findall(r"\w+", text.casefold())
        return {tuple(words[i : i + _QUOTE_WORDS]) for i in range(len(words) - _QUOTE_WORDS + 1)}

    said = runs(json.dumps(draft, ensure_ascii=False))
    return any(said & runs(line) for line in team)


class Research:
    def __init__(
        self,
        deps: Deps,
        *,
        read: ReadSources = sources.passages,
        occupied_seats: Callable[[], set[str]] | None = None,
    ) -> None:
        self.deps = deps
        self.store = deps.store
        self.read = read
        self.occupied_seats = occupied_seats
        #: The second kind of investigation; it reads what ``self.read`` reads at the time.
        self.opportunities = opp.Opportunities(
            deps, read=lambda subject: self.read(subject), occupied_seats=occupied_seats
        )

    async def ask(self, instruction: str, data: Any) -> dict[str, Any]:
        config = self.deps.config()
        return await inv.answer(
            config, instruction, data, lang_of(config), occupied_seats=self.occupied_seats
        )

    async def discover(
        self, project: Project, rev: str, threads: list[str], team: list[str]
    ) -> None:
        earlier = self.store.investigations(project.key)
        proposals = self.store.proposals(project=project.key, limit=60)
        signature = inv.fingerprint(rev, threads, [p.title for p in proposals])
        # A newly read team signal warrants another look at this project.
        key = f"research.empty.{project.key}"
        if (
            not team
            and self.store.meta(key) == signature
            and now_ms() - project.explored_ms < 6 * 3_600_000
        ):
            return
        # What came from team talk waits for the person in every mode. A round without team
        # talk is not shown it, or a follow-up question would start without them.
        known = [p.title for p in proposals if team or _own(p)]
        told = [x for x in earlier if team or not x.data.get("from_team")]
        brief = await asyncio.to_thread(self.deps.brief, project.folder, project.repo)
        context = explore.explore_prompt(
            brief=brief.render(),
            threads=threads,
            known=known,
            team=team,
            lessons=[x["text"] for x in self.store.lessons(project.key, limit=12)],
        )
        outside_in = bool(
            self.store.meta(key) or (earlier and not earlier[0].data.get("outside_in"))
        )
        subject = ""
        readings: list[dict[str, Any]] = []
        if outside_in:
            selection = await self.ask(
                inv.SELECT_SUBJECT,
                {
                    "project": context,
                    "subjects": sources.SUBJECTS,
                    "recent_subjects": [item.data.get("subject") for item in earlier[:8]],
                },
            )
            subject = inv.text_field(selection, "subject")
            if subject in sources.SUBJECTS:
                readings = await self.read(subject)
        draft = await self.ask(
            inv.QUESTION,
            {
                "context": context,
                "subjects": sources.SUBJECTS,
                "earlier": [
                    {
                        "question": x.question,
                        "finding": x.data.get("finding"),
                        "outcome": x.data.get("result"),
                    }
                    for x in told
                ],
                "outside_in": outside_in,
                "public_readings": readings,
            },
        )
        if self.open_question(project, rev, threads, team, draft, subject, readings, outside_in):
            self.store.set_meta(key, "")
            return
        self.store.set_meta(key, signature)
        self.store.set_project(project.key, explored_ms=now_ms())

    def open_question(
        self,
        project: Project,
        rev: str,
        threads: list[str],
        team: list[str],
        draft: dict[str, Any],
        subject: str,
        readings: list[dict[str, Any]],
        outside_in: bool,
    ) -> bool:
        if repeats(draft, team):
            logger.info("folio: a question that quotes the team's messages was dropped")
            return False
        question = inv.text_field(draft, "question", 240)
        keywords = inv.terms(draft.get("terms"))
        if question and keywords and inv.text_field(draft, "reason"):
            subject = subject or inv.text_field(draft, "subject")
            data = {
                "reason": inv.text_field(draft, "reason"),
                "terms": keywords,
                "basis": inv.fingerprint(
                    rev,
                    [
                        t
                        for t in threads
                        if any(term.casefold() in t.casefold() for term in keywords)
                    ],
                    [r["text"] for r in readings if r["text"]],
                ),
                "outside_in": outside_in,
                "subject": subject
                if subject in sources.SUBJECTS
                else ("software engineering" if outside_in else ""),
                "sources": readings,
                "from_team": bool(team) or draft.get("from_team") is True,
            }
            return self.store.start_investigation(
                Investigation(new_id(), project.key, question, rev, "inspect", data)
            )
        return False

    async def scope_legacy(self, item: Investigation) -> None:
        result = await self.ask(
            "Return terms, an array of specific implementation identifiers and search literals "
            "to check this proposed capability. Optionally select a relevant public subject.",
            {"question": item.question, "prior": item.data["prior"], "subjects": sources.SUBJECTS},
        )
        item.data["terms"] = inv.terms(result.get("terms"))
        subject = inv.text_field(result, "subject")
        item.data["subject"] = subject if subject in sources.SUBJECTS else ""
        self.store.advance_investigation(item, "inspect" if item.data["terms"] else "unknown")

    async def inspect(self, project: Project, item: Investigation, rev: str) -> None:
        item.data["checked"] = rev
        item.data["local"] = await asyncio.to_thread(inv.evidence, project, rev, item.data["terms"])
        item.data["work"] = await self.open_work(project)
        needs_sources = item.data["subject"] and not item.data.get("sources")
        self.store.advance_investigation(item, "sources" if needs_sources else "compare")

    async def open_work(self, project: Project) -> list[str]:
        host = self.deps.host() if project.repo else None
        if host is None:
            return []
        try:
            snapshot = await asyncio.to_thread(host.snapshot, project.repo)
        except Exception as exc:  # noqa: BLE001  # broad-except: local evidence remains available
            logger.info("folio: open project work unavailable ({})", type(exc).__name__)
            return ["Open issues and pull requests could not be checked."]
        return [entry.title for entry in (*snapshot.pulls, *snapshot.issues)][:80]

    async def compare(self, item: Investigation) -> None:
        data = item.data
        records = data["local"] + [
            {"ref": r["url"], "text": r["text"]} for r in data.get("sources", []) if r["text"]
        ]
        decision = await self.ask(
            inv.DECIDE,
            {
                "question": item.question,
                "reason": data["reason"],
                "open": data.get("next", ""),
                "history": data.get("history", []),
                "open_work": data.get("work", []),
                "work": [
                    p.title
                    for p in self.store.proposals(project=item.project, limit=40)
                    if data.get("from_team") or _own(p)
                ],
                "evidence": records,
            },
        )
        refs = inv.verified_refs(decision.get("references"), records)
        data["references"] = refs
        reason = inv.text_field(decision, "reason")
        data["finding"] = reason
        if decision.get("decision") == "close" and reason and refs:
            self.store.advance_investigation(item, "closed")
            return
        data["decision"] = decision
        local = {r["ref"] for r in data["local"]}
        cited = {r["ref"] for r in refs}
        if (
            decision.get("decision") == "build"
            and reason
            and local & cited
            and (not data["subject"] or cited - local)
            and inv.build_order(item, decision)
        ):
            self.store.advance_investigation(item, "verify")
            return
        self.refine(item, decision)

    def refine(self, item: Investigation, result: dict[str, Any]) -> None:
        data = item.data
        keywords = inv.terms(result.get("terms"))
        data["attempts"] = data.get("attempts", 0) + 1
        data["next"] = inv.text_field(result, "next") or inv.text_field(result, "reason")
        if keywords and keywords != data["terms"] and data["attempts"] <= 3:
            data["terms"] = keywords
            self.store.advance_investigation(item, "inspect")
        else:
            self.store.advance_investigation(item, "unknown")

    async def verify(self, project: Project, item: Investigation) -> None:
        data = item.data
        verdict = await self.ask(
            inv.VERIFY,
            {
                "question": item.question,
                "decision": data["decision"],
                "local": data["local"],
                "sources": data.get("sources", []),
                "references": data["references"],
            },
        )
        data["review"] = inv.text_field(verdict, "reason")
        if verdict.get("supported") is not True or not data["review"]:
            self.refine(item, verdict)
            return
        data["baseline"] = await asyncio.to_thread(
            inv.measure, project, data["checked"], data["decision"].get("metric")
        )
        self.store.advance_investigation(item, "ready")

    async def outcome(self, project: Project, item: Investigation) -> bool:
        proposal = self.store.proposal(item.proposal)
        if not proposal or proposal.state in ("proposed", "queued", "running", "review"):
            return False
        run = self.store.run(proposal.run) if proposal.run else None
        if proposal.state != "merged" or run is None:
            self.store.advance_investigation(item, "closed")
            return True
        data = item.data
        decision = data["decision"]
        from .impact import compare_scenario, landed_revision

        head = await asyncio.to_thread(landed_revision, self.deps, project, run)

        metric = decision.get("metric")
        after: float | None = await asyncio.to_thread(inv.measure, project, head, metric)
        before = data.get("baseline")
        if isinstance(metric, dict) and metric.get("scenario"):
            before, after = await asyncio.to_thread(
                compare_scenario, project, data["checked"], head, metric
            )
        if before is None or after is None:
            self.store.advance_investigation(item, "unknown")
            return True
        improved = after > before if metric["direction"] == "more" else after < before
        data["result"] = {
            "before": before,
            "after": after,
            "improved": improved,
            "path": metric.get("scenario") or metric["path"],
            "head": head,
        }
        follow = inv.text_field(decision, "next")
        if improved and follow:
            data.setdefault("history", []).append(
                {"proposal": item.proposal, "result": data["result"], "next": follow}
            )
            data["large"] = proposal.size == "large"
            data["level"] = max(proposal.level, data.get("level", 1))
            data["next"] = follow
            data["attempts"] = 0
            self.store.advance_investigation(item, "inspect")
        else:
            self.store.advance_investigation(item, "measured")
        return True

    async def step(
        self,
        project: Project,
        threads: list[str],
        *,
        room: int,
        team: Callable[[], Awaitable[list[str]]],
    ) -> None:
        rev = await asyncio.to_thread(inv.revision, project)
        if not rev:
            return
        for item in reversed(self.store.investigations(project.key, active=True)):
            data = item.data
            if item.state == "scope":
                await self.scope_legacy(item)
                return
            if item.state == "building":
                if await self.outcome(project, item):
                    return
                continue
            if data.get("base_ref"):
                rev = await asyncio.to_thread(inv.revision, project, data["base_ref"])
                if not rev:
                    return
            if item.state == "inspect" or data.get("checked") != rev:
                await self.inspect(project, item, rev)
            elif item.state == "sources":
                data["sources"] = await self.read(data["subject"])
                self.store.advance_investigation(item, "compare")
            elif item.state == "compare":
                await self.compare(item)
            elif item.state == "verify":
                await self.verify(project, item)
            elif item.state == "ready":
                if room <= 0:
                    continue
                proposal = inv.build_order(item, data["decision"])
                if proposal:
                    self.store.advance_investigation(item, "building", proposal)
            return
        for proposal in self.store.proposals(project=project.key, states=("proposed",)):
            if proposal.dedupe.startswith("idea:") and self.store.adopt_idea(proposal, rev):
                return
        if await self.opportunities.step(project, threads, room=room):
            return
        await self.discover(project, rev, threads, await team())


def for_page(item: Investigation) -> dict[str, Any]:
    """Expose the supporting passages, not entire search results or private model inputs."""
    data = item.data
    options = data.get("decision", {}).get("options", [])
    return {
        "id": item.id,
        "project": item.project,
        "question": item.question,
        "state": item.state,
        "why": data.get("reason", ""),
        "finding": data.get("finding", ""),
        "next": data.get("next", ""),
        "review": data.get("review", ""),
        "revision": data.get("checked", item.revision),
        "proposal": item.proposal,
        "options": [s for s in options if isinstance(s, str)] if isinstance(options, list) else [],
        "references": data.get("references", []),
        "result": data.get("result"),
        "unread": [row["url"] for row in data.get("sources", []) if not row["text"]],
    }
