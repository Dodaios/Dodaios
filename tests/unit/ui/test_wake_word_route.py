"""The fixed vocabulary and live microphone activation API."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.core.config import WakeWordConfig
from dodaios.ui.web.settings_routes import router


class _FakePipeline:
    """Record live activation."""

    def __init__(self) -> None:
        self.activation: bool | None = None

    def set_wake_activation(self, enabled: bool) -> None:
        self.activation = enabled


def _client(
    wake_word: WakeWordConfig | None = None,
    pipeline: object | None = None,
) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.state.config = SimpleNamespace(
        trigger=SimpleNamespace(wake_word=wake_word or WakeWordConfig())
    )
    if pipeline is not None:
        app.state.speech_pipeline = pipeline
    return TestClient(app)


def test_only_dodaios_and_no_download_or_override() -> None:
    client = _client()
    assert client.get("/api/settings/wake-word").json() == {
        "phrase": "Dodaios",
        "engine": "dodaios",
        "enabled": False,
        "wake_available": True,
    }
    assert client.put("/api/settings/wake-word", json={"phrase": "Other"}).status_code == 405
    for route in ("download-model", "enable-local-speech"):
        assert client.post(f"/api/settings/wake-word/{route}").status_code == 404


def test_broken_install_cannot_enable_but_can_disable(monkeypatch, tmp_path) -> None:
    from dodaios import assets
    from dodaios.core import config_writer

    monkeypatch.setattr(assets, "_WAKEWORD_DIR", tmp_path)
    saved = []
    monkeypatch.setattr(config_writer, "set_wake_word_enabled", saved.append)
    client = _client()
    assert not client.get("/api/settings/wake-word").json()["wake_available"]
    assert (
        client.post("/api/settings/wake-word/activation", json={"enabled": True}).status_code == 503
    )
    assert (
        client.post("/api/settings/wake-word/activation", json={"enabled": False}).status_code
        == 200
    )
    assert saved == [False]


def test_activation_live_applies_without_restart(monkeypatch) -> None:
    from dodaios.core import config_writer

    monkeypatch.setattr(config_writer, "set_wake_word_enabled", lambda _enabled: None)
    pipe = _FakePipeline()
    response = _client(pipeline=pipe).post(
        "/api/settings/wake-word/activation", json={"enabled": True}
    )

    assert response.status_code == 200
    assert response.json()["applied_live"] is True
    assert response.json()["restart_required"] is False
    assert pipe.activation is True


def test_activation_without_voice_pipeline_is_persisted_for_next_start(monkeypatch) -> None:
    from dodaios.core import config_writer

    persisted: list[bool] = []
    monkeypatch.setattr(config_writer, "set_wake_word_enabled", persisted.append)
    response = _client().post("/api/settings/wake-word/activation", json={"enabled": False})

    assert response.status_code == 200
    assert response.json()["applied_live"] is False
    assert response.json()["restart_required"] is True
    assert persisted == [False]


def test_activation_reports_a_failed_persist_instead_of_500(monkeypatch) -> None:
    """An unwritable jarvis.toml must not end onboarding (BUG-209).

    This route is the one write the wake-word step (04 of 05 on Windows/Linux)
    cannot avoid — all three of its paths call it — and the step has no Skip.
    Raising here turned a broken/locked config file into a dead first run at
    "HTTP 500". Every sibling settings writer reports `persisted: false` and
    answers 200; this one now does too, and names the reason.
    """
    from dodaios.core import config_writer

    def _boom(_enabled: bool) -> None:
        raise UnicodeDecodeError("utf-8", b"\xe9", 0, 1, "invalid continuation byte")

    monkeypatch.setattr(config_writer, "set_wake_word_enabled", _boom)
    pipe = _FakePipeline()
    response = _client(pipeline=pipe).post(
        "/api/settings/wake-word/activation", json={"enabled": True}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["persisted"] is False
    assert "could not be saved" in body["message"]
    # The raw exception text stays in the server log, never in the response.
    assert "invalid continuation" not in body["message"]
    # The switch still reached the running pipeline — it just will not survive
    # a restart, which is exactly what `persisted` tells the caller.
    assert pipe.activation is True


def test_activation_reports_persisted_on_success(monkeypatch) -> None:
    from dodaios.core import config_writer

    monkeypatch.setattr(config_writer, "set_wake_word_enabled", lambda _enabled: None)
    body = _client().post("/api/settings/wake-word/activation", json={"enabled": True}).json()

    assert body["persisted"] is True
    assert body["message"] == ""
