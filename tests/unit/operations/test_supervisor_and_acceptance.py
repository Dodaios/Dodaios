"""Unit tests for OperationsSupervisor, causal failure diagnostics, and RuntimeAcceptanceGate."""

from __future__ import annotations

import asyncio

import pytest

from dodaios.operations import (
    AcceptanceReport,
    OperationsSupervisor,
    RuntimeAcceptanceGate,
    compute_backoff_s,
)


def test_compute_backoff_is_exponential_and_bounded() -> None:
    assert compute_backoff_s(0, base_backoff_s=1.0, max_backoff_s=10.0) == 0.0
    assert compute_backoff_s(1, base_backoff_s=1.0, max_backoff_s=10.0) == 1.0
    assert compute_backoff_s(2, base_backoff_s=1.0, max_backoff_s=10.0) == 2.0
    assert compute_backoff_s(3, base_backoff_s=1.0, max_backoff_s=10.0) == 4.0
    assert compute_backoff_s(4, base_backoff_s=1.0, max_backoff_s=10.0) == 8.0
    assert compute_backoff_s(5, base_backoff_s=1.0, max_backoff_s=10.0) == 10.0


def test_supervisor_preserves_root_cause_across_secondary_retry_errors() -> None:
    now = 100.0
    probe_calls = 0
    recover_calls = 0

    def probe() -> bool:
        nonlocal probe_calls
        probe_calls += 1
        if probe_calls == 1:
            raise ConnectionRefusedError("primary socket closed")
        if probe_calls == 2:
            raise TimeoutError("retry probe timed out")
        return True

    def recover() -> None:
        nonlocal recover_calls
        recover_calls += 1
        if recover_calls == 1:
            raise OSError("secondary restart lock busy")

    sup = OperationsSupervisor(clock=lambda: now)
    sup.register_subsystem(
        "voice_engine",
        probe,
        recover=recover,
        max_retries=4,
        base_backoff_s=2.0,
        max_backoff_s=16.0,
    )

    # Attempt 1: probe fails with ConnectionRefusedError, recovery fails with OSError
    s1 = sup.check_subsystem("voice_engine", now=now)
    assert not s1.healthy
    assert s1.consecutive_failures == 1
    assert s1.backoff_s == 2.0
    assert s1.next_retry_at == 102.0
    assert s1.causal_record is not None
    # Root cause MUST remain ConnectionRefusedError, NOT overwritten by OSError
    assert s1.causal_record.root_cause_type == "ConnectionRefusedError"
    assert s1.causal_record.root_cause_message == "primary socket closed"
    assert s1.causal_record.last_error_type == "OSError"
    assert len(s1.causal_record.evidence_chain) == 2

    # Attempt 2 before backoff expires -> recovery skipped, probe fails with TimeoutError
    s2 = sup.check_subsystem("voice_engine", now=101.0)
    assert recover_calls == 1  # backoff prevented hammering recovery
    assert s2.consecutive_failures == 2
    assert s2.backoff_s == 4.0
    assert s2.causal_record is not None
    assert s2.causal_record.root_cause_type == "ConnectionRefusedError"
    assert s2.causal_record.last_error_type == "TimeoutError"
    assert len(s2.causal_record.evidence_chain) == 3

    # Attempt 3 after backoff -> probe recovers cleanly and archives causal chain
    s3 = sup.check_subsystem("voice_engine", now=110.0)
    assert s3.healthy
    assert s3.consecutive_failures == 0
    assert s3.causal_record is None
    history = sup.failure_history("voice_engine")
    assert len(history) == 1
    assert history[0].recovered is True
    assert history[0].root_cause_type == "ConnectionRefusedError"
    assert len(history[0].evidence_chain) == 3


def test_supervisor_async_recovery_and_max_retries() -> None:
    recovered_flag = {"ok": False}

    async def probe() -> bool:
        return recovered_flag["ok"]

    async def recover() -> None:
        recovered_flag["ok"] = True

    sup = OperationsSupervisor()
    sup.register_subsystem("mcp_gateway", probe, recover=recover, max_retries=3)

    status = asyncio.run(sup.check_subsystem_async("mcp_gateway"))
    assert status.healthy is True
    assert status.consecutive_failures == 0


def test_runtime_acceptance_gate_blocking_advisory_and_timeout() -> None:
    gate = RuntimeAcceptanceGate(default_timeout_s=1.0)
    gate.register("db_schema", lambda: (True, "schema v12 ok"), severity="blocking")
    gate.register("optional_telemetry", lambda: (False, "telemetry offline"), severity="advisory")

    report = gate.run()
    assert isinstance(report, AcceptanceReport)
    assert report.passed is True
    assert report.blocking_failures == ()
    assert report.advisory_failures == ("optional_telemetry",)
    assert "PASS" in report.summary
    assert report.to_dict()["passed"] is True

    # Add a blocking failure and an async timeout check
    async def slow_check() -> bool:
        await asyncio.sleep(0.5)
        return True

    def failing_boot() -> bool:
        raise RuntimeError("port 8000 busy")

    gate.register("critical_boot", failing_boot, severity="blocking")
    gate.register("hung_probe", slow_check, severity="blocking", timeout_s=0.05)

    report2 = gate.run()
    assert report2.passed is False
    assert set(report2.blocking_failures) == {"critical_boot", "hung_probe"}
    hung = next(c for c in report2.checks if c.name == "hung_probe")
    assert hung.timed_out is True
    assert not hung.passed
    assert "FAIL" in report2.summary


def test_runtime_acceptance_gate_rejects_invalid_severity() -> None:
    gate = RuntimeAcceptanceGate()
    with pytest.raises(ValueError):
        gate.register("bad", lambda: True, severity="fatal")  # type: ignore[arg-type]
