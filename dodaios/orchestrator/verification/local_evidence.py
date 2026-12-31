"""One independent check of a specific, attributable output with no usable CI."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from . import driver, evidence, gates
from .run_context import RunContext
from .senior_contracts import LocalCheckResult

log = logging.getLogger(__name__)


def eligible(
    context: RunContext | None, scan: dict[str, Any], found: dict[str, Any] | None,
    decision: driver.Decision,
) -> bool:
    if context is None or not context.commands or not found:
        return False
    if decision.action != driver.REVIEW and decision.verdict not in (
        driver.SELF_CHECKED, driver.UNVERIFIED,
    ):
        return False
    ci = evidence.Evidence(str(found.get("landing")), str(found.get("checks")))
    # Git reports forward slashes even when the checkout uses Windows separators.
    folder = scan.get("folder")
    if not isinstance(folder, str) or not folder:
        return False
    scanned = Path(folder)
    return bool(
        ci.local_eligible and scan.get("status") in (gates.CLEAN, gates.FINDINGS)
        and scan.get("files") and scan.get("tree_id")
        and scanned.is_absolute() and scanned == Path(context.folder)
    )


def measure(
    context: RunContext, tree: str, snapshot: Callable[[str], str],
) -> dict[str, Any]:
    """An old result must never authorize a new tree, including a test's own edits."""
    from . import local_checks

    def current() -> bool:
        root = Path(context.folder)
        return root.resolve(strict=True) == root and snapshot(context.folder) == tree

    def inconclusive(reason: str) -> list[LocalCheckResult]:
        return [LocalCheckResult(cmd, None, 0, "error", reason) for cmd in context.commands]

    try:
        if current():
            checks = local_checks.run(context.folder, context.commands, trusted=context.trusted)
            if not current():
                checks = inconclusive("checkout changed during verification")
        else:
            checks = inconclusive("checkout changed before verification")
    except (OSError, ValueError, RuntimeError):
        log.warning("Local verification could not read the checkout", exc_info=True)
        checks = inconclusive("local verification unavailable")
    return {"tree_id": tree, "checks": [asdict(check) for check in checks]}
