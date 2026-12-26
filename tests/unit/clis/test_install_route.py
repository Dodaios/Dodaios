"""Install inside the app: the job needs the server's event loop to start on."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.clis import installer as installer_module
from dodaios.clis.catalog import CliCatalog
from dodaios.clis.installer import CliInstaller
from dodaios.ui.web import cli_routes


class _Registry:
    def __init__(self, tmp_path: Path) -> None:
        self._installer = CliInstaller()
        self._catalog = CliCatalog(custom_path=tmp_path / "custom.json")

    def installer(self) -> CliInstaller:
        return self._installer

    def catalog(self) -> CliCatalog:
        return self._catalog

    def bus(self) -> None:
        return None


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/clis/colab/install", {"method": "uv"}),
        # uv needs no terminal window, so this takes the same way.
        ("/api/clis/colab/spawn-external", {"kind": "install", "method": "uv"}),
    ],
)
def test_the_install_job_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, path: str, body: dict[str, Any]
) -> None:
    registry = _Registry(tmp_path)
    monkeypatch.setattr(cli_routes, "_require_registry", lambda _request: registry)
    # Stands in for uv: Python refuses "tool" as a script and exits with 2.
    monkeypatch.setattr(installer_module, "_uv_binary", lambda: sys.executable)
    app = FastAPI()
    app.include_router(cli_routes.router)
    with TestClient(app) as client:
        answer = client.post(path, json=body)
        assert answer.status_code == 200
        assert answer.json()["ok"] is True
        job = registry.installer().latest_for("colab")
        assert job is not None
        deadline = time.monotonic() + 20
        while not job.done and time.monotonic() < deadline:
            client.get("/")  # lets the loop run
            time.sleep(0.05)
    assert job.result is not None and job.result.exit_code == 2
    assert job.command[:3] == ["uv", "tool", "install"]
