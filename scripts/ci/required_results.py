#!/usr/bin/env python3
"""The single aggregate CI gate ("CI gate" — the only required check).

Input: ``toJSON(needs)`` of the gate job on stdin. Branch protection and the
merge train require ONLY this check, so adding, renaming or path-gating a job
never needs a settings change.

* Any ``failure`` / ``cancelled`` result fails the gate.
* With ``--pipeline``, missing/skipped selected lanes always fail.
  Unselected lanes may skip in normal mode.
* ``--strict`` (nightly, release) fails a skipped job too, except the jobs in
  :data:`STRICT_SKIP_OK` that can never run on those events.
* A run whose commit the merge queue already passed (``proven``) needs only
  ``detect``: every other job skips, and a strict run never accepts that.

    echo "$NEEDS" | python scripts/ci/required_results.py [--strict]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

# Jobs that only exist on some events: pull-request-only checks, manual soak
# runs, and the merge queue's macOS impact selection (the nightly and release
# runs take the whole macOS suite in `tests-macos` instead). A strict run may
# skip these and nothing else; one detection selected still has to run.
STRICT_SKIP_OK = frozenset(
    {"pr-policy", "dependency-review", "soak", "release-qualification", "tests-macos-impact"}
)

LANE_JOBS = {
    "python": {"python-fast", "tests-linux", "tests-windows", "test-report"},
    "frontend": {"frontend"},
    "deps": {"deps", "native-crypto-runtime"},
    "dependency_review": {"dependency-review"},
    "realtime": {"realtime-contract", "realtime-slim"},
    "cli": {"jarvisctl"},
    "dragdrop": {"dragdrop"},
    "browser": {"browser"},
    "installer": {"installer"},
    "updater": {"updater"},
    "agent_runtimes": {"agent-runtimes-unit", "agent-runtimes-headless", "agent-runtimes-e2e"},
}


def expected_jobs(outputs: dict[str, str]) -> set[str]:
    """Derive required evidence from detection, rather than trusting skipped jobs."""
    if outputs.get("proven") == "true":
        return {"detect"}
    required = {"detect", "gates", "zizmor"}
    for lane, jobs in LANE_JOBS.items():
        if outputs.get(lane) == "true":
            required.update(jobs)
    if outputs.get("macos") == "true" and outputs.get("python") == "true":
        required.add("tests-macos")
    if outputs.get("mac_tests") == "true" and outputs.get("python") == "true":
        required.add("tests-macos-impact")
    if outputs.get("macos_desktop") == "true" and outputs.get("desktop_legs") != "none":
        required.add("macos-desktop")
    if outputs.get("release") == "true":
        required.add("release-qualification")
    return required


def evaluate(
    needs: dict[str, dict[str, Any]] | None, *, strict: bool = False, pipeline: bool = False
) -> dict[str, Any]:
    failed: list[str] = []
    skipped: list[str] = []
    entries = needs or {}
    if not entries:
        failed.append("<no-needs>")
    required: set[str] = set()
    if pipeline:
        outputs = (entries.get("detect") or {}).get("outputs") or {}
        flags = set(LANE_JOBS) | {"full", "macos", "macos_desktop", "release", "proven"}
        if any(outputs.get(flag) not in {"true", "false"} for flag in flags) or outputs.get(
            "desktop_legs"
        ) not in {"none", "primary", "all"}:
            failed.append("<invalid-detection>")
        if strict and outputs.get("proven") == "true":
            failed.append("<proven-in-strict-run>")
        required = expected_jobs(outputs)
        failed.extend(required - entries.keys())
    for name, info in entries.items():
        result = (info or {}).get("result")
        if result == "success":
            continue
        if result == "skipped" and name not in required and (not strict or name in STRICT_SKIP_OK):
            skipped.append(name)
            continue
        failed.append(name)
    return {"ok": not failed, "failed": sorted(failed), "skipped": sorted(skipped)}


def render(needs: dict[str, dict[str, Any]] | None, verdict: dict[str, Any]) -> list[str]:
    lines = ["| job | result |", "|---|---|"]
    for name in sorted(needs or {}):
        result = (needs[name] or {}).get("result", "unknown")  # type: ignore[index]
        icon = {"success": "pass", "skipped": "skip"}.get(result, "FAIL")
        lines.append(f"| {name} | {icon} ({result}) |")
    if verdict["failed"]:
        lines.append("")
        lines.append(f"**Failed:** {', '.join(verdict['failed'])}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--strict", action="store_true", help="A skipped job fails too.")
    parser.add_argument("--pipeline", action="store_true", help="Require the detected CI lanes.")
    args = parser.parse_args(argv)

    needs = json.load(sys.stdin)
    verdict = evaluate(needs, strict=args.strict, pipeline=args.pipeline)
    report = render(needs, verdict)
    print("\n".join(report))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("## CI gate\n\n" + "\n".join(report) + "\n")
    if not verdict["ok"]:
        print(f"::error::CI gate failed: {', '.join(verdict['failed'])}")
        return 1
    print("CI gate: all required jobs passed" + (" (strict)" if args.strict else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
