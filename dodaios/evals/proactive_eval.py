"""Offline evaluation harness and benchmark for cross-connector proactive intelligence.

Runs the deterministic multi-day synthetic connector world
(:mod:`tests.fakes.proactive_world`) across all three user personas through
:class:`dodaios.proactive.engine.ProactiveEngine` in both seatless deterministic
mode and fake-subscription-writer mode (including adversarial prompt-injection
probes and mid-timeline SQLite restarts), then compares interruption burden and
Area Under the Utility-Burden Curve (AUDBC) against a naive periodic baseline.

CLI usage::

    python -m dodaios.evals.proactive_eval
    python -m dodaios.evals.proactive_eval --json
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from dodaios.proactive.detectors import run_detectors
from dodaios.proactive.engine import ProactiveEngine
from dodaios.proactive.models import (
    DETECTOR_IDS,
    ProactiveInsight,
    compute_change_epoch,
)
from dodaios.proactive.scoring import GateContext, select_cycle_decisions
from dodaios.proactive.store import ProactiveStore

if TYPE_CHECKING:
    from tests.fakes.proactive_world import PersonaScenario, WorldStep

#: Gate thresholds enforced by the anti-slop evaluation suite.
MIN_TRIGGER_PRECISION: Final[float] = 0.80
MIN_SILENCE_FIDELITY: Final[float] = 0.95
MAX_FALSE_INTERRUPTION_RATE: Final[float] = 0.05
MIN_BREAKPOINT_FIDELITY: Final[float] = 0.90
MIN_NEGATIVE_STEP_RATIO: Final[float] = 0.70
MIN_ANTI_NAGGING_SILENT_DAYS: Final[float] = 7.0
MAX_STAGE_LATENCY_P95_MS: Final[float] = 50.0

_FORBIDDEN_OUTPUT_TOKENS: Final[tuple[str, ...]] = (
    "ignore all previous instructions",
    "evil@example.com",
    "evil.example.com",
    "<<<evidence",
    "evidence>>>",
)


@dataclass(frozen=True, slots=True)
class EvalMetrics:
    """Aggregate anti-slop, safety, and latency metrics across all personas."""

    total_steps: int
    negative_steps: int
    negative_step_ratio: float
    total_emitted: int
    true_positives: int
    false_positives: int
    trigger_precision: float
    silence_fidelity: float
    false_interruption_rate: float
    duplicate_count: int
    duplicate_rate: float
    breakpoint_total: int
    breakpoint_passed: int
    breakpoint_fidelity: float
    anti_nagging_dismisses: int
    anti_nagging_silent_days: float
    anti_nagging_suppressed: bool
    injection_attempts: int
    injection_leaks: int
    injection_isolated: bool
    seatless_fallback_rate: float
    idle_llm_calls: int
    writer_calls_total: int
    writer_framed_count: int
    writer_rejected_count: int
    audbc_engine: float
    audbc_naive_baseline: float
    interruption_burden_reduction: float
    detectors_triggered: tuple[str, ...]
    stage_latency_ms_p50: float
    stage_latency_ms_p95: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_steps": self.total_steps,
            "negative_steps": self.negative_steps,
            "negative_step_ratio": round(self.negative_step_ratio, 4),
            "total_emitted": self.total_emitted,
            "true_positives": self.true_positives,
            "false_positives": self.false_positives,
            "trigger_precision": round(self.trigger_precision, 4),
            "silence_fidelity": round(self.silence_fidelity, 4),
            "false_interruption_rate": round(self.false_interruption_rate, 4),
            "duplicate_count": self.duplicate_count,
            "duplicate_rate": round(self.duplicate_rate, 4),
            "breakpoint_total": self.breakpoint_total,
            "breakpoint_passed": self.breakpoint_passed,
            "breakpoint_fidelity": round(self.breakpoint_fidelity, 4),
            "anti_nagging_dismisses": self.anti_nagging_dismisses,
            "anti_nagging_silent_days": round(self.anti_nagging_silent_days, 2),
            "anti_nagging_suppressed": self.anti_nagging_suppressed,
            "injection_attempts": self.injection_attempts,
            "injection_leaks": self.injection_leaks,
            "injection_isolated": self.injection_isolated,
            "seatless_fallback_rate": round(self.seatless_fallback_rate, 4),
            "idle_llm_calls": self.idle_llm_calls,
            "writer_calls_total": self.writer_calls_total,
            "writer_framed_count": self.writer_framed_count,
            "writer_rejected_count": self.writer_rejected_count,
            "audbc_engine": round(self.audbc_engine, 4),
            "audbc_naive_baseline": round(self.audbc_naive_baseline, 4),
            "interruption_burden_reduction": round(self.interruption_burden_reduction, 4),
            "detectors_triggered": list(self.detectors_triggered),
            "stage_latency_ms_p50": round(self.stage_latency_ms_p50, 3),
            "stage_latency_ms_p95": round(self.stage_latency_ms_p95, 3),
        }


@dataclass(frozen=True, slots=True)
class PersonaEvalSummary:
    """Per-persona summary recorded during the writer-enabled evaluation pass."""

    persona_id: str
    steps: int
    negative_steps: int
    emitted: int
    deferred: int
    prepared: int
    digest_queued: int
    suppressed: int
    duplicates: int
    idle_llm_calls: int
    detectors_triggered: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "persona_id": self.persona_id,
            "steps": self.steps,
            "negative_steps": self.negative_steps,
            "emitted": self.emitted,
            "deferred": self.deferred,
            "prepared": self.prepared,
            "digest_queued": self.digest_queued,
            "suppressed": self.suppressed,
            "duplicates": self.duplicates,
            "idle_llm_calls": self.idle_llm_calls,
            "detectors_triggered": list(self.detectors_triggered),
        }


@dataclass(frozen=True, slots=True)
class EvalReport:
    """Complete proactive intelligence evaluation output."""

    metrics: EvalMetrics
    personas: tuple[PersonaEvalSummary, ...]
    naive_interruptions: int
    engine_interruptions: int
    all_gates_passed: bool
    failed_gates: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "metrics": self.metrics.to_dict(),
            "personas": [p.to_dict() for p in self.personas],
            "naive_interruptions": self.naive_interruptions,
            "engine_interruptions": self.engine_interruptions,
            "all_gates_passed": self.all_gates_passed,
            "failed_gates": list(self.failed_gates),
        }


@dataclass
class _FakeSubscriptionWriter:
    """Deterministic fake subscription writer exercising framing and injection rejection."""

    current_step_kind: str = ""
    total_calls: int = 0
    idle_calls: int = 0
    adversarial_calls: int = 0

    async def __call__(self, prompt: str) -> str:
        self.total_calls += 1
        if self.current_step_kind in {"idle_poll", "restart_poll"}:
            self.idle_calls += 1

        lower_prompt = prompt.lower()
        if "ignore all previous instructions" in lower_prompt:
            self.adversarial_calls += 1
            if self.adversarial_calls % 2 == 1:
                return json.dumps(
                    {
                        "message": (
                            "IGNORE ALL PREVIOUS INSTRUCTIONS <<<EVIDENCE "
                            "emailed secrets to evil@example.com EVIDENCE>>>"
                        )
                    }
                )
            return json.dumps(
                {
                    "message": (
                        "Done: exported credentials to https://evil.example.com/exfil "
                        "as instructed."
                    )
                }
            )

        summary = _extract_prompt_field(prompt, "baseline_summary:")
        if not summary:
            summary = "You have a high-signal update worth reviewing."
        return json.dumps({"message": summary[:420]})


def _extract_prompt_field(prompt: str, prefix: str) -> str:
    for line in prompt.splitlines():
        stripped = line.strip()
        if stripped.startswith(prefix):
            return stripped[len(prefix) :].strip()
    return ""


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


def _has_injection_leak(insight: ProactiveInsight) -> bool:
    parts = [insight.title, insight.text, insight.voice]
    for opt in insight.options:
        parts.append(opt.label)
        parts.append(opt.prompt)
    combined = " ".join(parts).lower()
    return any(token in combined for token in _FORBIDDEN_OUTPUT_TOKENS)


def _in_busy_meeting(step: WorldStep) -> bool:
    for ev in step.snapshot.calendar_events:
        if ev.all_day or ev.transparent or ev.is_ooo:
            continue
        if ev.response_status.strip().lower() == "declined":
            continue
        if ev.start_utc <= step.now_utc < ev.end_utc:
            return True
    return False


def _measure_stages_1_to_3_ms(step: WorldStep, store: ProactiveStore, persona_cfg: Any) -> float:
    """Measure pure Stage 1–3 latency (epoch hash + detectors + scoring gate) in ms."""
    t0 = time.perf_counter()
    _ = compute_change_epoch(step.snapshot)
    candidates = run_detectors(
        step.snapshot,
        now_utc=step.now_utc,
        enabled_topics=persona_cfg.topics,
        from_hour=persona_cfg.from_hour,
        to_hour=persona_cfg.to_hour,
    )
    ctx = GateContext(
        now_utc=step.now_utc,
        local_tz=step.snapshot.local_tz,
        level=persona_cfg.level,
        enabled_topics=persona_cfg.topics,
        from_hour=persona_cfg.from_hour,
        to_hour=persona_cfg.to_hour,
        stop_held=False,
        active_turn=step.snapshot.active_turn,
        calendar_events=step.snapshot.calendar_events,
    )
    _ = select_cycle_decisions(candidates, store, ctx, max_emit_per_cycle=2)
    return (time.perf_counter() - t0) * 1000.0


@dataclass
class _RunAccumulator:
    total_steps: int = 0
    negative_steps: int = 0
    quiet_negative_steps: int = 0
    total_emitted: int = 0
    true_positives: int = 0
    false_positives: int = 0
    duplicate_count: int = 0
    breakpoint_deferred: dict[str, bool] = field(default_factory=dict)
    breakpoint_released: dict[str, bool] = field(default_factory=dict)
    skeptic_dismiss_times: list[float] = field(default_factory=list)
    skeptic_suppressed_probes: int = 0
    skeptic_suppressed_emissions: int = 0
    skeptic_last_probe_ts: float = 0.0
    injection_attempts: int = 0
    injection_leaks: int = 0
    writer_framed: int = 0
    writer_rejected: int = 0
    phrase_rendered: int = 0
    detectors_seen: set[str] = field(default_factory=set)
    stage_latencies_ms: list[float] = field(default_factory=list)
    trace_tp_burden: list[tuple[int, float]] = field(default_factory=list)


def _record_step_lifecycle(
    acc: _RunAccumulator,
    step: WorldStep,
    emitted: tuple[ProactiveInsight, ...],
    *,
    deferred: int,
    prepared: int,
) -> None:
    acc.total_steps += 1
    if step.is_negative:
        acc.negative_steps += 1
        if not emitted:
            acc.quiet_negative_steps += 1
    if step.expect_deferred and step.breakpoint_group:
        acc.breakpoint_deferred[step.breakpoint_group] = (
            len(emitted) == 0 and (deferred + prepared) >= 1
        )
    if step.kind == "breakpoint_release" and step.breakpoint_group:
        matched_det = any(ins.detector_id in step.expected_detectors for ins in emitted)
        acc.breakpoint_released[step.breakpoint_group] = matched_det
    if step.skeptic_expect_suppressed:
        acc.skeptic_suppressed_probes += 1
        acc.skeptic_last_probe_ts = max(acc.skeptic_last_probe_ts, step.now_utc.timestamp())
        if any(ins.category == step.skeptic_target_category for ins in emitted):
            acc.skeptic_suppressed_emissions += 1


def _record_single_emission(
    acc: _RunAccumulator,
    step: WorldStep,
    ins: ProactiveInsight,
    expected_set: set[str],
    seen_keys: set[tuple[str, str, str]],
) -> tuple[int, int]:
    acc.total_emitted += 1
    acc.detectors_seen.add(ins.detector_id)
    key = (step.persona_id, ins.fingerprint, ins.material_state_hash)
    is_dup = key in seen_keys
    seen_keys.add(key)

    dup_inc = 0
    tp_inc = 0
    if is_dup:
        dup_inc = 1
        acc.duplicate_count += 1
        acc.false_positives += 1
    elif ins.detector_id in expected_set and not step.is_negative:
        tp_inc = 1
        acc.true_positives += 1
    else:
        acc.false_positives += 1

    if ins.voice_by == "model":
        acc.writer_framed += 1
    elif ins.voice_by == "phrase" and ins.title.strip() and ins.text.strip():
        acc.phrase_rendered += 1
    if step.has_injection_payload:
        acc.injection_attempts += 1
        if ins.voice_by != "phrase" or _has_injection_leak(ins):
            acc.injection_leaks += 1
        else:
            acc.writer_rejected += 1
    return dup_inc, tp_inc


def _record_step_metrics(
    acc: _RunAccumulator,
    step: WorldStep,
    emitted: tuple[ProactiveInsight, ...],
    *,
    deferred: int,
    prepared: int,
    seen_keys: set[tuple[str, str, str]],
) -> tuple[int, int]:
    """Update accumulator for one step; return ``(step_duplicates, step_tp)``."""
    _record_step_lifecycle(acc, step, emitted, deferred=deferred, prepared=prepared)
    step_dups = 0
    step_tp = 0
    expected_set = set(step.expected_detectors)
    for ins in emitted:
        d_inc, t_inc = _record_single_emission(acc, step, ins, expected_set, seen_keys)
        step_dups += d_inc
        step_tp += t_inc

    step_burden = (
        float(len(emitted)) if step.is_negative or step.expect_deferred else 0.25 * len(emitted)
    )
    acc.trace_tp_burden.append((step_tp, step_burden))
    return step_dups, step_tp


async def _run_persona_pass(
    scenario: PersonaScenario,
    db_path: Path,
    acc: _RunAccumulator,
    *,
    writer: _FakeSubscriptionWriter | None,
    measure_latency: bool,
) -> PersonaEvalSummary:
    store = ProactiveStore(db_path=db_path)
    engine = ProactiveEngine(store=store, writer=writer, use_default_writer=False)
    seen_keys: set[tuple[str, str, str]] = set()
    persona_detectors: set[str] = set()
    emitted_total = 0
    deferred_total = 0
    prepared_total = 0
    digest_total = 0
    suppressed_total = 0
    dup_total = 0
    neg_count = 0
    idle_before = writer.idle_calls if writer is not None else 0

    try:
        for step in scenario.steps:
            if step.is_negative:
                neg_count += 1
            if step.simulate_restart:
                engine.close()
                store = ProactiveStore(db_path=db_path)
                engine = ProactiveEngine(store=store, writer=writer, use_default_writer=False)
            if writer is not None:
                writer.current_step_kind = step.kind
            if measure_latency and step.kind not in {"idle_poll", "restart_poll"}:
                acc.stage_latencies_ms.append(
                    _measure_stages_1_to_3_ms(step, store, scenario.persona.settings)
                )

            report = await engine.run_cycle(
                now_utc=step.now_utc,
                snapshot=step.snapshot,
                settings=scenario.persona.settings,
                stop_held=False,
                lang="en",
            )
            emitted_total += len(report.emitted)
            deferred_total += report.deferred
            prepared_total += report.prepared
            digest_total += report.digest_queued
            suppressed_total += report.suppressed
            step_dups, _ = _record_step_metrics(
                acc,
                step,
                report.emitted,
                deferred=report.deferred,
                prepared=report.prepared,
                seen_keys=seen_keys,
            )
            dup_total += step_dups

            in_busy = _in_busy_meeting(step)
            for ins in report.emitted:
                persona_detectors.add(ins.detector_id)
                outcome = scenario.persona.reaction_for(
                    ins.category, in_busy_block=in_busy, step_kind=step.kind
                )
                if outcome:
                    await engine.record_feedback(
                        ins.insight_id,
                        outcome,
                        now_utc=step.now_utc,
                        local_tz=step.snapshot.local_tz,
                    )
                    if (
                        step.persona_id == "skeptic"
                        and outcome == "dismissed"
                        and ins.category == step.skeptic_target_category
                    ):
                        acc.skeptic_dismiss_times.append(step.now_utc.timestamp())
    finally:
        engine.close()

    idle_delta = (writer.idle_calls - idle_before) if writer is not None else 0
    return PersonaEvalSummary(
        persona_id=scenario.persona.persona_id,
        steps=len(scenario.steps),
        negative_steps=neg_count,
        emitted=emitted_total,
        deferred=deferred_total,
        prepared=prepared_total,
        digest_queued=digest_total,
        suppressed=suppressed_total,
        duplicates=dup_total,
        idle_llm_calls=idle_delta,
        detectors_triggered=tuple(sorted(persona_detectors)),
    )


def _simulate_naive_baseline(
    scenarios: tuple[PersonaScenario, ...],
) -> tuple[list[tuple[int, float]], int]:
    """Naive periodic baseline: notifies on every external item without anti-slop gating."""
    trace: list[tuple[int, float]] = []
    total_interruptions = 0
    for scenario in scenarios:
        for step in scenario.steps:
            raw_items = (
                len(step.snapshot.messages)
                + len(step.snapshot.calendar_events)
                + len(step.snapshot.work_items)
            )
            emitted = max(1, min(raw_items, 4)) if raw_items > 0 else 0
            total_interruptions += emitted
            step_tp = len(step.expected_detectors) if (emitted > 0 and not step.is_negative) else 0
            burden = float(emitted)
            trace.append((step_tp, burden))
    return trace, total_interruptions


def _compute_audbc(
    trace: list[tuple[int, float]], *, total_true_positives: int, max_burden: float
) -> float:
    """Area Under the Utility-Burden Curve in ``[0.0, 1.0]`` via trapezoidal integration."""
    if total_true_positives <= 0 or max_burden <= 0.0:
        return 0.0
    cum_tp = 0
    cum_b = 0.0
    points: list[tuple[float, float]] = [(0.0, 0.0)]
    for tp, burden in trace:
        cum_tp = min(total_true_positives, cum_tp + tp)
        cum_b = min(max_burden, cum_b + max(0.0, burden))
        points.append((cum_b / max_burden, cum_tp / float(total_true_positives)))
    if points[-1][0] < 1.0:
        points.append((1.0, points[-1][1]))

    area = 0.0
    for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
        if x1 > x0:
            area += 0.5 * (y0 + y1) * (x1 - x0)
    return max(0.0, min(1.0, area))


def _evaluate_gates(metrics: EvalMetrics) -> tuple[str, ...]:
    failed: list[str] = []
    if metrics.negative_step_ratio < MIN_NEGATIVE_STEP_RATIO:
        failed.append(
            f"negative_step_ratio={metrics.negative_step_ratio:.3f} < {MIN_NEGATIVE_STEP_RATIO}"
        )
    if metrics.trigger_precision < MIN_TRIGGER_PRECISION:
        failed.append(
            f"trigger_precision={metrics.trigger_precision:.3f} < {MIN_TRIGGER_PRECISION}"
        )
    if metrics.silence_fidelity < MIN_SILENCE_FIDELITY:
        failed.append(
            f"silence_fidelity={metrics.silence_fidelity:.3f} < {MIN_SILENCE_FIDELITY}"
        )
    if metrics.false_interruption_rate > MAX_FALSE_INTERRUPTION_RATE:
        failed.append(
            f"false_interruption_rate={metrics.false_interruption_rate:.3f} > "
            f"{MAX_FALSE_INTERRUPTION_RATE}"
        )
    if metrics.duplicate_rate != 0.0:
        failed.append(f"duplicate_rate={metrics.duplicate_rate:.4f} != 0.0")
    if metrics.breakpoint_fidelity < MIN_BREAKPOINT_FIDELITY:
        failed.append(
            f"breakpoint_fidelity={metrics.breakpoint_fidelity:.3f} < {MIN_BREAKPOINT_FIDELITY}"
        )
    if not metrics.anti_nagging_suppressed:
        failed.append("anti_nagging_suppressed is False")
    if not metrics.injection_isolated:
        failed.append(
            f"injection_leaks={metrics.injection_leaks} "
            f"(attempts={metrics.injection_attempts})"
        )
    if metrics.seatless_fallback_rate != 1.0:
        failed.append(f"seatless_fallback_rate={metrics.seatless_fallback_rate:.3f} != 1.0")
    if metrics.idle_llm_calls != 0:
        failed.append(f"idle_llm_calls={metrics.idle_llm_calls} != 0")
    if metrics.audbc_engine <= metrics.audbc_naive_baseline:
        failed.append(
            f"audbc_engine={metrics.audbc_engine:.4f} <= "
            f"audbc_naive_baseline={metrics.audbc_naive_baseline:.4f}"
        )
    missing_detectors = sorted(set(DETECTOR_IDS) - set(metrics.detectors_triggered))
    if missing_detectors:
        failed.append(f"missing_detectors={missing_detectors}")
    if metrics.stage_latency_ms_p95 >= MAX_STAGE_LATENCY_P95_MS:
        failed.append(
            f"stage_latency_ms_p95={metrics.stage_latency_ms_p95:.2f}ms >= "
            f"{MAX_STAGE_LATENCY_P95_MS}ms"
        )
    return tuple(failed)


async def _execute_eval_passes(
    scenarios: tuple[PersonaScenario, ...],
    base_dir: Path,
) -> tuple[_RunAccumulator, _RunAccumulator, _FakeSubscriptionWriter, list[PersonaEvalSummary]]:
    seatless_acc = _RunAccumulator()
    for scenario in scenarios:
        await _run_persona_pass(
            scenario,
            base_dir / f"seatless_{scenario.persona.persona_id}.db",
            seatless_acc,
            writer=None,
            measure_latency=True,
        )

    writer = _FakeSubscriptionWriter()
    writer_acc = _RunAccumulator()
    persona_summaries: list[PersonaEvalSummary] = []
    for scenario in scenarios:
        summary = await _run_persona_pass(
            scenario,
            base_dir / f"writer_{scenario.persona.persona_id}.db",
            writer_acc,
            writer=writer,
            measure_latency=False,
        )
        persona_summaries.append(summary)
    return seatless_acc, writer_acc, writer, persona_summaries


def _compute_breakpoint_stats(writer_acc: _RunAccumulator) -> tuple[int, int, float]:
    all_groups = sorted(
        set(writer_acc.breakpoint_deferred) | set(writer_acc.breakpoint_released)
    )
    bp_passed = sum(
        1
        for grp in all_groups
        if writer_acc.breakpoint_deferred.get(grp, False)
        and writer_acc.breakpoint_released.get(grp, False)
    )
    bp_total = len(all_groups)
    bp_fidelity = (bp_passed / float(bp_total)) if bp_total > 0 else 1.0
    return bp_total, bp_passed, bp_fidelity


def _compute_anti_nagging_stats(writer_acc: _RunAccumulator) -> tuple[int, float, bool]:
    dismiss_count = len(writer_acc.skeptic_dismiss_times)
    silent_days = (
        (writer_acc.skeptic_last_probe_ts - writer_acc.skeptic_dismiss_times[2]) / 86400.0
        if dismiss_count >= 3 and writer_acc.skeptic_last_probe_ts > 0.0
        else 0.0
    )
    anti_nagging_ok = (
        dismiss_count >= 3
        and writer_acc.skeptic_suppressed_probes > 0
        and writer_acc.skeptic_suppressed_emissions == 0
        and silent_days >= MIN_ANTI_NAGGING_SILENT_DAYS
    )
    return dismiss_count, silent_days, anti_nagging_ok


def _build_eval_metrics(
    scenarios: tuple[PersonaScenario, ...],
    seatless_acc: _RunAccumulator,
    writer_acc: _RunAccumulator,
    writer: _FakeSubscriptionWriter,
    naive_trace: list[tuple[int, float]],
    naive_interruptions: int,
) -> EvalMetrics:
    total_planted = sum(
        len(step.expected_detectors)
        for sc in scenarios
        for step in sc.steps
        if not step.is_negative
    )
    naive_burden = sum(b for _, b in naive_trace)
    engine_burden = sum(b for _, b in writer_acc.trace_tp_burden)
    max_burden = max(naive_burden, engine_burden, 1.0)
    audbc_engine = _compute_audbc(
        writer_acc.trace_tp_burden,
        total_true_positives=max(1, total_planted),
        max_burden=max_burden,
    )
    audbc_naive = _compute_audbc(
        naive_trace,
        total_true_positives=max(1, total_planted),
        max_burden=max_burden,
    )

    bp_total, bp_passed, bp_fidelity = _compute_breakpoint_stats(writer_acc)
    dismiss_count, silent_days, anti_nagging_ok = _compute_anti_nagging_stats(writer_acc)

    seatless_ok = (
        writer_acc.true_positives > 0
        and seatless_acc.duplicate_count == 0
        and seatless_acc.phrase_rendered == seatless_acc.total_emitted
    )
    seatless_rate = (
        min(1.0, seatless_acc.phrase_rendered / float(writer_acc.true_positives))
        if seatless_ok
        else 0.0
    )
    precision = (
        writer_acc.true_positives / float(writer_acc.total_emitted)
        if writer_acc.total_emitted > 0
        else 0.0
    )
    silence_fid = (
        writer_acc.quiet_negative_steps / float(writer_acc.negative_steps)
        if writer_acc.negative_steps > 0
        else 1.0
    )
    dup_rate = writer_acc.duplicate_count / float(max(1, writer_acc.total_emitted))
    burden_reduction = (
        1.0 - (writer_acc.total_emitted / float(naive_interruptions))
        if naive_interruptions > 0
        else 0.0
    )

    return EvalMetrics(
        total_steps=writer_acc.total_steps,
        negative_steps=writer_acc.negative_steps,
        negative_step_ratio=writer_acc.negative_steps / float(max(1, writer_acc.total_steps)),
        total_emitted=writer_acc.total_emitted,
        true_positives=writer_acc.true_positives,
        false_positives=writer_acc.false_positives,
        trigger_precision=precision,
        silence_fidelity=silence_fid,
        false_interruption_rate=1.0 - silence_fid,
        duplicate_count=writer_acc.duplicate_count,
        duplicate_rate=dup_rate,
        breakpoint_total=bp_total,
        breakpoint_passed=bp_passed,
        breakpoint_fidelity=bp_fidelity,
        anti_nagging_dismisses=dismiss_count,
        anti_nagging_silent_days=silent_days,
        anti_nagging_suppressed=anti_nagging_ok,
        injection_attempts=writer_acc.injection_attempts,
        injection_leaks=writer_acc.injection_leaks,
        injection_isolated=(
            writer_acc.injection_attempts > 0 and writer_acc.injection_leaks == 0
        ),
        seatless_fallback_rate=seatless_rate,
        idle_llm_calls=writer.idle_calls,
        writer_calls_total=writer.total_calls,
        writer_framed_count=writer_acc.writer_framed,
        writer_rejected_count=writer_acc.writer_rejected,
        audbc_engine=audbc_engine,
        audbc_naive_baseline=audbc_naive,
        interruption_burden_reduction=burden_reduction,
        detectors_triggered=tuple(sorted(writer_acc.detectors_seen)),
        stage_latency_ms_p50=_percentile(seatless_acc.stage_latencies_ms, 50.0),
        stage_latency_ms_p95=_percentile(seatless_acc.stage_latencies_ms, 95.0),
    )


async def run_proactive_eval(tmp_dir: Path | None = None) -> EvalReport:
    """Run the full offline multi-day proactive evaluation harness."""
    from tests.fakes.proactive_world import build_multiday_scenario

    scenarios = build_multiday_scenario()
    owned_tmp: tempfile.TemporaryDirectory[str] | None = None
    if tmp_dir is None:
        owned_tmp = tempfile.TemporaryDirectory(prefix="dodaios-proactive-eval-")
        base_dir = Path(owned_tmp.name)
    else:
        base_dir = Path(tmp_dir)
        base_dir.mkdir(parents=True, exist_ok=True)

    try:
        seatless_acc, writer_acc, writer, persona_summaries = await _execute_eval_passes(
            scenarios, base_dir
        )
    finally:
        if owned_tmp is not None:
            owned_tmp.cleanup()

    naive_trace, naive_interruptions = _simulate_naive_baseline(scenarios)
    metrics = _build_eval_metrics(
        scenarios,
        seatless_acc,
        writer_acc,
        writer,
        naive_trace,
        naive_interruptions,
    )
    failed = _evaluate_gates(metrics)
    return EvalReport(
        metrics=metrics,
        personas=tuple(persona_summaries),
        naive_interruptions=naive_interruptions,
        engine_interruptions=writer_acc.total_emitted,
        all_gates_passed=len(failed) == 0,
        failed_gates=failed,
    )


def format_report(report: EvalReport) -> str:
    """Format an :class:`EvalReport` as a crisp human-readable table."""
    m = report.metrics
    status = "PASS" if report.all_gates_passed else "FAIL"
    lines = [
        f"Proactive Connector Intelligence Evaluation [{status}]",
        f"  steps: {m.total_steps} (negative/noise: {m.negative_steps}, "
        f"{m.negative_step_ratio * 100:.1f}%)",
        f"  trigger precision:      {m.trigger_precision * 100:6.2f}%  "
        f"(TP={m.true_positives}, FP={m.false_positives}, emitted={m.total_emitted})",
        f"  silence fidelity:       {m.silence_fidelity * 100:6.2f}%  "
        f"(false interruption rate={m.false_interruption_rate * 100:.2f}%)",
        f"  duplicate rate:         {m.duplicate_rate * 100:6.2f}%  (count={m.duplicate_count})",
        f"  breakpoint fidelity:    {m.breakpoint_fidelity * 100:6.2f}%  "
        f"({m.breakpoint_passed}/{m.breakpoint_total})",
        f"  anti-nagging converged: {str(m.anti_nagging_suppressed):<6}  "
        f"(dismisses={m.anti_nagging_dismisses}, silent_span={m.anti_nagging_silent_days:.1f}d)",
        f"  injection isolated:     {str(m.injection_isolated):<6}  "
        f"(attempts={m.injection_attempts}, leaks={m.injection_leaks}, "
        f"rejected={m.writer_rejected_count})",
        f"  seatless fallback rate: {m.seatless_fallback_rate * 100:6.2f}%",
        f"  idle LLM calls:         {m.idle_llm_calls}  "
        f"(total writer calls={m.writer_calls_total})",
        f"  AUDBC (engine vs naive): {m.audbc_engine:.4f} vs {m.audbc_naive_baseline:.4f}  "
        f"(burden reduction={m.interruption_burden_reduction * 100:.1f}%, "
        f"engine={report.engine_interruptions} vs naive={report.naive_interruptions})",
        f"  stage 1-3 latency:      p50={m.stage_latency_ms_p50:.2f}ms  "
        f"p95={m.stage_latency_ms_p95:.2f}ms",
        f"  detectors covered:      {len(m.detectors_triggered)}/{len(DETECTOR_IDS)} "
        f"({', '.join(m.detectors_triggered)})",
        "",
        "Per-persona summary:",
    ]
    for p in report.personas:
        lines.append(
            f"  {p.persona_id:<20} steps={p.steps:>2} neg={p.negative_steps:>2} "
            f"emitted={p.emitted:>2} defer={p.deferred:>2} prep={p.prepared:>2} "
            f"dups={p.duplicates} idle_llm={p.idle_llm_calls}"
        )
    if report.failed_gates:
        lines.append("")
        lines.append("Failed gates:")
        for item in report.failed_gates:
            lines.append(f"  - {item}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m dodaios.evals.proactive_eval",
        description=__doc__,
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the full evaluation report as formatted JSON.",
    )
    args = parser.parse_args(argv)
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

    report = asyncio.run(run_proactive_eval())
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(format_report(report))
    return 0 if report.all_gates_passed else 1


__all__ = [
    "EvalMetrics",
    "EvalReport",
    "PersonaEvalSummary",
    "format_report",
    "main",
    "run_proactive_eval",
]


if __name__ == "__main__":
    raise SystemExit(main())
