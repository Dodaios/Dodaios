"""verify_delegate: check delegated work against what it left behind.

A worker's "done" is a claim. This tool reads the evidence instead: a coding
job's diff in its folder (and the test run it recorded, if any), an artifact's
file (exists, not empty, parses), a society result's evidence refs (each one
exists). It answers ``verified`` / ``unverified`` / ``failed`` with the checks
behind the verdict. Read-only: it never runs a command, starts work or asks a
model (``dodaios.core.delegate_verify``).

Job ids it understands: the ``job_...`` id every async hand-off returns (the jobs ledger,
``dodaios/orchestrator/jobs.py``), and the raw forms of the same work:

* ``coding:<pane history id>[:...]`` or ``pane:<id>`` — a coding pane's submission
* ``society:<event id>`` — an assignment to a named agent
* ``artifact:<file path>`` (or a bare file path) — a produced file
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from dodaios.core.delegate_verify import DelegateRecord, Verification, verify_record
from dodaios.core.protocols import ExecutionContext, ToolResult

log = logging.getLogger(__name__)

Resolved = DelegateRecord | Verification | str

#: ``prefix -> async resolver(rest) -> DelegateRecord | Verification | str`` (a ``str`` is
#: the reason the job cannot be resolved). A new kind of work plugs in here.
_RESOLVERS: dict[str, Callable[[str], Awaitable[Resolved]]] = {}


def register_resolver(prefix: str, resolver: Callable[[str], Awaitable[Resolved]]) -> None:
    _RESOLVERS[prefix] = resolver


def read_git(args: list[str], cwd: Path) -> str | None:
    """The read-only git call the coding checks use (``agentic_ide.git_local.git_out``)."""
    from dodaios.agentic_ide.git_local import git_out

    return git_out(args, cwd)


async def _resolve_coding(job_id: str, rest: str) -> DelegateRecord | str:
    from dodaios.agentic_ide.session import get_registry

    history_id = rest.split(":", 1)[0]
    found = get_registry().find_terminal("pane:" + history_id)
    if found is None:
        return "The coding pane is closed, so its folder cannot be read."
    owner, term = found
    cwd = getattr(term, "folder", "") or getattr(owner, "folder", "")
    if getattr(term, "computer_id", ""):
        return "This coding pane runs on another computer; its folder cannot be read here."
    return DelegateRecord(
        job_id,
        "coding",
        cwd=str(cwd or ""),
        test_command=str(getattr(term, "test_command", "") or ""),
        test_result=str(getattr(term, "test_result", "") or ""),
    )


async def _resolve_society(job_id: str, rest: str) -> DelegateRecord | str:
    from dodaios.society.delegation_wait import result_for
    from dodaios.society.runtime import current_runtime

    runtime = current_runtime()
    if runtime is None:
        return "The agent society is not running."
    request = await runtime.store.get_event(rest)
    if request is None:
        return "No such assignment on the board."
    result = await result_for(runtime.store, request)
    if result is None:
        return "The agent has not reported a result yet; there is nothing to verify."
    refs = [str(ref) for ref in (result.get("evidence") or [])]
    found: set[str] = set()
    for ref in refs:
        bare = ref.strip().removeprefix("event:")
        if re.fullmatch(r"[0-9a-fA-F]{32}", bare) and await runtime.store.get_event(bare):
            found.add(bare)
    return DelegateRecord(
        job_id, "society", evidence=refs, event_exists=lambda ref: ref in found
    )


async def _resolve_artifact(job_id: str, rest: str) -> DelegateRecord | str:
    return DelegateRecord(job_id, "artifact", artifact_path=rest)


def _find_artifact_file(name: str, since_ms: int) -> str:
    """The newest deliverable called ``name`` a mission wrote after ``since_ms``."""
    from dodaios.core.paths import repo_root, resolve_readable_outputs_roots

    best: tuple[float, str] = (0.0, "")
    for root in resolve_readable_outputs_roots(repo_root()):
        if not root.is_dir():
            continue
        for page in root.glob(f"*/tasks/*/artifacts/files/**/{name}"):
            try:
                mtime = page.stat().st_mtime
            except OSError as exc:
                log.debug("verify_delegate: cannot stat %s: %s", page, exc)
                continue
            if mtime * 1000 >= since_ms and mtime > best[0]:
                best = (mtime, str(page))
    return best[1]


class _ThreadVerification(Verification):
    """Keep the three-state tool verdict and the more specific run verdict distinct."""

    def __init__(self, result: Verification, handoff: dict[str, Any]) -> None:
        super().__init__(result.job_id, result.kind, result.verdict, result.summary, result.checks)
        self.handoff = handoff

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "handoff": self.handoff}


def _thread_result(job_id: str, state: str) -> Verification | None:
    from dodaios.briefs.acceptance import with_done_when
    from dodaios.orchestrator.verification.senior_contracts import notice
    from dodaios.orchestrator.verification.verdict import for_job_with_handoff

    recorded, card = for_job_with_handoff(job_id)
    if state == "done":
        judged: Verification | None = with_done_when(job_id, recorded)
    elif recorded and card and (
        recorded.verdict == "failed" or card.verdict in ("superseded", "needs_decision")
    ):
        judged = recorded
    else:
        return None
    if not card or not judged:
        return judged
    # Confirming the brief's individual points cannot resolve a failed review
    # or turn the agent's own checks into independent evidence.
    if judged.verdict == "verified" and recorded and judged is not recorded:
        judged.verdict = recorded.verdict
        judged.summary = recorded.summary + " " + judged.summary
    return _ThreadVerification(judged, notice(card))


def _plan_result(job_id: str, state: str) -> Verification | None:
    from dodaios.orchestrator.async_tools import read_result

    saved = read_result(job_id) or {}
    result = saved.get("output")
    card = result.get("handoff") if isinstance(result, dict) else None
    if not isinstance(card, dict) or card.get("run_id") != job_id:
        return None
    # The combined checks are the reviewing worker's, even after an independent child check.
    detail = " ".join(str(item) for item in card.get("needs_user_call") or ())
    judged = Verification(
        job_id, "coding", "failed" if state == "failed" else "unverified",
        detail or "The combined result has no independent CI confirmation.",
    )
    return _ThreadVerification(judged, card)


def _coding_result(job: Any) -> Verification | None:
    if job.kind == "async_tool" and job.target == "coding_plan":
        return _plan_result(job.id, job.state)
    if job.kind == "ide_submission" and job.target.startswith("thread:"):
        return _thread_result(job.id, job.state)
    return None


async def _resolve_ledger(job_id: str) -> Resolved:
    from dodaios.orchestrator import jobs

    job = await asyncio.to_thread(lambda: jobs.get_ledger().get(job_id))
    if job is None:
        return "No such job in the ledger."
    if not job.settled:
        return f"The job is still {job.state}; there is nothing to verify yet."
    if job.kind in ("async_tool", "ide_submission"):
        recorded = await asyncio.to_thread(_coding_result, job)
        if recorded:
            return recorded
    if job.state == "failed":
        return Verification(
            job_id,
            job.kind,
            "failed",
            "The job itself ended as failed: " + (job.error or job.summary or "no reason recorded"),
        )
    if job.state != "done":
        return f"The job ended as {job.state}: " + (job.summary or job.error or "no detail")
    if job.kind == "ide_submission" and job.target.startswith("pane:"):
        record = await _resolve_coding(job_id, job.target.removeprefix("pane:"))
        if isinstance(record, DelegateRecord):
            record.test_command = str(job.meta.get("test_command") or record.test_command)
            record.test_result = str(job.meta.get("test_result") or record.test_result)
        return record
    if job.kind == "society_assignment" and job.meta.get("event_id"):
        return await _resolve_society(job_id, str(job.meta["event_id"]))
    if job.kind == "artifact":
        name = str(job.meta.get("artifact_file") or "")
        if name:
            path = await asyncio.to_thread(_find_artifact_file, name, job.created_ms)
            if path:
                return DelegateRecord(job_id, "artifact", artifact_path=path)
            return f"The artifact file {name} was not found in the mission outputs."
        if job.result_ref.startswith("artifact:"):
            return "A living page has no file to check; open it in the Artifacts section."
    return f"A {job.kind} job has nothing to verify from the ledger; read its result instead."


async def resolve(job_id: str) -> Resolved:
    if job_id.startswith("job_"):
        return await _resolve_ledger(job_id)
    prefix, _, rest = job_id.partition(":")
    custom = _RESOLVERS.get(prefix)
    if custom is not None:
        return await custom(rest)
    if prefix in ("coding", "pane") and rest:
        return await _resolve_coding(job_id, rest)
    if prefix == "society" and rest:
        return await _resolve_society(job_id, rest)
    if prefix == "artifact" and rest:
        return await _resolve_artifact(job_id, rest)
    if len(job_id) > 2 and (job_id[1:3] in (":\\", ":/") or job_id.startswith(("/", "~"))):
        return await _resolve_artifact(job_id, job_id)
    return (
        "Unknown job id. Use coding:<pane id>, society:<event id> or artifact:<file path>."
    )


class VerifyDelegateTool:
    read_only = True

    name = "verify_delegate"
    risk_tier = "safe"
    description = (
        "Check delegated work against the evidence it left behind, instead of trusting the "
        "worker's own report. Takes the job_... id a hand-off returned. Coding job "
        "(coding:<pane id>): the diff in its folder plus the "
        "test run it recorded. Artifact (artifact:<file path>): the file exists, is not empty "
        "and parses. Society result (society:<event id>): every listed evidence ref exists. "
        "Returns verified / unverified / failed with the checks. A recorded coding thread also "
        "returns its handoff. local_verified means the app ran checks locally, self_checked "
        "means only the agent ran them. Read-only."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "job_id": {
                "type": "string",
                "description": "The job_... id a hand-off returned, or coding:<pane id>, "
                "society:<event id>, "
                "artifact:<file path>.",
            },
        },
        "required": ["job_id"],
    }

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        job_id = str(args.get("job_id") or "").strip()
        if not job_id:
            return ToolResult(success=False, output=None, error="job_id is empty")
        try:
            record = await resolve(job_id)
            if isinstance(record, Verification):
                return ToolResult(success=True, output=record.to_dict())
            if isinstance(record, str):
                return ToolResult(
                    success=True,
                    output={"job_id": job_id, "verdict": "unverified", "summary": record},
                )
            verification = await asyncio.to_thread(verify_record, record, git_out=read_git)
        except Exception as exc:  # broad-except: a broken check is reported, never a crash
            log.warning("verify_delegate failed for %s", job_id, exc_info=True)
            return ToolResult(success=False, output=None, error=f"Verification failed: {exc}")
        return ToolResult(success=True, output=verification.to_dict())
