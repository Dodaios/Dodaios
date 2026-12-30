"""The lead's handoff, reconstructed from one run's append-only steps.

Only a sent order counts as an intervention. Its cause belongs to the output
it challenged. Only the last output can supply evidence about the result.
"""

from __future__ import annotations

from typing import Any

from dodaios.core.redact import redact_secrets

from . import driver, evidence, gates, prompts
from .senior_contracts import IntentFinding, Intervention, LocalCheckResult, SeniorHandoffSummary
from .store import ENDED

Row = dict[str, Any]


def _line(text: str) -> str:
    value = " ".join(redact_secrets(text).split())
    return value if len(value) <= 240 else value[:239] + "…"


def _output(steps: list[Row], iteration: int) -> dict[str, Row]:
    # The last reading replaces earlier CI results for this output.
    return {
        "evidence" if evidence.is_step(step) else step["step"]: step.get("detail") or {}
        for step in steps if step.get("iteration", 0) == iteration
    }


def _checks(output: dict[str, Row]) -> tuple[LocalCheckResult, ...]:
    checks = output.get("local_checks", {}).get("checks") or []
    results: list[LocalCheckResult] = []
    for check in checks:
        if not isinstance(check, dict) or not check.get("command"):
            continue
        status = check.get("status")
        code = check.get("exit_code")
        if status == "passed" and (type(code) is not int or code != 0):
            status = "error"
        results.append(LocalCheckResult(
            check["command"], code, check.get("duration_ms", 0), status or "error",
            _line(check.get("reason") or ""),
        ))
    return tuple(results)


def _objections(output: dict[str, Row]) -> tuple[IntentFinding, ...]:
    review = output.get("review", {})
    if review.get("verdict") != "object":
        return ()
    return tuple(
        IntentFinding(f["file"], f["line"], _line(f["problem"]), _line(f.get("fix") or ""))
        for f in review.get("findings") or []
        if f.get("file") and isinstance(f.get("line"), int) and f["line"] > 0 and f.get("problem")
    )


def interventions(run: Row, steps: list[Row]) -> tuple[Intervention, ...]:
    sent: list[Intervention] = []
    for step in steps:
        if step.get("step") != "follow_up_sent":
            continue
        iteration = step.get("iteration", 0)
        template = step.get("status", "")
        output = _output(steps, iteration)
        violations = [
            f for f in output.get("gates", {}).get("findings") or []
            if f.get("severity") == "violation" and template == prompts.T2
        ]
        checks: tuple[str, ...] = ()
        if template == prompts.T1:
            checks = tuple(output.get("evidence", {}).get("failing") or ()) or tuple(
                check.command for check in _checks(output) if check.status == "failed"
            )
        sent.append(Intervention(
            run["run_id"], run.get("session_id", ""), iteration, template,
            rules=tuple(dict.fromkeys(f["rule"] for f in violations if f.get("rule"))),
            paths=tuple(dict.fromkeys(f["path"] for f in violations if f.get("path"))),
            checks=checks,
            findings=_objections(output) if template == prompts.T3 else (),
        ))
    return tuple(sent)


def _verdict(run: Row, output: dict[str, Row]) -> str:
    """Never promote an incomplete record, even if a run column survived a retry."""
    verdict = run.get("verdict")
    if run.get("state") != ENDED or verdict not in driver.VERDICTS:
        return driver.UNVERIFIED
    if verdict in (driver.FAILED, driver.NEEDS_DECISION, driver.SUPERSEDED, driver.UNVERIFIED):
        return str(verdict)
    scan = output.get("gates", {})
    ci = output.get("evidence", {})
    if run.get("turn_status") != "done" or scan.get("status") != gates.CLEAN:
        return driver.UNVERIFIED
    if "review_intent" in output or "review" in output:
        if output.get("review", {}).get("verdict") != "approve":
            return driver.UNVERIFIED
    results = output.get("local_checks", {}).get("checks") or []
    failed, local = driver.local_result(run, scan, results)
    if ci.get("checks") == evidence.FAILING or failed:
        return driver.UNVERIFIED
    if verdict == driver.VERIFIED:
        proven = scan.get("committed") and ci.get("checks") == evidence.PASSING
        return driver.VERIFIED if proven else driver.UNVERIFIED
    if verdict == driver.LOCAL_VERIFIED and local and local.verdict == driver.LOCAL_VERIFIED:
        return driver.LOCAL_VERIFIED
    if verdict == driver.SELF_CHECKED and output.get("self_checks", {}).get("passed"):
        return driver.SELF_CHECKED
    return driver.UNVERIFIED


def _change(scan: Row, paths: tuple[str, ...], commit: str, verdict: str) -> str:
    files = int(scan.get("files") or len(paths))
    if paths:
        change = ", ".join(paths[:3])
        if files > 3:
            change += f" and {files - 3} more"
    elif files:
        change = f"{files} file(s) changed"
    elif scan.get("status") == gates.CLEAN and "files" in scan:
        change = "No file changes"
    else:
        change = "No attributable diff recorded"
    if commit:
        change += f" at {commit[:12]}"
    outcome = {
        driver.LOCAL_VERIFIED: "Verified locally",
        driver.SELF_CHECKED: "Checked by the agent",
        driver.NEEDS_DECISION: "Awaiting a decision",
    }.get(verdict, verdict.capitalize())
    return f"{_line(change)} · {outcome}"


def _sent_back(order: Intervention) -> str:
    issues = (*order.rules, *order.paths, *order.checks, *(
        f"{f.file}:{f.line} {f.problem}" for f in order.findings
    ))
    return _line("Sent back for " + (", ".join(issues) or order.template))


def _needs(run: Row, verdict: str, output: dict[str, Row]) -> tuple[str, ...]:
    reason = _line(str(run.get("verdict_reason") or ""))
    if verdict != run.get("verdict"):
        reason = "The final output has incomplete evidence."
    fallback = {
        driver.FAILED: "The run failed.",
        driver.NEEDS_DECISION: "The agent needs a decision.",
        driver.SUPERSEDED: "The run was superseded and left unjudged.",
        driver.UNVERIFIED: "The result remains unverified.",
    }
    needs: list[str] = []
    if verdict in fallback:
        needs.append(reason or fallback[verdict])
    elif verdict == driver.LOCAL_VERIFIED:
        needs.append("Local checks only. CI has not confirmed the change.")
    elif verdict == driver.SELF_CHECKED:
        needs.append("Only the agent ran checks. Independent verification is missing.")
    scan = output.get("gates", {})
    if scan.get("truncated"):
        needs.append("The scan covered only part of the diff.")
    for finding in (scan.get("findings") or [])[:3]:
        needs.append(_line(f"{finding.get('rule', '')} {finding.get('path', '')} "
                           f"{finding.get('note', '')}"))
    needs.extend(_line(f"{f.file}:{f.line} {f.problem}") for f in _objections(output))
    return tuple(needs)


def _decisions(steps: list[Row]) -> tuple[str, ...]:
    bound = next((s.get("detail") for s in steps if s.get("step") == "bound"), None)
    return tuple(
        d["id"] for d in (bound or {}).get("decisions") or []
        if d.get("id") and d.get("status") == "active"
    )


def build(run: Row, steps: list[Row]) -> SeniorHandoffSummary:
    """Build the same card for the completion notice and verify_delegate."""
    output = _output(steps, run.get("iteration", 0))
    scan = output.get("gates", {})
    paths = tuple(scan.get("paths") or ())
    commit = str(scan.get("head_sha") or "") if scan.get("committed") and scan.get("files") else ""
    local = _checks(output)
    verdict = _verdict(run, output)
    sent = interventions(run, steps)
    refs = _decisions(steps)
    caught = [_line(f"Recalled decision {ref}") for ref in refs]
    caught.extend(_sent_back(order) for order in sent)
    if scan.get("status") == gates.CLEAN:
        caught.append("No violations found in the scanned diff.")
    ci = str(output.get("evidence", {}).get("checks") or "")
    if ci == evidence.PASSING:
        caught.append("CI passed on the checked commit.")
    if verdict == driver.SELF_CHECKED:
        caught.append("The agent's own checks passed.")
    caught.extend(_line(f"Local check {c.status} · {c.command}") for c in local)
    review = str(output.get("review", {}).get("verdict") or "")
    if review == "approve":
        caught.append("The diff review approved the change.")
    return SeniorHandoffSummary(
        changed=_change(scan, paths, commit, verdict),
        caught_and_verified=tuple(caught),
        needs_user_call=_needs(run, verdict, output),
        decision_refs=refs,
        run_id=run["run_id"],
        verdict=verdict,
        session_id=run.get("session_id", ""),
        paths=paths, commit=commit,
        added=int(scan.get("added") or 0), deleted=int(scan.get("deleted") or 0),
        interventions=sent, local_checks=local, ci_status=ci, review_status=review,
    )
