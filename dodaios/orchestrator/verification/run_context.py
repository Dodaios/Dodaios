"""Freeze the order before the runner can make its first edit.

Git and project command discovery run on a worker. The event loop only holds
the small set of fields the next delegated turn needs for supervision.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from dodaios.rsi.repo_identity import RepoRef

from .senior_contracts import OverlapResolution, ProjectDecision, notice

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RunContext:
    lead: str
    folder: str
    paths: tuple[str, ...] = ()
    excluded: tuple[str, ...] = ()
    intent: str = ""
    decisions: tuple[ProjectDecision, ...] = ()
    done_when: str = ""
    repo: RepoRef | None = None
    start_tree: str = ""
    commands: tuple[str, ...] = ()
    trusted: bool = False

    def bound(self) -> dict[str, Any]:
        return {
            "decisions": [asdict(d) for d in self.decisions],
            "done_when": self.done_when,
            "intent": self.intent,
            "paths": self.paths,
            "excluded": self.excluded,
        }

    def watching(self, service: Any, run_id: str, session_id: str) -> Any:
        from .live_watch import watching

        return watching(
            service, run_id=run_id, session_id=session_id, lead_session_id=self.lead,
            folder=self.folder, paths=self.paths, excluded=self.excluded,
        )


def prepare(
    service: Any,
    session: Any,
    lead: str,
    scope: OverlapResolution | None,
    ticket: Any,
    intent: str,
) -> RunContext:
    """Blocking. Never fall back to probing a remote worker's path on this host."""
    from dodaios.agent_chat.lead import lead_session_id

    from . import local_checks, recorder, workdir

    current = recorder.recorder()
    folder = scope.claim.folder if scope else ""
    cwd = str(session.cwd or "") if scope else ""
    repo = None
    start_tree = ""
    commands: tuple[str, ...] = ()
    trusted = False
    if current and cwd:
        try:
            if workdir.away(cwd):
                workdir.restore(cwd)
            repo = current.describe_checkout(cwd)
            if not repo.isolated and repo.base_sha:
                start_tree = current.snapshot(cwd)
            if repo.base_sha and Path(cwd).resolve() == Path(folder):
                trusted = folder in current.local_check_repos
                commands = local_checks.discover(folder, trusted=trusted)
        except (OSError, RuntimeError, ValueError):
            log.warning("Could not prepare delegated verification", exc_info=True)
    return RunContext(
        lead=lead or lead_session_id(service) or "",
        folder=folder,
        paths=scope.claim.paths if scope else (),
        excluded=scope.excluded if scope else (),
        intent=intent,
        decisions=getattr(ticket, "decisions", ()),
        done_when="\n".join(c.text for c in getattr(ticket, "criteria", ()))[:4000],
        repo=repo, start_tree=start_tree, commands=commands, trusted=trusted,
    )


async def post(service: Any, session_id: str, payload: dict[str, Any]) -> None:
    """Only post to an existing conversation. A closed chat never interrupts a run."""
    try:
        if session_id and await asyncio.to_thread(service.store.get_session, session_id):
            await service.post_notice(session_id, payload)
    except Exception:  # broad-except: chat service failures must not strand a delegated order
        log.warning("Could not deliver a delegated run notice", exc_info=True)


async def pushback(service: Any, decision: Any) -> None:
    from dodaios.core.delegation import current_delegation_origin

    if service is None or decision.warning is None:
        return
    origin = current_delegation_origin.get() or {}
    lead = origin.get("reply_session_id", "") or decision.order.writer_session
    await post(service, lead, notice(decision.warning))


def publish(
    service: Any, loop: asyncio.AbstractEventLoop | None, store: Any, run_id: str, *, sent: bool,
) -> None:
    """Run on the recorder thread, after a confirmed retry or a final verdict."""
    if loop is None or loop.is_closed() or not hasattr(service, "post_notice"):
        return
    from . import handoff_summary

    try:
        row = store.get(run_id)
        if not row or not row["owner_session"]:
            return
        steps = store.steps(run_id)
        if sent:
            payload = notice(handoff_summary.interventions(row, steps)[-1])
        else:
            payload = notice(handoff_summary.build(row, steps))
        loop.call_soon_threadsafe(
            _schedule_post, service, row["owner_session"], payload
        )
    except Exception:  # broad-except: a notice cannot delay the verdict listeners
        log.warning("Could not prepare a delegated run notice", exc_info=True)


def _schedule_post(service: Any, session_id: str, payload: dict[str, Any]) -> None:
    task = asyncio.create_task(post(service, session_id, payload), name="delegation-notice")
    _posts.add(task)
    task.add_done_callback(_posts.discard)


_posts: set[asyncio.Task[None]] = set()


def review_checks(steps: list[dict[str, Any]], iteration: int) -> dict[str, Any]:
    """Pass the latest check results for this output, never raw command output."""
    from . import evidence

    checks: dict[str, Any] = {}
    for step in steps:
        if step["iteration"] != iteration:
            continue
        detail = step.get("detail") or {}
        if evidence.is_step(step):
            checks["ci"] = {k: detail.get(k) for k in ("landing", "checks", "failing")}
        elif step["step"] == "local_checks":
            checks["local"] = detail.get("checks", [])
        elif step["step"] == "self_checks":
            checks["worker"] = {"passed": detail.get("passed", False)}
    return checks
