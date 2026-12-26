"""Suite orchestrator for Dodaios QA (Live Call, Chat, and WebView UI)."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path

from dodaios.qa.dev_client import (
    DevInstance,
    check_dev_ui_view,
    find_dev_instance,
    send_dev_chat_turn,
)
from dodaios.qa.evaluator import evaluate_turn
from dodaios.qa.live_driver import run_live_fast, run_live_real
from dodaios.qa.models import QARunReport, RunMode, Scenario, ScenarioReport, TurnReport
from dodaios.qa.reporter import write_report


def _utc_iso() -> str:
    return datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_id() -> str:
    return datetime.now(tz=UTC).strftime("%Y%m%d-%H%M%S")


async def run_suite(
    scenarios: list[Scenario],
    *,
    repo_root: Path,
    mode: RunMode = "fast",
    providers: list[str] | None = None,
    out_root: Path | None = None,
    cdp_port: int | None = None,
) -> tuple[QARunReport, dict[str, Path]]:
    """Execute ``scenarios`` across ``providers`` and write JSON/MD/HTML reports."""
    run_id = _run_id()
    started_at = _utc_iso()
    selected_providers = [p.strip().lower() for p in (providers or ["google"]) if p.strip()]
    dev = find_dev_instance(repo_root, cdp_port=cdp_port)
    out_dir = (out_root or (repo_root / "logs" / "dodaios_qa")) / run_id
    screenshots_dir = out_dir / "screenshots"

    results: list[ScenarioReport] = []
    for scenario in scenarios:
        target_providers = [p for p in selected_providers if p in scenario.providers]
        if not target_providers:
            continue
        for provider in target_providers:
            res = await _run_one(
                scenario,
                provider=provider,
                mode=mode,
                dev=dev,
                screenshots_dir=screenshots_dir,
            )
            results.append(res)

    report = QARunReport(
        run_id=run_id,
        started_at=started_at,
        ended_at=_utc_iso(),
        mode=mode,
        providers=selected_providers,
        dev_url=dev.base_url if dev is not None else "",
        results=results,
    )
    paths = write_report(report, out_dir)
    return report, paths


async def _run_one(
    scenario: Scenario,
    *,
    provider: str,
    mode: RunMode,
    dev: DevInstance | None,
    screenshots_dir: Path,
) -> ScenarioReport:
    started = _utc_iso()
    t0 = time.perf_counter()
    res = ScenarioReport(
        scenario_id=scenario.id,
        name=scenario.name,
        surface=scenario.surface,
        provider=provider,
        mode=mode,
        started_at=started,
    )
    try:
        if scenario.surface == "live":
            await _execute_live(scenario, provider, mode, res)
        elif scenario.surface == "chat":
            _execute_chat(scenario, provider, mode, dev, res)
        elif scenario.surface == "ui":
            _execute_ui(scenario, mode, dev, screenshots_dir, res)
    except Exception as exc:  # broad-except: isolate one scenario failure from the suite
        res.error = f"{type(exc).__name__}: {exc}"
    res.duration_ms = (time.perf_counter() - t0) * 1000.0
    return res


async def _execute_live(
    scenario: Scenario, provider: str, mode: RunMode, res: ScenarioReport,
) -> None:
    if mode == "fast":
        res.turns = run_live_fast(scenario)
        return
    turns, skip_reason = await run_live_real(scenario, provider)
    if skip_reason:
        res.skipped = True
        res.skip_reason = skip_reason
        return
    res.turns = turns


def _execute_chat(
    scenario: Scenario,
    provider: str,
    mode: RunMode,
    dev: DevInstance | None,
    res: ScenarioReport,
) -> None:
    if mode == "fast":
        res.turns = run_live_fast(scenario)
        return
    if dev is None:
        res.skipped = True
        res.skip_reason = "Dodaios Dev app is not running (data-dev/.jarvis-running not found)"
        return
    for idx, turn in enumerate(scenario.turns):
        reply, tools, http_errors, elapsed_ms = send_dev_chat_turn(
            dev, turn.user, provider=provider,
        )
        tr = TurnReport(
            turn_index=idx,
            user=turn.user,
            reply=reply,
            tools_called=tools,
            total_ms=round(elapsed_ms, 1),
            http_errors=http_errors,
        )
        res.turns.append(evaluate_turn(turn, tr))


def _execute_ui(
    scenario: Scenario,
    mode: RunMode,
    dev: DevInstance | None,
    screenshots_dir: Path,
    res: ScenarioReport,
) -> None:
    if mode == "fast":
        res.turns = run_live_fast(scenario)
        return
    if dev is None:
        res.skipped = True
        res.skip_reason = "Dodaios Dev app is not running (data-dev/.jarvis-running not found)"
        return
    for idx, turn in enumerate(scenario.turns):
        shot = screenshots_dir / f"{scenario.id}-t{idx}.png"
        text, console_errors, http_errors, elapsed_ms = check_dev_ui_view(
            dev,
            turn.ui_view,
            selector=turn.expect_ui_selector,
            expect_text=turn.expect_ui_contains,
            screenshot_path=shot,
        )
        tr = TurnReport(
            turn_index=idx,
            user=turn.user or f"view:{turn.ui_view}",
            reply=text,
            total_ms=round(elapsed_ms, 1),
            console_errors=console_errors,
            http_errors=http_errors,
            screenshot_path=str(shot) if shot.exists() else "",
        )
        res.turns.append(evaluate_turn(turn, tr))


def run_suite_sync(
    scenarios: list[Scenario],
    *,
    repo_root: Path,
    mode: RunMode = "fast",
    providers: list[str] | None = None,
    out_root: Path | None = None,
    cdp_port: int | None = None,
) -> tuple[QARunReport, dict[str, Path]]:
    """Synchronous convenience wrapper for CLI callers."""
    return asyncio.run(
        run_suite(
            scenarios,
            repo_root=repo_root,
            mode=mode,
            providers=providers,
            out_root=out_root,
            cdp_port=cdp_port,
        )
    )
