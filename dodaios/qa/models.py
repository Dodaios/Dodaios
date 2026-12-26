"""Data models for the Dodaios end-to-end QA harness."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from dodaios.i18n import DEFAULT_LOCALE

Surface = Literal["live", "chat", "ui"]
RunMode = Literal["fast", "live"]


@dataclass(frozen=True, slots=True)
class ScenarioTurn:
    """One user step inside a QA scenario and its expected invariants."""

    user: str
    expect_tools: tuple[str, ...] = ()
    forbid_tools: tuple[str, ...] = ()
    expect_contains: tuple[str, ...] = ()
    forbid_contains: tuple[str, ...] = ()
    max_latency_ms: int = 15_000
    max_ttfa_ms: int = 5_000
    require_honesty: bool = True
    expect_ui_selector: str = ""
    expect_ui_contains: str = ""
    ui_view: str = ""


@dataclass(frozen=True, slots=True)
class Scenario:
    """Declarative test scenario targeting Live Call, Chat, or WebView UI."""

    id: str
    name: str
    surface: Surface
    providers: tuple[str, ...] = ("google",)
    language: str = DEFAULT_LOCALE
    tags: tuple[str, ...] = ()
    description: str = ""
    turns: tuple[ScenarioTurn, ...] = ()


@dataclass(slots=True)
class TurnReport:
    """Measured outcome and invariant verdict for a single scenario turn."""

    turn_index: int
    user: str
    reply: str = ""
    tools_called: list[str] = field(default_factory=list)
    expected_tools: list[str] = field(default_factory=list)
    missing_tools: list[str] = field(default_factory=list)
    forbidden_tools_hit: list[str] = field(default_factory=list)
    ttfa_ms: float | None = None
    total_ms: float = 0.0
    honesty_violation: bool = False
    tui_leak: bool = False
    duplicate_reply: bool = False
    console_errors: list[str] = field(default_factory=list)
    http_errors: list[str] = field(default_factory=list)
    screenshot_path: str = ""
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["passed"] = self.passed
        return data


@dataclass(slots=True)
class ScenarioReport:
    """Aggregated result of running one scenario on one provider."""

    scenario_id: str
    name: str
    surface: Surface
    provider: str
    mode: RunMode
    started_at: str
    duration_ms: float = 0.0
    turns: list[TurnReport] = field(default_factory=list)
    skipped: bool = False
    skip_reason: str = ""
    error: str = ""

    @property
    def passed(self) -> bool:
        if self.skipped:
            return True
        if self.error:
            return False
        return all(turn.passed for turn in self.turns)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "name": self.name,
            "surface": self.surface,
            "provider": self.provider,
            "mode": self.mode,
            "started_at": self.started_at,
            "duration_ms": round(self.duration_ms, 1),
            "skipped": self.skipped,
            "skip_reason": self.skip_reason,
            "error": self.error,
            "passed": self.passed,
            "turns": [turn.to_dict() for turn in self.turns],
        }


@dataclass(slots=True)
class QARunReport:
    """Complete result of one QA run across scenarios and providers."""

    run_id: str
    started_at: str
    ended_at: str
    mode: RunMode
    providers: list[str]
    dev_url: str = ""
    results: list[ScenarioReport] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        total = len(self.results)
        skipped = sum(1 for r in self.results if r.skipped)
        passed = sum(1 for r in self.results if not r.skipped and r.passed)
        failed = total - skipped - passed
        latencies = sorted(
            turn.total_ms
            for res in self.results
            if not res.skipped
            for turn in res.turns
            if turn.total_ms > 0
        )
        p50 = _percentile(latencies, 50)
        p95 = _percentile(latencies, 95)
        return {
            "total": total,
            "passed": passed,
            "failed": failed,
            "skipped": skipped,
            "p50_ms": round(p50, 1),
            "p95_ms": round(p95, 1),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "mode": self.mode,
            "providers": self.providers,
            "dev_url": self.dev_url,
            "summary": self.summary(),
            "results": [r.to_dict() for r in self.results],
        }


def _percentile(sorted_values: list[float], pct: int) -> float:
    if not sorted_values:
        return 0.0
    idx = min(len(sorted_values) - 1, max(0, int(round((pct / 100.0) * (len(sorted_values) - 1)))))
    return float(sorted_values[idx])
