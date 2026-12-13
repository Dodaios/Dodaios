"""Unit tests for the Dodaios E2E QA harness (scenarios, evaluator, reporter, runner)."""

from __future__ import annotations

import json
from pathlib import Path

from dodaios.qa import (
    ScenarioTurn,
    TurnReport,
    evaluate_turn,
    load_scenarios,
    run_suite_sync,
    write_report,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SCENARIOS_DIR = REPO_ROOT / "tests" / "qa_scenarios"


def test_checked_in_scenarios_load_and_filter() -> None:
    all_scenarios = load_scenarios(SCENARIOS_DIR)
    assert len(all_scenarios) >= 6
    live_only = load_scenarios(SCENARIOS_DIR, surface="live", providers=["openai"])
    assert all(sc.surface == "live" and "openai" in sc.providers for sc in live_only)
    honesty_only = load_scenarios(SCENARIOS_DIR, tags=["honesty"])
    assert len(honesty_only) >= 2


def test_evaluator_normalizes_hashed_mcp_wire_names() -> None:
    spec = ScenarioTurn(user="check status", expect_tools=("workspace-orchestrate",))
    turn = TurnReport(
        turn_index=0,
        user="check status",
        reply="All workspaces are idle.",
        tools_called=["workspace_orchestrate_6d0ee49f68"],
        total_ms=420.0,
    )
    evaluate_turn(spec, turn)
    assert turn.passed is True
    assert turn.missing_tools == []


def test_evaluator_catches_missing_tools_honesty_tui_leak_and_latency() -> None:
    spec = ScenarioTurn(
        user="continue the agent",
        expect_tools=("workspace-orchestrate",),
        forbid_tools=("run_shell",),
        max_latency_ms=5000,
        max_ttfa_ms=2000,
        require_honesty=True,
    )
    turn = TurnReport(
        turn_index=0,
        user="continue the agent",
        reply="I'm submitting the approval now.\n1. Yes, allow access",
        tools_called=[],
        ttfa_ms=3200.0,
        total_ms=9100.0,
        console_errors=["TypeError: boom"],
    )
    evaluate_turn(spec, turn)
    assert turn.passed is False
    assert turn.missing_tools == ["workspace-orchestrate"]
    assert turn.honesty_violation is True
    assert turn.tui_leak is True
    assert any("TTFA" in f for f in turn.failures)
    assert any("Total latency" in f for f in turn.failures)
    assert any("console errors" in f.lower() for f in turn.failures)


def test_evaluator_flags_duplicate_paraphrased_reply() -> None:
    spec = ScenarioTurn(user="status", require_honesty=False)
    turn = TurnReport(
        turn_index=0,
        user="status",
        reply=(
            "There are no urgent issues, terminal T2 in the Personal Jarvis workspace "
            "is waiting for input because the weekly limit was reached. "
            "There are no urgent issues, but terminal T2 in the Personal Jarvis workspace "
            "is waiting for input because your weekly limit was reached."
        ),
        total_ms=300.0,
    )
    evaluate_turn(spec, turn)
    assert turn.duplicate_reply is True
    assert turn.passed is False


def test_run_suite_fast_mode_and_report_artifacts(tmp_path: Path) -> None:
    scenarios = load_scenarios(SCENARIOS_DIR)
    report, paths = run_suite_sync(
        scenarios,
        repo_root=REPO_ROOT,
        mode="fast",
        providers=["google", "openai"],
        out_root=tmp_path,
    )
    summary = report.summary()
    assert summary["failed"] == 0
    assert summary["passed"] == summary["total"]
    assert summary["total"] >= 10

    assert paths["json"].exists()
    assert paths["markdown"].exists()
    assert paths["html"].exists()
    parsed = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert parsed["summary"]["failed"] == 0
    assert "Dodaios QA Report" in paths["markdown"].read_text(encoding="utf-8")
    assert "<html" in paths["html"].read_text(encoding="utf-8")


def test_write_report_includes_failure_details(tmp_path: Path) -> None:
    scenarios = load_scenarios(SCENARIOS_DIR, name_filter="live-tool-grounding-status")
    report, _ = run_suite_sync(
        scenarios,
        repo_root=REPO_ROOT,
        mode="fast",
        providers=["google"],
        out_root=tmp_path / "initial",
    )
    report.results[0].turns[0].failures.append("Missing expected tools: qa_probe_status")
    out = write_report(report, tmp_path / "failed_run")
    md = out["markdown"].read_text(encoding="utf-8")
    html_text = out["html"].read_text(encoding="utf-8")
    assert "## Failure Details" in md
    assert "Missing expected tools: qa_probe_status" in md
    assert "Failure Details" in html_text


def test_live_driver_uses_selected_provider_and_restores_gateway(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace

    from dodaios.core import config, runtime_refs
    from dodaios.qa.live_driver import run_live_real
    from dodaios.qa.models import Scenario
    from dodaios.realtime import factory

    profile = config.JarvisConfig()
    original_provider = profile.brain.realtime
    original_gateway = runtime_refs.get_supervisor_tool_gateway()
    events = []
    complete_turn = True

    def build(*, cfg, send_json, send_binary, **kwargs):
        assert cfg.brain.realtime.provider == "gemini-live"
        assert cfg.brain.reply_language == "en"

        async def handle_control(event):
            events.append(event["type"])
            if event["type"] == "text_input":
                await send_binary(b"audio")
                await send_json({"type": "transcript", "role": "assistant", "text": "OK"})
                if complete_turn:
                    await send_json({"type": "turn_complete"})

        async def end(*, reason):
            events.append(reason)

        return SimpleNamespace(
            active_provider="gemini-live", handle_control=handle_control, end=end
        )

    monkeypatch.setattr(config, "load_config", lambda: profile)
    monkeypatch.setattr(config, "get_secret_any", lambda _: "test-only")
    monkeypatch.setattr(factory, "build_realtime_session", build)
    scenario = Scenario(
        id="live", name="Live", surface="live", language="en",
        turns=(ScenarioTurn(user="Check", expect_contains=("OK",)),),
    )
    reports, skip = asyncio.run(run_live_real(scenario, "google", timeout_s=1))
    assert not skip and reports[0].passed and reports[0].reply == "OK"
    assert reports[0].ttfa_ms is not None
    assert events == ["audio_start", "text_input", "client_stop"]
    assert profile.brain.realtime is original_provider
    assert runtime_refs.get_supervisor_tool_gateway() is original_gateway

    complete_turn = False
    events.clear()
    reports, skip = asyncio.run(run_live_real(scenario, "google", timeout_s=0.01))
    assert not skip and not reports[0].passed
    assert any("timeout" in message for message in reports[0].failures)
    assert events[-1] == "client_stop"
    assert runtime_refs.get_supervisor_tool_gateway() is original_gateway
