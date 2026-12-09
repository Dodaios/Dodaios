"""Teardown ordering and Windows WinError 32 retry tests for agent_runtimes_gateway_e2e."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_runtimes import base, gateway
from dodaios.core import runtime_refs
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts.spikes import agent_runtimes_gateway_e2e as e2e


def _winerror32(message: str = "file in use") -> PermissionError:
    err = PermissionError(13, message)
    err.winerror = 32
    return err


def _permission_error(winerror: int | None) -> PermissionError:
    err = PermissionError(13, "access denied")
    if winerror is not None:
        err.winerror = winerror
    elif hasattr(err, "winerror"):
        delattr(err, "winerror")
    return err


def test_rmtree_with_retry_clears_transient_winerror_32(tmp_path: Path) -> None:
    target = tmp_path / "run-dir"
    target.mkdir()
    sqlite_file = target / "openclaw-agent.sqlite"
    sqlite_file.write_bytes(b"sqlite")

    attempts = 0
    sleeps: list[float] = []

    def flaky_rmtree(path: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise _winerror32(f"locked: {sqlite_file}")
        import shutil

        shutil.rmtree(path)

    e2e._rmtree_with_retry(
        target,
        delays=(0.01, 0.02, 0.04),
        sleep=sleeps.append,
        rmtree=flaky_rmtree,
    )

    assert attempts == 3
    assert sleeps == [0.01, 0.02]
    assert not target.exists()


def test_rmtree_with_retry_raises_when_winerror_32_persists(tmp_path: Path) -> None:
    target = tmp_path / "run-dir"
    target.mkdir()

    attempts = 0
    sleeps: list[float] = []

    def locked_rmtree(_path: Path) -> None:
        nonlocal attempts
        attempts += 1
        raise _winerror32("still locked")

    with pytest.raises(PermissionError) as exc_info:
        e2e._rmtree_with_retry(
            target,
            delays=(0.01, 0.02),
            sleep=sleeps.append,
            rmtree=locked_rmtree,
        )

    assert getattr(exc_info.value, "winerror", None) == 32
    assert attempts == 3
    assert sleeps == [0.01, 0.02]


@pytest.mark.parametrize(
    "error_factory",
    [
        lambda: _permission_error(5),
        lambda: _permission_error(None),
        lambda: OSError(2, "non-sharing failure"),
    ],
)
def test_rmtree_with_retry_does_not_retry_non_winerror_32(
    tmp_path: Path, error_factory: Any
) -> None:
    target = tmp_path / "run-dir"
    target.mkdir()

    attempts = 0
    sleeps: list[float] = []

    def failing_rmtree(_path: Path) -> None:
        nonlocal attempts
        attempts += 1
        raise error_factory()

    with pytest.raises(OSError):
        e2e._rmtree_with_retry(
            target,
            delays=(0.01, 0.02),
            sleep=sleeps.append,
            rmtree=failing_rmtree,
        )

    assert attempts == 1
    assert sleeps == []


async def test_main_closes_runtime_gateway_and_ledger_before_removing_tempdir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from dodaios.costs import ledger

    events: list[str] = []
    previous_ledger = ledger.ledger_path()
    previous_root = base.runtimes_root
    previous_url = runtime_refs.get_api_base_url()
    runtime_refs.set_api_base_url("http://127.0.0.1:12345")

    temp_dir = tmp_path / "e2e-temp"
    temp_dir.mkdir()
    monkeypatch.setattr(e2e.tempfile, "mkdtemp", lambda prefix="": str(temp_dir))

    class FakeDriver:
        async def stop(self) -> None:
            events.append("driver.stop")

    async def fake_check(name: str, provider: str, wanted: str, tmp: Path, *, replay: bool) -> int:
        assert name == "openclaw"
        assert provider == "openai-codex"
        assert replay is True
        events.append("check")
        return 0

    async def fake_close_gateway() -> None:
        events.append("close_gateway")

    def fake_flush() -> bool:
        events.append("ledger.flush")
        return True

    monkeypatch.setattr(e2e, "_check", fake_check)
    monkeypatch.setattr(e2e, "driver", lambda _name: FakeDriver())
    monkeypatch.setattr(
        e2e, "_reap_lingering_runtime_processes", lambda _tmp: events.append("reap_processes")
    )
    monkeypatch.setattr(e2e, "_close_gateway_resources", fake_close_gateway)
    monkeypatch.setattr(ledger, "flush", fake_flush)
    monkeypatch.setattr(
        ledger,
        "set_ledger_path",
        lambda path: events.append(f"ledger.set_path:{Path(path).name}"),
    )
    monkeypatch.setattr(e2e, "_rmtree_with_retry", lambda _path: events.append("rmtree"))

    try:
        rc = await e2e.main("openclaw", "openai-codex", "--replay")
        assert rc == 0
        assert events == [
            "ledger.set_path:usage.db",
            "check",
            "driver.stop",
            "reap_processes",
            "close_gateway",
            "ledger.flush",
            f"ledger.set_path:{previous_ledger.name}",
            "rmtree",
            f"ledger.set_path:{previous_ledger.name}",
        ]
        assert base.runtimes_root is previous_root
        assert runtime_refs.get_api_base_url() == "http://127.0.0.1:12345"
    finally:
        runtime_refs.set_api_base_url(previous_url or "")


@pytest.mark.parametrize("cleanup_also_fails", [False, True])
async def test_main_runs_cleanup_and_preserves_original_exception(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cleanup_also_fails: bool
) -> None:
    from dodaios.costs import ledger

    events: list[str] = []
    previous_root = base.runtimes_root
    temp_dir = tmp_path / "e2e-fail-temp"
    temp_dir.mkdir()
    monkeypatch.setattr(e2e.tempfile, "mkdtemp", lambda prefix="": str(temp_dir))

    class FakeDriver:
        async def stop(self) -> None:
            events.append("driver.stop")

    async def failing_check(*_args: Any, **_kwargs: Any) -> int:
        events.append("check")
        raise RuntimeError("turn exploded")

    async def fake_close_gateway() -> None:
        events.append("close_gateway")

    def fake_rmtree(_path: Path) -> None:
        events.append("rmtree")
        if cleanup_also_fails:
            raise _winerror32("still locked after body failure")

    def fake_flush() -> bool:
        events.append("ledger.flush")
        return True

    monkeypatch.setattr(e2e, "_check", failing_check)
    monkeypatch.setattr(e2e, "driver", lambda _name: FakeDriver())
    monkeypatch.setattr(
        e2e, "_reap_lingering_runtime_processes", lambda _tmp: events.append("reap_processes")
    )
    monkeypatch.setattr(e2e, "_close_gateway_resources", fake_close_gateway)
    monkeypatch.setattr(ledger, "flush", fake_flush)
    monkeypatch.setattr(ledger, "set_ledger_path", lambda _path: events.append("ledger.set_path"))
    monkeypatch.setattr(e2e, "_keep_diagnostics", lambda _name, _tmp: events.append("diagnostics"))
    monkeypatch.setattr(e2e, "_rmtree_with_retry", fake_rmtree)

    with pytest.raises(RuntimeError, match="turn exploded"):
        await e2e.main("openclaw", "openai-codex", "--replay")

    assert events == [
        "ledger.set_path",
        "check",
        "driver.stop",
        "reap_processes",
        "close_gateway",
        "ledger.flush",
        "ledger.set_path",
        "diagnostics",
        "rmtree",
        "ledger.set_path",
    ]
    assert base.runtimes_root is previous_root


async def test_main_raises_cleanup_failure_when_body_succeeds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from dodaios.costs import ledger

    events: list[str] = []
    previous_root = base.runtimes_root
    temp_dir = tmp_path / "e2e-cleanup-fail"
    temp_dir.mkdir()
    monkeypatch.setattr(e2e.tempfile, "mkdtemp", lambda prefix="": str(temp_dir))

    class FakeDriver:
        async def stop(self) -> None:
            events.append("driver.stop")

    async def passing_check(*_args: Any, **_kwargs: Any) -> int:
        events.append("check")
        return 0

    async def fake_close_gateway() -> None:
        events.append("close_gateway")

    def failing_rmtree(_path: Path) -> None:
        events.append("rmtree")
        raise _winerror32("persistent lock")

    def fake_flush() -> bool:
        events.append("ledger.flush")
        return True

    monkeypatch.setattr(e2e, "_check", passing_check)
    monkeypatch.setattr(e2e, "driver", lambda _name: FakeDriver())
    monkeypatch.setattr(
        e2e, "_reap_lingering_runtime_processes", lambda _tmp: events.append("reap_processes")
    )
    monkeypatch.setattr(e2e, "_close_gateway_resources", fake_close_gateway)
    monkeypatch.setattr(ledger, "flush", fake_flush)
    monkeypatch.setattr(ledger, "set_ledger_path", lambda _path: events.append("ledger.set_path"))
    monkeypatch.setattr(e2e, "_rmtree_with_retry", failing_rmtree)

    with pytest.raises(PermissionError) as exc_info:
        await e2e.main("openclaw", "openai-codex", "--replay")

    assert getattr(exc_info.value, "winerror", None) == 32
    assert "rmtree" in events
    assert base.runtimes_root is previous_root


async def test_close_gateway_resources_closes_clients_and_drains_tasks() -> None:
    closed: list[str] = []

    class FakePool:
        async def aclose(self) -> None:
            closed.append("pool")

    class FakeClient:
        _http_pool = FakePool()

    async def never_finishes() -> None:
        await asyncio.sleep(60)

    refresh_task = asyncio.create_task(never_finishes())
    gateway._CLIENTS["acct"] = FakeClient()
    gateway._METADATA_REFRESH[("openai-codex", "acct", "gpt")] = refresh_task
    try:
        await e2e._close_gateway_resources()
        assert closed == ["pool"]
        assert refresh_task.cancelled()
        assert gateway._CLIENTS == {}
        assert gateway._METADATA_REFRESH == {}
    finally:
        gateway.reset()


def test_reap_lingering_runtime_processes_stops_process_in_tempdir(tmp_path: Path) -> None:
    run_dir = tmp_path / "gateway-run"
    run_dir.mkdir()
    other_dir = tmp_path / "unrelated"
    other_dir.mkdir()

    target = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        cwd=run_dir,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    bystander = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        cwd=other_dir,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    try:
        e2e._reap_lingering_runtime_processes(run_dir, timeout_s=3.0)
        assert target.wait(timeout=5) is not None
        assert bystander.poll() is None
    finally:
        for proc in (target, bystander):
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
