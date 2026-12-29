"""What a fresh install contacts on its own is what the privacy statement names."""

from __future__ import annotations

import re
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.ui import electron_runtime
from dodaios.ui.web import update_routes

REPO = Path(__file__).resolve().parents[3]


def _privacy_statement() -> str:
    text = (REPO / "docs" / "code-signing-policy.md").read_text(encoding="utf-8")
    return text.split("## Privacy", 1)[1].split("\n## ", 1)[0].lower()


def test_background_browser_download_is_named_or_not_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    contacted: list[str] = []
    done = threading.Event()

    def refuse(request, **_kw):
        contacted.append(request.full_url)
        done.set()
        raise OSError("blocked by the test")

    monkeypatch.setattr(electron_runtime, "urlopen", refuse)
    monkeypatch.setattr(electron_runtime, "find_electron_executable", lambda *_a, **_kw: None)
    monkeypatch.setattr(electron_runtime, "_npm_executable", lambda: None)
    electron_runtime._AUTO_SCHEDULED.clear()

    # The call a first desktop start makes, with nothing configured.
    if electron_runtime.maybe_auto_provision_electron(tmp_path, delay_s=0.0, env={}):
        done.wait(timeout=5.0)
    assert not contacted or "electron" in _privacy_statement()


def test_release_check_is_named_or_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    contacted: list[str] = []

    async def latest():
        contacted.append("releases")

    monkeypatch.setattr(update_routes, "_fetch_latest_release", latest)
    monkeypatch.setattr(update_routes, "is_frozen", lambda: True)
    for name, value in (("_status_cache", None), ("_status_cache_until", 0.0)):
        monkeypatch.setattr(update_routes, name, value)
    app = FastAPI()
    app.include_router(update_routes.router)

    # The request the open window sends by itself (useUpdate.ts).
    assert TestClient(app).get("/api/update/status").status_code == 200
    assert not contacted or re.search(r"updates?|new(er)? (version|release)", _privacy_statement())
