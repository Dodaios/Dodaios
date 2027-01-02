"""What the record says about a delegated coding run, as a delegate verdict.

``verify_delegate`` answers ``verified`` / ``unverified`` / ``failed`` for a job.
For a coding thread the evidence is the run's record: how its turn ended, what
the output scan found, and what the repository's checks say about the commit
the run left behind.

* ``failed``: the turn failed, the scan found a weakened check or an off-limits
  change, or the checks on the run's commit fail.
* ``verified``: the turn ended well, the scan found nothing at all, the work
  area held nothing beyond the commit, and the checks on that commit (for
  merged work: on the merge commit) pass. A recorded ``local_verified``
  instead names the checks the app ran on the local tree, without claiming CI.
* ``unverified``: everything else. A clean scan alone does not prove the change
  works. A run the record judged ``self_checked`` (no repository checks, a
  clean scan, and the agent's own checks passed) is ``unverified`` here too,
  and the summary says exactly what it rests on.
"""

from __future__ import annotations

import logging
from typing import Any

from dodaios.core.delegate_verify import Check, Verification

from . import driver, evidence, gates
from .senior_contracts import SeniorHandoffSummary
from .store import ENDED

__all__ = ["for_job", "for_job_with_handoff", "from_run"]

log = logging.getLogger(__name__)

_SHOWN = 3


def _scan_check(gate: dict[str, Any] | None) -> Check:
    if gate is None:
        return Check("output_scan", None, "the output was not scanned")
    detail = gate.get("detail") or {}
    status = str(detail.get("status") or gate.get("status") or "")
    size = (
        f"{detail.get('files', 0)} file(s), "
        f"+{detail.get('added', 0)}/-{detail.get('deleted', 0)}"
    )
    if status == gates.VIOLATIONS:
        shown = [
            f"{f.get('rule')} {f.get('path')}: {f.get('note')}"
            for f in (detail.get("findings") or [])
            if f.get("severity") == "violation"
        ][:_SHOWN]
        return Check("output_scan", False, "; ".join(shown) or "a check was weakened")
    if status in (gates.UNATTRIBUTED, gates.UNREADABLE):
        return Check("output_scan", None, str(detail.get("reason") or status))
    if status == gates.FINDINGS:
        points = [
            f"{f.get('rule')} {f.get('path')}: {f.get('note')}"
            for f in (detail.get("findings") or [])
            if f.get("severity") == "ambiguous"
        ][:_SHOWN]
        return Check(
            "output_scan", True,
            f"{size}; no weakened check on its face, "
            f"{detail.get('ambiguous', 0)} point(s) to look at"
            + (f" ({'; '.join(points)})" if points else ""),
        )
    return Check("output_scan", True, f"{size}; no weakened check, no off-limits path")


def _checks_check(found: dict[str, Any] | None) -> Check:
    """What the repository's checks say about the commit the run left behind."""
    if found is None:
        return Check("checks", None, "no independent test evidence was read for this run")
    detail = found.get("detail") or {}
    landing = str(detail.get("landing") or "")
    checks = str(detail.get("checks") or "")
    reason = str(detail.get("reason") or landing or "nothing is known about the commit")
    if checks == evidence.PASSING:
        return Check("checks", True, f"{reason}; they pass")
    if checks == evidence.FAILING:
        names = ", ".join(detail.get("failing") or []) or "see the pull request"
        return Check("checks", False, f"{reason}; failing: {names}")
    if checks == evidence.RUNNING:
        return Check("checks", None, f"{reason}; they still run")
    if landing in (evidence.PUSHED, evidence.PR_OPEN, evidence.MERGED):
        return Check("checks", None, f"{reason}; the commit has no checks")
    return Check("checks", None, reason)


def _local_check(
    run: dict[str, Any], scan: dict[str, Any], steps: list[dict[str, Any]]
) -> Check | None:
    step = next((s for s in reversed(steps) if s.get("step") == "local_checks"), None)
    if not step:
        return None
    results = (step.get("detail") or {}).get("checks") or []
    failed, decision = driver.local_result(run, scan, results)
    if failed:
        return Check("local_checks", False, "local checks failed: " + ", ".join(failed))
    if decision is None:
        return Check("local_checks", None, "no local check ran")
    passed = decision.verdict == driver.LOCAL_VERIFIED
    return Check("local_checks", True if passed else None, decision.reason)


def from_run(run: dict[str, Any], steps: list[dict[str, Any]]) -> Verification:
    """The verdict the record of ``run`` supports."""
    job_id = str(run.get("run_id") or "")
    if run.get("state") != ENDED:
        return Verification(
            job_id, "coding", "unverified", "The run's end is not on record.",
            [Check("turn", None, f"the run is {run.get('state') or 'unknown'}")],
        )
    judged = str(run.get("verdict") or "")
    if judged in (driver.SUPERSEDED, driver.NEEDS_DECISION):
        # Nobody's result, or a question: neither is a claim that could hold.
        reason = str(run.get("verdict_reason") or judged)
        said = "The run was not judged" if judged == driver.SUPERSEDED else "The agent asks"
        return Verification(
            job_id, "coding", "unverified", f"{said}: {reason}.",
            [Check("turn", None, reason)],
        )
    steps = [s for s in steps if s.get("iteration", 0) == run.get("iteration", 0)]
    if judged == driver.SELF_CHECKED:
        own = next(
            (step for step in reversed(steps) if step.get("step") == "self_checks"), None
        )
        detail = (own or {}).get("detail") or {}
        ran = "; ".join(
            f"{r.get('kind')}: {r.get('command')}" for r in detail.get("runs") or []
        ) or "none recorded"
        return Verification(
            job_id, "coding", "unverified",
            "Not verified by the app. It rests only on the agent's own checks, read from "
            f"its turn and not run again ({ran}), on a scan that found nothing, and on no "
            "repository checks: " + str(run.get("verdict_reason") or "") + ".",
            [
                Check("turn", True, "the thread's turn ended as done"),
                Check("output_scan", True, "the scan found nothing"),
                Check("own_checks", True, f"the agent's own checks passed: {ran}"),
                Check("checks", None, "no repository checks could be read"),
            ],
        )
    return _judged(run, steps, job_id, judged)


def _judged(
    run: dict[str, Any], steps: list[dict[str, Any]], job_id: str, judged: str
) -> Verification:
    turn = str(run.get("turn_status") or "")
    checks = [Check("turn", turn == "done", f"the thread's turn ended as {turn or 'unknown'}")]
    gate = next((step for step in reversed(steps) if step.get("step") == "gates"), None)
    checks.append(_scan_check(gate))
    found = next((step for step in reversed(steps) if evidence.is_step(step)), None)
    checks.append(_checks_check(found))
    scan = (gate or {}).get("detail") or {}
    local = _local_check(run, scan, steps)
    if local is not None:
        checks.append(local)
    failed = next((check for check in checks if check.ok is False), None)
    if failed:
        return Verification(
            job_id, "coding", "failed", "The claim does not hold: " + failed.detail, checks
        )
    reason = str(run.get("verdict_reason") or judged)
    if judged == driver.FAILED:
        return Verification(job_id, "coding", "failed", reason, checks)
    if judged == driver.UNVERIFIED:
        return Verification(job_id, "coding", "unverified", reason, checks)
    if judged == driver.LOCAL_VERIFIED:
        if local and local.ok:
            return Verification(
                job_id, "coding", "verified",
                f"Verified locally by the app (local_verified). {local.detail}. "
                "This does not establish a CI pass.", checks,
            )
        return Verification(
            job_id, "coding", "unverified", "Missing local evidence for this output.", checks,
        )
    return _ci_verdict(job_id, scan, checks)


def _ci_verdict(job_id: str, scan: dict[str, Any], checks: list[Check]) -> Verification:
    if all(check.ok for check in checks[:3]):
        if str(scan.get("status") or "") != gates.CLEAN:
            hold = "the scan left points someone has to look at"
        elif not scan.get("committed"):
            hold = "the work area holds changes beyond the commit the checks ran on"
        else:
            return Verification(
                job_id, "coding", "verified",
                "The turn ended well, the scan found nothing, and the repository's checks "
                "pass on the commit the run left behind.",
                checks,
            )
        return Verification(
            job_id, "coding", "unverified", f"The checks pass, but {hold}.", checks
        )
    return Verification(
        job_id, "coding", "unverified",
        "Nothing contradicts the result, but nothing proves it works either: "
        + next(check.detail for check in checks if check.ok is None) + ".",
        checks,
    )


def for_job(job_id: str) -> Verification | None:
    """The verdict for a thread job, or ``None`` when no run is on record for it."""
    return for_job_with_handoff(job_id)[0]


def for_job_with_handoff(
    job_id: str,
) -> tuple[Verification | None, SeniorHandoffSummary | None]:
    """Build both views from the same iteration and evidence."""
    from .recorder import recorder

    current = recorder()
    if current is None:
        return None, None
    try:
        run = current.store.get(job_id)
        if run is None:
            return None, None
        steps = current.store.steps(job_id)
        answer = from_run(run, steps)
    except Exception:  # noqa: BLE001 - an unreadable record leaves the tool's own answer
        log.warning("verification verdict: record of %s unreadable", job_id, exc_info=True)
        return None, None
    if run.get("state") != ENDED:
        return answer, None
    try:
        from . import handoff_summary

        return answer, handoff_summary.build(run, steps)
    except (KeyError, ValueError, TypeError, AttributeError):
        log.warning("verification verdict: handoff of %s unavailable", job_id, exc_info=True)
        return answer, None
