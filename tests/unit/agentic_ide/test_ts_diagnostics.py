"""Unit tests for project-aware TypeScript diagnostics and its IDE route."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide import ts_diagnostics
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS


def test_find_nearest_tsconfig_respects_workspace_boundary(tmp_path: Path) -> None:
    # A tsconfig ABOVE the workspace root must never be discovered.
    (tmp_path / "tsconfig.json").write_text("{}", encoding="utf-8")
    workspace = tmp_path / "workspace"
    nested = workspace / "packages" / "web" / "src"
    nested.mkdir(parents=True)
    target_file = nested / "index.ts"
    target_file.write_text("export const x = 1;\n", encoding="utf-8")

    assert ts_diagnostics.find_nearest_tsconfig(workspace, "packages/web/src/index.ts") is None

    # Adding a workspace-root tsconfig finds it.
    root_cfg = workspace / "tsconfig.json"
    root_cfg.write_text("{}", encoding="utf-8")
    found_root = ts_diagnostics.find_nearest_tsconfig(workspace, "packages/web/src/index.ts")
    assert found_root == root_cfg.resolve()

    # Adding a closer package tsconfig prefers the nearest one.
    pkg_cfg = workspace / "packages" / "web" / "tsconfig.json"
    pkg_cfg.write_text("{}", encoding="utf-8")
    found_pkg = ts_diagnostics.find_nearest_tsconfig(workspace, "packages/web/src/index.ts")
    assert found_pkg == pkg_cfg.resolve()

    # Path traversal out of the workspace is refused.
    with pytest.raises(ValueError):
        ts_diagnostics.find_nearest_tsconfig(workspace, "../tsconfig.json")


def test_parse_tsc_output_parses_paren_and_colon_formats_with_cap(tmp_path: Path) -> None:
    project = tmp_path / "frontend"
    project.mkdir()
    sample = "\n".join(
        [
            "src/app.ts(12,5): error TS2322: Type 'string' is not assignable to type 'number'.",
            "src/util.ts:4:11 - warning TS6133: 'unused' is declared but its value is never read.",
            "unrelated summary line",
            "src/other.ts(1,1): error TS1005: ';' expected.",
        ]
    )
    items, truncated = ts_diagnostics.parse_tsc_output(sample, project, tmp_path, max_items=2)
    assert truncated is True
    assert len(items) == 2
    assert items[0] == ts_diagnostics.TsDiagnostic(
        file="frontend/src/app.ts",
        line=12,
        col=5,
        code="TS2322",
        severity="error",
        message="Type 'string' is not assignable to type 'number'.",
    )
    assert items[1] == ts_diagnostics.TsDiagnostic(
        file="frontend/src/util.ts",
        line=4,
        col=11,
        code="TS6133",
        severity="warning",
        message="'unused' is declared but its value is never read.",
    )


def test_run_diagnostics_graceful_when_tsconfig_or_tsc_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    no_cfg = ts_diagnostics.run_typescript_diagnostics(tmp_path)
    assert no_cfg.available is False
    assert "tsconfig.json" in no_cfg.reason

    (tmp_path / "tsconfig.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(ts_diagnostics.shutil, "which", lambda _name: None)
    no_tsc = ts_diagnostics.run_typescript_diagnostics(tmp_path)
    assert no_tsc.available is False
    assert no_tsc.tsconfig == "tsconfig.json"
    assert "tsc" in no_tsc.reason


def test_run_diagnostics_invokes_tsc_with_no_window_utf8_and_parses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "tsconfig.json").write_text("{}", encoding="utf-8")
    bin_dir = tmp_path / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True)
    fake_tsc = bin_dir / ("tsc.cmd" if ts_diagnostics.os.name == "nt" else "tsc")
    fake_tsc.write_text("", encoding="utf-8")

    captured: dict[str, object] = {}

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(
            cmd,
            returncode=2,
            stdout="src/main.ts(7,3): error TS2304: Cannot find name 'foo'.\n",
            stderr="",
        )

    monkeypatch.setattr(ts_diagnostics.subprocess, "run", fake_run)
    result = ts_diagnostics.run_typescript_diagnostics(tmp_path)

    assert result.available is True
    assert result.tsconfig == "tsconfig.json"
    assert result.error_count == 1
    assert result.warning_count == 0
    assert result.diagnostics[0].code == "TS2304"
    assert result.diagnostics[0].file == "src/main.ts"
    assert "--noEmit" in captured["cmd"]  # type: ignore[operator]
    assert "--pretty" in captured["cmd"]  # type: ignore[operator]
    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["creationflags"] == NO_WINDOW_CREATIONFLAGS
    assert kwargs["encoding"] == "utf-8"


def test_run_diagnostics_handles_timeout_gracefully(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "tsconfig.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(ts_diagnostics, "resolve_tsc_binary", lambda *_a: ["tsc"])

    def raise_timeout(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=5)

    monkeypatch.setattr(ts_diagnostics.subprocess, "run", raise_timeout)
    result = ts_diagnostics.run_typescript_diagnostics(tmp_path, timeout=5.0)
    assert result.available is False
    assert "timed out" in result.reason.lower()


def test_route_returns_diagnostics_and_rejects_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui.web import agentic_ide_routes

    fake_session = MagicMock()
    fake_session.folder = str(tmp_path)
    fake_registry = MagicMock()
    fake_registry.get.return_value = fake_session
    monkeypatch.setattr(agentic_ide_routes, "get_registry", lambda: fake_registry)

    app = FastAPI()
    app.include_router(agentic_ide_routes.router)
    client = TestClient(app)

    ok = client.get("/api/agentic-ide/diagnostics/typescript", params={"workspace_id": "w1"})
    assert ok.status_code == 200
    body = ok.json()
    assert body["workspace_id"] == "w1"
    assert body["available"] is False

    bad = client.get(
        "/api/agentic-ide/diagnostics/typescript",
        params={"workspace_id": "w1", "path": "../outside.ts"},
    )
    assert bad.status_code == 400
