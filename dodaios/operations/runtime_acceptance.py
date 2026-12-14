"""Declarative post-change and boot runtime acceptance gate.

Executes registered acceptance checks (sync or async) with per-check timeouts
and severity classification (``blocking`` vs ``advisory``), returning a
structured :class:`AcceptanceReport`.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

log = logging.getLogger(__name__)

AcceptanceSeverity = Literal["blocking", "advisory"]
CheckReturn = bool | tuple[bool, str]
AcceptanceCheckFn = Callable[[], CheckReturn | Awaitable[CheckReturn]]


@dataclass(frozen=True)
class AcceptanceCheckResult:
    """Outcome of a single runtime acceptance check."""

    name: str
    passed: bool
    severity: AcceptanceSeverity
    duration_ms: float
    detail: str = ""
    timed_out: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "severity": self.severity,
            "duration_ms": round(self.duration_ms, 2),
            "detail": self.detail,
            "timed_out": self.timed_out,
        }


@dataclass(frozen=True)
class AcceptanceReport:
    """Structured verdict produced by :class:`RuntimeAcceptanceGate`."""

    passed: bool
    checks: tuple[AcceptanceCheckResult, ...]
    summary: str
    blocking_failures: tuple[str, ...] = ()
    advisory_failures: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "summary": self.summary,
            "blocking_failures": list(self.blocking_failures),
            "advisory_failures": list(self.advisory_failures),
            "checks": [c.to_dict() for c in self.checks],
        }


@dataclass(frozen=True)
class _RegisteredCheck:
    name: str
    fn: AcceptanceCheckFn
    severity: AcceptanceSeverity
    timeout_s: float


def _normalize_check_return(raw: Any) -> tuple[bool, str]:
    if isinstance(raw, tuple) and len(raw) == 2:
        return bool(raw[0]), str(raw[1] or "")
    return bool(raw), ""


class RuntimeAcceptanceGate:
    """Declarative post-change / boot acceptance verification runner."""

    def __init__(self, *, default_timeout_s: float = 5.0) -> None:
        self._default_timeout_s = max(0.05, float(default_timeout_s))
        self._checks: list[_RegisteredCheck] = []

    def register(
        self,
        name: str,
        fn: AcceptanceCheckFn,
        *,
        severity: AcceptanceSeverity = "blocking",
        timeout_s: float | None = None,
    ) -> None:
        """Register an acceptance check with explicit severity and timeout."""
        if not name or not name.strip():
            raise ValueError("acceptance check name must be non-empty")
        if severity not in ("blocking", "advisory"):
            raise ValueError(f"invalid severity {severity!r}; expected 'blocking' or 'advisory'")
        effective_timeout = (
            self._default_timeout_s if timeout_s is None else max(0.01, float(timeout_s))
        )
        self._checks = [c for c in self._checks if c.name != name]
        self._checks.append(
            _RegisteredCheck(
                name=name,
                fn=fn,
                severity=severity,
                timeout_s=effective_timeout,
            )
        )

    def registered_names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self._checks)

    async def _run_one(self, check: _RegisteredCheck) -> AcceptanceCheckResult:
        started = time.perf_counter()
        try:
            if inspect.iscoroutinefunction(check.fn):
                raw = await asyncio.wait_for(check.fn(), timeout=check.timeout_s)
            else:
                raw = await asyncio.wait_for(
                    asyncio.to_thread(check.fn), timeout=check.timeout_s
                )
                if inspect.isawaitable(raw):
                    raw = await asyncio.wait_for(raw, timeout=check.timeout_s)
            ok, detail = _normalize_check_return(raw)
            duration_ms = (time.perf_counter() - started) * 1000.0
            if not ok and not detail:
                detail = f"Check {check.name!r} returned False"
            return AcceptanceCheckResult(
                name=check.name,
                passed=ok,
                severity=check.severity,
                duration_ms=duration_ms,
                detail=detail,
                timed_out=False,
            )
        except TimeoutError:
            duration_ms = (time.perf_counter() - started) * 1000.0
            msg = f"Check {check.name!r} timed out after {check.timeout_s:.2f}s"
            log.warning("runtime_acceptance: %s", msg)
            return AcceptanceCheckResult(
                name=check.name,
                passed=False,
                severity=check.severity,
                duration_ms=duration_ms,
                detail=msg,
                timed_out=True,
            )
        except Exception as exc:  # broad-except: acceptance check errors become failed verdicts
            duration_ms = (time.perf_counter() - started) * 1000.0
            msg = f"{type(exc).__name__}: {exc}"
            log.warning("runtime_acceptance: check %r failed with %s", check.name, msg)
            return AcceptanceCheckResult(
                name=check.name,
                passed=False,
                severity=check.severity,
                duration_ms=duration_ms,
                detail=msg,
                timed_out=False,
            )

    async def run_async(self) -> AcceptanceReport:
        """Execute every registered acceptance check and build an :class:`AcceptanceReport`."""
        results: list[AcceptanceCheckResult] = []
        for check in list(self._checks):
            results.append(await self._run_one(check))

        blocking_failures = tuple(
            r.name for r in results if not r.passed and r.severity == "blocking"
        )
        advisory_failures = tuple(
            r.name for r in results if not r.passed and r.severity == "advisory"
        )
        passed = len(blocking_failures) == 0
        passed_count = sum(1 for r in results if r.passed)
        total = len(results)

        if passed and not advisory_failures:
            summary = f"PASS: {passed_count}/{total} checks passed"
        elif passed:
            summary = (
                f"PASS (with warnings): {passed_count}/{total} passed; "
                f"advisory failures: {', '.join(advisory_failures)}"
            )
        else:
            summary = (
                f"FAIL: {passed_count}/{total} passed; "
                f"blocking failures: {', '.join(blocking_failures)}"
            )

        return AcceptanceReport(
            passed=passed,
            checks=tuple(results),
            summary=summary,
            blocking_failures=blocking_failures,
            advisory_failures=advisory_failures,
        )

    def run(self) -> AcceptanceReport:
        """Synchronous convenience wrapper around :meth:`run_async`."""
        return asyncio.run(self.run_async())


__all__ = [
    "AcceptanceCheckResult",
    "AcceptanceReport",
    "AcceptanceSeverity",
    "RuntimeAcceptanceGate",
]
