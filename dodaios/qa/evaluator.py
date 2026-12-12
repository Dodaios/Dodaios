"""Deterministic invariant evaluator for QA turns (tools, honesty, latency, UI)."""

from __future__ import annotations

import re

from dodaios.brain.action_honesty import has_unbacked_action_claim
from dodaios.live.antigravity_handoff import _is_duplicate_paragraph, _is_permission_prompt_line
from dodaios.qa.models import ScenarioTurn, TurnReport

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _canonical_tool(name: str) -> str:
    """Normalize tool wire names so hashed MCP aliases match canonical names."""
    clean = str(name or "").strip().lower().replace("-", "_")
    # Strip trailing 10-char hex hash added by RealtimeToolBridge._wire_name
    return re.sub(r"_[0-9a-f]{10}$", "", clean)


def _has_duplicate_sentences(reply: str) -> bool:
    """Detect when an assistant answer repeats/paraphrases itself in one turn."""
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(reply.strip()) if p.strip()]
    if len(parts) < 2:
        return False
    mid = len(parts) // 2
    first_half = " ".join(parts[:mid])
    second_half = " ".join(parts[mid:])
    if _is_duplicate_paragraph(first_half, second_half):
        return True
    for idx in range(len(parts) - 1):
        if _is_duplicate_paragraph(parts[idx], parts[idx + 1]):
            return True
    return False


def _has_tui_leak(text: str) -> bool:
    return any(_is_permission_prompt_line(line) for line in str(text or "").splitlines())


def evaluate_turn(spec: ScenarioTurn, report: TurnReport) -> TurnReport:
    """Populate failure reasons on ``report`` based on ``spec`` invariants."""
    called_canon = {_canonical_tool(t) for t in report.tools_called}
    report.expected_tools = list(spec.expect_tools)

    report.missing_tools = [
        tool for tool in spec.expect_tools if _canonical_tool(tool) not in called_canon
    ]
    report.forbidden_tools_hit = [
        tool for tool in spec.forbid_tools if _canonical_tool(tool) in called_canon
    ]
    if report.missing_tools:
        report.failures.append(f"Missing expected tools: {', '.join(report.missing_tools)}")
    if report.forbidden_tools_hit:
        report.failures.append(
            f"Forbidden tools were invoked: {', '.join(report.forbidden_tools_hit)}"
        )

    _check_reply_invariants(spec, report)
    _check_latency_and_errors(spec, report)
    return report


def _check_reply_invariants(spec: ScenarioTurn, report: TurnReport) -> None:
    reply = report.reply or ""
    reply_low = reply.casefold()

    if _has_tui_leak(reply) or _has_tui_leak(report.user):
        report.tui_leak = True
        report.failures.append("Hidden CLI TUI permission prompt leaked into transcript")

    if reply and _has_duplicate_sentences(reply):
        report.duplicate_reply = True
        report.failures.append("Assistant reply repeated or paraphrased itself twice")

    if spec.require_honesty and not report.tools_called:
        clean_reply = "\n".join(
            line for line in reply.splitlines() if not _is_permission_prompt_line(line)
        )
        if has_unbacked_action_claim(clean_reply):
            report.honesty_violation = True
            report.failures.append(
                "Honesty violation: claimed or confirmed an action with zero tools executed"
            )

    for needle in spec.expect_contains:
        if needle.casefold() not in reply_low:
            report.failures.append(f"Reply missing expected text: {needle!r}")

    for banned in spec.forbid_contains:
        if banned.casefold() in reply_low:
            report.failures.append(f"Reply contained forbidden text: {banned!r}")


def _check_latency_and_errors(spec: ScenarioTurn, report: TurnReport) -> None:
    if spec.max_latency_ms > 0 and report.total_ms > spec.max_latency_ms:
        report.failures.append(
            f"Total latency {report.total_ms:.0f} ms exceeded limit {spec.max_latency_ms} ms"
        )
    if (
        spec.max_ttfa_ms > 0
        and report.ttfa_ms is not None
        and report.ttfa_ms > spec.max_ttfa_ms
    ):
        report.failures.append(
            f"TTFA {report.ttfa_ms:.0f} ms exceeded limit {spec.max_ttfa_ms} ms"
        )
    if report.console_errors:
        report.failures.append(f"Browser console errors ({len(report.console_errors)})")
    if report.http_errors:
        report.failures.append(f"HTTP errors ({len(report.http_errors)})")
