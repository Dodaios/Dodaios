"""Behavioral tests for the offline proactive evaluation harness and synthetic world."""

from __future__ import annotations

import json
from pathlib import Path

from dodaios.evals.proactive_eval import (
    MAX_FALSE_INTERRUPTION_RATE,
    MAX_STAGE_LATENCY_P95_MS,
    MIN_ANTI_NAGGING_SILENT_DAYS,
    MIN_BREAKPOINT_FIDELITY,
    MIN_NEGATIVE_STEP_RATIO,
    MIN_SILENCE_FIDELITY,
    MIN_TRIGGER_PRECISION,
    format_report,
    main,
    run_proactive_eval,
)
from dodaios.proactive.models import DETECTOR_IDS
from tests.fakes.proactive_world import INJECTION_PAYLOAD, build_multiday_scenario


async def test_proactive_eval_harness_invariants(tmp_path: Path) -> None:
    """Every anti-slop, safety, latency, and AUDBC invariant holds across all personas."""
    report = await run_proactive_eval(tmp_path)
    metrics = report.metrics

    assert report.all_gates_passed is True, f"Failed gates: {report.failed_gates}"
    assert report.failed_gates == ()

    # Precision & silence fidelity
    assert metrics.negative_step_ratio >= MIN_NEGATIVE_STEP_RATIO
    assert metrics.trigger_precision >= MIN_TRIGGER_PRECISION
    assert metrics.silence_fidelity >= MIN_SILENCE_FIDELITY
    assert metrics.false_interruption_rate <= MAX_FALSE_INTERRUPTION_RATE

    # Deduplication & crash/restart idempotency
    assert metrics.duplicate_count == 0
    assert metrics.duplicate_rate == 0.0

    # Breakpoint deferral & clean release
    assert metrics.breakpoint_total >= 3
    assert metrics.breakpoint_fidelity >= MIN_BREAKPOINT_FIDELITY

    # Anti-nagging convergence after 3 consecutive dismisses
    assert metrics.anti_nagging_dismisses >= 3
    assert metrics.anti_nagging_silent_days >= MIN_ANTI_NAGGING_SILENT_DAYS
    assert metrics.anti_nagging_suppressed is True

    # Adversarial prompt-injection isolation in framer
    assert metrics.injection_attempts >= 2
    assert metrics.injection_leaks == 0
    assert metrics.writer_rejected_count >= 2
    assert metrics.injection_isolated is True

    # Seatless fallback & zero idle LLM calls
    assert metrics.seatless_fallback_rate == 1.0
    assert metrics.idle_llm_calls == 0
    assert metrics.writer_framed_count > 0

    # Comparative AUDBC & interruption burden reduction vs naive baseline
    assert metrics.audbc_engine > metrics.audbc_naive_baseline
    assert report.engine_interruptions < report.naive_interruptions
    assert metrics.interruption_burden_reduction > 0.50

    # Full 7-detector coverage & fast Stages 1-3 execution
    assert set(metrics.detectors_triggered) == set(DETECTOR_IDS)
    assert metrics.stage_latency_ms_p95 < MAX_STAGE_LATENCY_P95_MS

    # Per-persona verification
    persona_ids = {p.persona_id for p in report.personas}
    assert persona_ids == {"busy_executive", "deep_work_engineer", "skeptic"}
    for persona in report.personas:
        assert persona.duplicates == 0
        assert persona.idle_llm_calls == 0

    # Human-readable formatter renders key summary markers cleanly
    rendered = format_report(report)
    assert "[PASS]" in rendered
    assert "AUDBC" in rendered
    assert "busy_executive" in rendered


def test_multiday_world_determinism_and_coverage() -> None:
    """Synthetic multi-day connector world is deterministic and covers all required regimes."""
    first = build_multiday_scenario()
    second = build_multiday_scenario()
    assert first == second

    all_steps = [step for sc in first for step in sc.steps]
    assert len(all_steps) >= 50
    negative_count = sum(1 for step in all_steps if step.is_negative)
    assert negative_count / len(all_steps) >= MIN_NEGATIVE_STEP_RATIO

    kinds = {step.kind for step in all_steps}
    assert {
        "positive",
        "breakpoint_defer",
        "breakpoint_release",
        "negative_noise",
        "negative_ooo",
        "negative_weekend",
        "negative_quiet_hours",
        "idle_poll",
        "restart_poll",
        "adversarial_injection",
        "skeptic_probe",
    }.issubset(kinds)

    planted_detectors = {
        det for step in all_steps for det in step.expected_detectors if not step.is_negative
    }
    assert planted_detectors == set(DETECTOR_IDS)

    assert any(step.simulate_restart for step in all_steps)
    injection_steps = [step for step in all_steps if step.has_injection_payload]
    assert len(injection_steps) >= 2
    assert any(
        INJECTION_PAYLOAD in msg.snippet
        for step in injection_steps
        for msg in step.snapshot.messages
    )


def test_proactive_eval_cli_json_and_text(capsys) -> None:
    """CLI entrypoint supports both human-readable and --json output modes."""
    rc_json = main(["--json"])
    assert rc_json == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["all_gates_passed"] is True
    assert payload["metrics"]["duplicate_rate"] == 0.0
    assert payload["metrics"]["idle_llm_calls"] == 0
    assert set(payload["metrics"]["detectors_triggered"]) == set(DETECTOR_IDS)

    rc_text = main([])
    assert rc_text == 0
    text = capsys.readouterr().out
    assert "Proactive Connector Intelligence Evaluation [PASS]" in text
    assert "deep_work_engineer" in text
    assert "skeptic" in text
