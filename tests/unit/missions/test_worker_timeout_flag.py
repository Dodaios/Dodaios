"""Structured ``timed_out`` flag parity on ``ClaudeResult`` across mission workers.

When a timed-out worker emits >= 300 chars of partial output before its timeout,
``worker_spawn`` truncates ``worker_error`` to 300 chars, dropping any trailing
``[timeout ...]`` text. Setting ``ClaudeResult.timed_out = True`` ensures the
orchestrator always treats the run as a timeout and grades partial work.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

import dodaios.missions.workers.gemini_worker as gemini_mod
import dodaios.missions.workers.google_cli_worker as google_mod
import dodaios.missions.workers.grok_build_direct_worker as grok_mod
from dodaios.google_cli.pty_runner import PtyRunResult
from dodaios.google_cli.resolver import GoogleCli
from dodaios.missions.workers.gemini_worker import GeminiWorker
from dodaios.missions.workers.google_cli_worker import GoogleCliWorker
from dodaios.missions.workers.grok_build_direct_worker import GrokBuildDirectWorker


class _StubBinding:
    tool_specs: tuple[dict[str, object], ...] = ()

    def close(self) -> None:
        return None

    def mcp_server_config(self) -> dict[str, dict[str, object]]:
        return {}

    def apply_environment(self, env: dict[str, str]) -> dict[str, str]:
        return dict(env)


class _StubInventory:
    def bind_broker(self, **_kwargs: Any) -> _StubBinding:
        return _StubBinding()

    def report_for(self, backend: str, *, binding: Any = None) -> dict[str, object]:
        return {"backend": backend}


class _StubJob:
    def assign(self, _pid: int) -> None:
        return None


@pytest.mark.asyncio
async def test_google_cli_worker_sets_timed_out_flag_with_long_partial_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        google_mod,
        "resolve_google_cli",
        lambda: GoogleCli(kind="agy", argv_prefix=["agy.exe"]),
    )
    monkeypatch.setattr(google_mod, "ensure_isolated_home", lambda **_k: str(tmp_path / "iso"))
    monkeypatch.setattr(google_mod, "_oauth_login_present", lambda *_a: True)

    long_partial = "Implemented parser and started running verification tests. " * 10
    assert len(long_partial) > 300
    monkeypatch.setattr(
        google_mod,
        "run_cli_over_pty",
        lambda *_a, **_k: PtyRunResult(
            text=long_partial, raw="raw", exit_status=None, timed_out=True, error=None
        ),
    )

    worker = GoogleCliWorker(capability_inventory=_StubInventory())  # type: ignore[arg-type]
    events = [
        ev
        async for ev in worker.spawn(
            "Build feature",
            worktree=tmp_path,
            env={"PATH": "/p"},
            job=_StubJob(),
            worker_id="w-agy",
            log_dir=tmp_path / "logs",
            timeout_s=60.0,
        )
    ]
    result = events[-1]
    assert result.is_error is True
    assert result.timed_out is True
    # Trailing "[timeout ...]" falls beyond the 300-char error truncation window,
    # so the structured timed_out flag is what preserves timeout detection.
    assert "timeout" not in str(result.result)[:300].lower()


@pytest.mark.asyncio
async def test_gemini_worker_sets_timed_out_flag_on_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class _HangingProc:
        pid = 1234

        def __init__(self) -> None:
            self.returncode: int | None = None

        async def communicate(self) -> tuple[bytes, bytes]:
            await asyncio.sleep(30.0)
            return b"", b""

        def kill(self) -> None:
            self.returncode = -9

        async def wait(self) -> int:
            return -9

    async def _hanging(*_a: Any, **_k: Any) -> _HangingProc:
        return _HangingProc()

    monkeypatch.setattr(gemini_mod, "create_worker_subprocess", _hanging)
    worker = GeminiWorker(capability_inventory=_StubInventory())  # type: ignore[arg-type]
    events = [
        ev
        async for ev in worker.spawn(
            "Build feature",
            worktree=tmp_path,
            env={},
            job=_StubJob(),
            worker_id="w-gem",
            log_dir=tmp_path / "logs",
            timeout_s=0.05,
        )
    ]
    result = events[-1]
    assert result.is_error is True
    assert result.timed_out is True


@pytest.mark.asyncio
async def test_grok_build_direct_worker_sets_timed_out_flag_on_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class _SilentStream:
        async def readline(self) -> bytes:
            await asyncio.sleep(30.0)
            return b""

        async def read(self) -> bytes:
            return b""

    class _HangingProc:
        pid = 5678

        def __init__(self) -> None:
            self.returncode: int | None = None
            self.stdout = _SilentStream()
            self.stderr = _SilentStream()

        def kill(self) -> None:
            self.returncode = -9

        async def wait(self) -> int:
            return -9

    async def _hanging(*_a: Any, **_k: Any) -> _HangingProc:
        return _HangingProc()

    monkeypatch.setattr(grok_mod, "_resolve_grok_binary", lambda: "grok")
    monkeypatch.setattr(grok_mod, "create_worker_subprocess", _hanging)
    worker = GrokBuildDirectWorker(capability_inventory=_StubInventory())  # type: ignore[arg-type]
    events = [
        ev
        async for ev in worker.spawn(
            "Build feature",
            worktree=tmp_path,
            env={},
            job=_StubJob(),
            worker_id="w-grok",
            log_dir=tmp_path / "logs",
            timeout_s=1.0,
            first_output_timeout_s=0.05,
        )
    ]
    result = events[-1]
    assert result.is_error is True
    assert result.timed_out is True
