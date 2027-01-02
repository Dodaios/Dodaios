"""The lead's handoff, reconstructed from one run's append-only steps.

Only a sent order counts as an intervention. Its cause belongs to the output
it challenged. Only the last output can supply evidence about the result.
"""

from __future__ import annotations

from typing import Any

from dodaios.core.redact import redact_secrets

from . import driver, evidence, gates, prompts
from .senior_contracts import (
    IntentFinding,
    Intervention,
    LocalCheckResult,
    ProjectDecision,
    ScanFinding,
    SeniorHandoffSummary,
)
from .store import ENDED

Row = dict[str, Any]


def _line(text: str) -> str:
    value = " ".join(redact_secrets(text).split())
    return value if len(value) <= 240 else value[:239] + "…"


def reported_outcome(events: list[Row], turn_id: str) -> dict[str, str]:
    """Take a bounded quote from this worker's final answer, never from a tool or sibling."""
    for event in reversed(events):
        if event.get("kind") != "assistant_text":
            continue
        payload = event.get("payload") or {}
        if (
            payload.get("turn_id") != turn_id or payload.get("agent_id")
            or payload.get("phase") == "commentary" or payload.get("from_error")
        ):
            continue
        text = str(payload.get("text") or "").strip()
        if not text:
            continue
        result, rest = driver.result_line(text)
        summary = text[:512].split("\n", 1)[0].strip(" -*#")
        if summary.casefold().startswith(("result:", "```")) or summary.casefold() in {
            "done", "done.", "fixed", "fixed.", "ok",
        }:
            summary = ""
        return {
            "outcome": _line(summary),
            "result": f"RESULT: {result}: {_line(rest)}" if result else "",
        }
    return {"outcome": "", "result": ""}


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


def _locations(findings: list[Row]) -> tuple[ScanFinding, ...]:
    return tuple(
        ScanFinding(str(f["rule"]), _line(str(f["path"])), int(f.get("line") or 0))
        for f in findings if f.get("rule") and f.get("path")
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
            scan_findings=_locations(violations),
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
    if scan.get("truncated"):
        return driver.UNVERIFIED
    if run.get("turn_status") != "done" or scan.get("status") != gates.CLEAN:
        return driver.UNVERIFIED
    if {"review_intent", "review", "review_skipped"}.intersection(output):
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


def _decisions(steps: list[Row]) -> tuple[ProjectDecision, ...]:
    bound = next((s.get("detail") for s in steps if s.get("step") == "bound"), None)
    return tuple(
        ProjectDecision(
            d["id"], _line(d["rule"]), _line(d["reason"]), tuple(d.get("paths") or ()),
            str(d.get("source_ev") or ""),
        )
        for d in (bound or {}).get("decisions") or []
        if d.get("id") and d.get("status") == "active" and d.get("rule") and d.get("reason")
    )


def _review_issue(output: dict[str, Row]) -> str:
    """Only trusted, stable codes travel to the translated card."""
    detail = output.get("review", {})
    if "review_skipped" in output:
        detail = output["review_skipped"]
    elif detail.get("verdict") != "none":
        return ""
    code = str(detail.get("reason_code") or "")
    if code in {
        "review_limit", "review_restart", "review_no_seat", "review_partial", "review_ungrounded",
    }:
        return code
    return "review_unavailable"


def _reviewed_lines(output: dict[str, Row]) -> tuple[str, ...]:
    """The parser has already discarded every reference outside the visible patch."""
    detail = output.get("review", {})
    checked = detail.get("checked")
    if detail.get("verdict") != "approve" or not isinstance(checked, list):
        return ()
    return tuple(dict.fromkeys(ref for ref in checked if isinstance(ref, str)))


def _reason_code(run: Row, verdict: str, output: dict[str, Row]) -> str:
    """The UI translates facts, never parsing human-readable verdict text."""
    if verdict not in (driver.FAILED, driver.UNVERIFIED):
        return ""
    scan = output.get("gates", {})
    status = scan.get("status")
    if run.get("turn_status") != "done":
        return "turn_failed"
    if status in (gates.UNATTRIBUTED, gates.UNREADABLE):
        return "unattributed"
    if status == gates.VIOLATIONS:
        return "scan_findings"
    checks = output.get("evidence", {}).get("checks")
    if checks == evidence.FAILING:
        return "ci_failed"
    local = {c.status for c in _checks(output)}
    for check_status, code in (
        ("failed", "local_failed"), ("timeout", "local_timeout"), ("error", "local_inconclusive"),
    ):
        if check_status in local:
            return code
    if _objections(output):
        return "review_objected"
    if scan.get("truncated"):
        return "incomplete_diff"
    if status == gates.FINDINGS:
        return "scan_findings"
    if issue := _review_issue(output):
        return issue
    if checks == evidence.RUNNING:
        return "ci_running"
    if checks == evidence.PASSING and not scan.get("committed"):
        return "uncommitted"
    return "not_confirmed" if verdict == driver.FAILED else "no_evidence"


def _reported(output: dict[str, Row], verdict: str) -> str:
    if verdict in (driver.VERIFIED, driver.LOCAL_VERIFIED, driver.SELF_CHECKED):
        return _line(str(output.get("turn_finished", {}).get("outcome") or ""))
    return ""


def _question(run: Row, verdict: str) -> str:
    return _line(str(run.get("verdict_reason") or "")) if verdict == driver.NEEDS_DECISION else ""


def _proof(
    output: dict[str, Row], verdict: str, refs: tuple[str, ...], sent: tuple[Intervention, ...],
    local: tuple[LocalCheckResult, ...], ci: str, review: str,
) -> tuple[str, ...]:
    caught = [_line(f"Recalled decision {ref}") for ref in refs]
    caught.extend(_sent_back(order) for order in sent)
    if output.get("gates", {}).get("status") == gates.CLEAN:
        caught.append("No violations found in the scanned diff.")
    if ci == evidence.PASSING:
        caught.append("CI passed on the checked commit.")
    if verdict == driver.SELF_CHECKED:
        caught.append("The agent's own checks passed.")
    caught.extend(_line(f"Local check {c.status} · {c.command}") for c in local)
    if review == "approve":
        caught.append("The diff review approved the change.")
    return tuple(caught)


def build(run: Row, steps: list[Row]) -> SeniorHandoffSummary:
    """Build the same card for the completion notice and verify_delegate."""
    output = _output(steps, run.get("iteration", 0))
    scan = output.get("gates", {})
    paths = tuple(scan.get("paths") or ())
    commit = str(scan.get("head_sha") or "") if scan.get("committed") and scan.get("files") else ""
    local = _checks(output)
    verdict = _verdict(run, output)
    sent = interventions(run, steps)
    decisions = _decisions(steps)
    refs = tuple(d.id for d in decisions)
    ci = str(output.get("evidence", {}).get("checks") or "")
    review = str(output.get("review", {}).get("verdict") or "")
    caught = _proof(output, verdict, refs, sent, local, ci, review)
    outcome = _reported(output, verdict)
    change = _change(scan, paths, commit, verdict)
    return SeniorHandoffSummary(
        changed=change + (f". Worker report: {outcome}" if outcome else ""),
        outcome=outcome,
        caught_and_verified=caught,
        needs_user_call=_needs(run, verdict, output),
        decision_refs=refs,
        run_id=run["run_id"],
        verdict=verdict,
        session_id=run.get("session_id", ""),
        paths=paths, commit=commit,
        added=int(scan.get("added") or 0), deleted=int(scan.get("deleted") or 0),
        interventions=sent, local_checks=local, ci_status=ci, review_status=review,
        scan_status=str(scan.get("status") or ""), files=scan.get("files"),
        truncated=bool(scan.get("truncated")), findings=_objections(output),
        scan_findings=_locations(scan.get("findings") or []), decisions=decisions,
        decision_question=_question(run, verdict),
        ci_failing=tuple(output.get("evidence", {}).get("failing") or []),
        reason_code=_reason_code(run, verdict, output),
        reviewed_lines=_reviewed_lines(output),
    )
