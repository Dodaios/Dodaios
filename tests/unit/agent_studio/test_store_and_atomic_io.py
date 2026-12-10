"""Unit tests for WAL SQLite persistence and Windows-safe atomic I/O."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, cast

import pytest

from dodaios.agent_studio.atomic_io import (
    atomic_write_bytes,
    sanitize_upload_filename,
    sha256_bytes,
    stage_upload_bytes,
)
from dodaios.agent_studio.models import (
    AgentNotFoundError,
    EnvironmentConfig,
    EnvironmentProbe,
    UpdateAgentRequest,
    VersionNotFoundError,
)
from dodaios.agent_studio.store import AgentStudioStore
from dodaios.core.path_safety import UnsafePathError


def _make_win_permission_error(winerror: int, msg: str = "sharing violation") -> PermissionError:
    err = PermissionError(msg)
    cast(Any, err).winerror = winerror
    return err


# ---------------------------------------------------------------------------
# atomic_io: Windows close-before-replace retry, temp cleanup, upload staging
# ---------------------------------------------------------------------------


def test_atomic_write_bytes_creates_and_replaces_without_temp_residue(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "payload.bin"
    atomic_write_bytes(target, b"first-version")
    assert target.read_bytes() == b"first-version"

    atomic_write_bytes(target, b"second-version")
    assert target.read_bytes() == b"second-version"
    leftovers = list(target.parent.glob("*.tmp"))
    assert leftovers == []


def test_atomic_write_bytes_retries_winerror_5_and_32_then_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "state.json"
    real_replace = os.replace
    attempts = 0
    sleeps: list[float] = []

    def flaky_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise _make_win_permission_error(32, "locked by indexer")
        if attempts == 2:
            raise _make_win_permission_error(5, "access denied by av")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)

    out = atomic_write_bytes(
        target,
        b'{"ok":true}',
        max_attempts=5,
        base_delay_s=0.01,
        sleep_fn=sleeps.append,
    )
    assert out == target
    assert target.read_bytes() == b'{"ok":true}'
    assert attempts == 3
    assert len(sleeps) == 2
    assert all(delay >= 0.01 for delay in sleeps)
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_bytes_cleans_tmp_when_retries_exhausted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "locked.bin"
    sleeps: list[float] = []

    def always_locked(_src: str | os.PathLike[str], _dst: str | os.PathLike[str]) -> None:
        raise _make_win_permission_error(32, "permanently locked")

    monkeypatch.setattr(os, "replace", always_locked)

    with pytest.raises(PermissionError, match="permanently locked"):
        atomic_write_bytes(
            target,
            b"data",
            max_attempts=3,
            base_delay_s=0.005,
            sleep_fn=sleeps.append,
        )

    assert len(sleeps) == 2
    assert not target.exists()
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_bytes_fails_fast_on_non_retryable_winerror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "denied.bin"
    sleeps: list[float] = []

    def non_retryable(_src: str | os.PathLike[str], _dst: str | os.PathLike[str]) -> None:
        raise _make_win_permission_error(1314, "privilege not held")

    monkeypatch.setattr(os, "replace", non_retryable)

    with pytest.raises(PermissionError, match="privilege not held"):
        atomic_write_bytes(target, b"x", max_attempts=4, sleep_fn=sleeps.append)

    assert sleeps == []
    assert list(tmp_path.glob("*.tmp")) == []


def test_stage_upload_bytes_enforces_filename_safety_and_size_cap(tmp_path: Path) -> None:
    uploads = tmp_path / "uploads"
    for bad_name in ("", "   ", "../secret.txt", "a/b.txt", "a\\b.txt", "C:evil.txt", ".."):
        with pytest.raises(UnsafePathError):
            sanitize_upload_filename(bad_name)
        with pytest.raises(UnsafePathError):
            stage_upload_bytes(uploads, bad_name, b"hello")

    with pytest.raises(ValueError, match="exceeds maximum allowed size"):
        stage_upload_bytes(uploads, "large.bin", b"0123456789", max_bytes=5)

    payload = b"hello world\n"
    staged, digest, size = stage_upload_bytes(
        uploads, "notes report (1).txt", payload, max_bytes=64
    )
    assert staged.parent == uploads.resolve()
    assert staged.read_bytes() == payload
    assert digest == sha256_bytes(payload)
    assert size == len(payload)


# ---------------------------------------------------------------------------
# store: WAL mode, immutable versions + rollback, append-only events, KPI math
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_store_wal_mode_migration_and_off_loop_helper(tmp_path: Path) -> None:
    store = AgentStudioStore(tmp_path / "agents.db")
    try:
        mode = store._conn.execute("PRAGMA journal_mode").fetchone()[0]
        fk = store._conn.execute("PRAGMA foreign_keys").fetchone()[0]
        mig = store._conn.execute(
            "SELECT version FROM schema_migrations WHERE version = 1"
        ).fetchone()
        assert str(mode).lower() == "wal"
        assert int(fk) == 1
        assert mig is not None and int(mig["version"]) == 1

        created = await store.run(
            store.create_agent,
            name="Async Check",
            description="Off-loop write check",
            instructions="Stay concise.",
        )
        assert created.current_version == 1
        assert created.name == "Async Check"
    finally:
        store.close()


def test_immutable_versions_and_rollback(tmp_path: Path) -> None:
    store = AgentStudioStore(tmp_path / "agents.db")
    try:
        v1 = store.create_agent(
            name="Repo Maintainer",
            description="Initial desc",
            instructions="Check tests before editing.",
            runner_id="brain:default",
            model_override="model-alpha",
            environment=EnvironmentConfig(workspace_mode="isolated_dir"),
            tool_policy="ask",
            tool_overrides={"shell": "always_ask"},
            skills=["triage"],
        )
        assert v1.current_version == 1
        assert [v.version for v in v1.versions] == [1]

        v2 = store.update_agent(
            v1.id,
            UpdateAgentRequest(
                instructions="Run full lint and tests.",
                model_override="model-beta",
                tool_policy="auto_review",
                skills=["triage", "lint"],
                change_note="Tighten checks",
            ),
        )
        assert v2.current_version == 2
        assert v2.instructions == "Run full lint and tests."
        assert v2.model_override == "model-beta"
        assert [v.version for v in v2.versions] == [2, 1]

        v3 = store.update_agent(
            v1.id,
            UpdateAgentRequest(
                runner_id="cli:custom-cli",
                clear_model_override=True,
                change_note="Try CLI runner",
            ),
        )
        assert v3.current_version == 3
        assert v3.model_override is None
        assert v3.runner_id == "cli:custom-cli"

        # Rollback creates a NEW immutable version 4 matching v1 without mutating v1..v3.
        v4 = store.rollback_agent(v1.id, 1)
        assert v4.current_version == 4
        assert v4.instructions == "Check tests before editing."
        assert v4.runner_id == "brain:default"
        assert v4.model_override == "model-alpha"
        assert v4.tool_policy == "ask"
        assert v4.tool_overrides == {"shell": "always_ask"}
        assert v4.skills == ["triage"]
        assert [v.version for v in v4.versions] == [4, 3, 2, 1]
        assert v4.versions[0].change_note == "Rolled back to version 1"
        assert v4.versions[-1].instructions == "Check tests before editing."

        with pytest.raises(VersionNotFoundError):
            store.rollback_agent(v1.id, 99)
    finally:
        store.close()


def test_append_only_events_and_delete_cleanup(tmp_path: Path) -> None:
    store = AgentStudioStore(tmp_path / "agents.db")
    try:
        agent = store.create_agent(
            name="Monitor",
            description="Checks alerts",
            instructions="Report status.",
        )
        session = store.create_session(agent.id, title="Shift 1")
        e1 = store.append_event(session.id, "user_message", {"text": "hello"})
        e2 = store.append_event(session.id, "assistant_delta", {"turn_id": "t1", "delta": "hi"})
        e3 = store.append_event(session.id, "assistant_message", {"turn_id": "t1", "text": "hi"})
        assert [e1.seq, e2.seq, e3.seq] == [1, 2, 3]
        assert store.get_session(session.id).last_seq == 3
        assert [e.seq for e in store.list_events(session.id, after_seq=0)] == [1, 2, 3]
        assert [e.seq for e in store.list_events(session.id, after_seq=1)] == [2, 3]
        assert store.list_events(session.id, after_seq=3) == []

        approval = store.create_approval(
            session_id=session.id,
            agent_id=agent.id,
            call_id="c1",
            tool_name="run_shell",
            summary="Run command",
            risk_tier="ask",
        )
        assert len(store.list_pending_approvals(session.id)) == 1

        assert store.delete_agent(agent.id) is True
        assert store.is_agent_retired(agent.id) is True
        with pytest.raises(AgentNotFoundError):
            store.get_agent(agent.id)
        assert store.get_session(session.id).state == "terminated"
        resolved = store.get_approval(session.id, approval.id)
        assert resolved.status == "deny"
        assert resolved.decision == "deny"
    finally:
        store.close()


def test_approval_always_allow_respects_confirm_floor(tmp_path: Path) -> None:
    store = AgentStudioStore(tmp_path / "agents.db")
    try:
        agent = store.create_agent(name="Ops", description="", instructions="Help.")
        session = store.create_session(agent.id)

        ask_apr = store.create_approval(
            session_id=session.id,
            agent_id=agent.id,
            call_id="c_ask",
            tool_name="git_commit",
            summary="Commit patch",
            risk_tier="ask",
        )
        store.resolve_approval(session.id, ask_apr.id, "always_allow", rule_saved="allow git")
        assert store.has_always_allow_rule(agent.id, session.id, "git_commit") is True

        confirm_apr = store.create_approval(
            session_id=session.id,
            agent_id=agent.id,
            call_id="c_confirm",
            tool_name="wire_transfer",
            summary="Send payment",
            risk_tier="confirm",
        )
        store.resolve_approval(session.id, confirm_apr.id, "always_allow")
        assert store.has_always_allow_rule(agent.id, session.id, "wire_transfer") is False
    finally:
        store.close()


def test_overview_kpi_math_and_daily_series(tmp_path: Path) -> None:
    store = AgentStudioStore(tmp_path / "agents.db")
    try:
        probes = {
            "local_workspace": EnvironmentProbe(available=True, detail="ready"),
            "container_sandbox": EnvironmentProbe(available=False, detail="off"),
        }
        empty = store.get_overview_metrics(window_days=7, environment_probes=probes)
        assert empty.window_days == 7
        assert empty.sessions_total == 0
        assert empty.active_sessions == 0
        assert empty.error_rate is None
        assert empty.terminal_errors == 0
        assert empty.total_runs == 0
        assert empty.spend_usd == 0.0
        assert empty.active_seconds == 0
        assert len(empty.daily_series) == 7
        assert all(
            pt.sessions == 0 and pt.errors == 0 and pt.spend_usd == 0.0
            for pt in empty.daily_series
        )
        assert empty.environment_probes["local_workspace"].available is True

        a1 = store.create_agent(name="Analyst", description="", instructions="Analyze.")
        a2 = store.create_agent(name="Builder", description="", instructions="Build.")
        s1 = store.create_session(a1.id)
        s2 = store.create_session(a2.id)
        store.update_session(s1.id, state="running")
        store.set_agent_status(a1.id, "running")
        store.create_approval(
            session_id=s2.id,
            agent_id=a2.id,
            call_id="c1",
            tool_name="deploy",
            summary="Deploy",
            risk_tier="ask",
        )

        r1 = store.record_run_start(s1.id, a1.id)
        store.record_run_finish(
            r1, status="completed", tokens=100, cost_usd=0.25, duration_seconds=12.4
        )
        # Transient retrying error must NOT inflate terminal error_rate.
        r2 = store.record_run_start(s1.id, a1.id)
        store.record_run_finish(
            r2,
            status="error",
            retry_status="retrying",
            error_code="rate_limit",
            cost_usd=0.05,
            duration_seconds=3.0,
        )
        r3 = store.record_run_start(s2.id, a2.id)
        store.record_run_finish(
            r3,
            status="error",
            retry_status="exhausted",
            error_code="network",
            cost_usd=0.10,
            duration_seconds=5.0,
        )
        r4 = store.record_run_start(s2.id, a2.id)
        store.record_run_finish(
            r4,
            status="error",
            retry_status="terminal",
            error_code="budget_exceeded",
            cost_usd=0.10,
            duration_seconds=4.6,
        )

        metrics = store.get_overview_metrics(window_days=14, environment_probes=probes)
        assert metrics.window_days == 14
        assert metrics.sessions_total == 2
        assert metrics.active_sessions == 1
        assert metrics.agents_total == 2
        assert metrics.agents_active == 1
        assert metrics.pending_approvals == 1
        assert metrics.total_runs == 4
        assert metrics.terminal_errors == 2
        assert metrics.error_rate == pytest.approx(0.5)
        assert metrics.spend_usd == pytest.approx(0.5)
        assert metrics.active_seconds == 25
        assert len(metrics.daily_series) == 14
        today_bucket = metrics.daily_series[-1]
        assert today_bucket.sessions == 2
        assert today_bucket.errors == 2
        assert today_bucket.spend_usd == pytest.approx(0.5)
    finally:
        store.close()


def test_recover_orphaned_sessions(tmp_path: Path) -> None:
    store = AgentStudioStore(tmp_path / "agents.db")
    try:
        agent = store.create_agent(name="Worker", description="", instructions="Work.")
        s_idle = store.create_session(agent.id, title="Orphaned running")
        s_wait = store.create_session(agent.id, title="Orphaned with approval")
        store.update_session(s_idle.id, state="running")
        store.update_session(s_wait.id, state="running")
        store.create_approval(
            session_id=s_wait.id,
            agent_id=agent.id,
            call_id="call_1",
            tool_name="write_file",
            summary="Write file",
            risk_tier="ask",
        )

        recovered = store.recover_orphaned_sessions()
        assert recovered == 2
        assert store.get_session(s_idle.id).state == "idle"
        notices = store.list_events(s_idle.id)
        assert len(notices) == 1
        assert notices[0].kind == "system_notice"
        assert notices[0].payload["code"] == "recovered_after_restart"
        assert store.get_session(s_wait.id).state == "waiting_approval"
    finally:
        store.close()
