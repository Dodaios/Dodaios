"""What the Hugging Face switch says about itself is true."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.brain import ollama_pull
from dodaios.core.config import JarvisConfig, ollama_hf_enabled
from dodaios.ui.web import local_models_routes, provider_routes
from dodaios.voice_engine import models as voice_models

_CLI_DOC = Path(__file__).parents[4] / "docs" / "dodaios-cli.md"


@pytest.fixture
def client():
    cfg = JarvisConfig()
    assert ollama_hf_enabled(cfg) is False
    app = FastAPI()
    app.state.config = app.state.cfg = cfg
    app.include_router(provider_routes.router)
    app.include_router(local_models_routes.router)
    return TestClient(app)


def test_the_plain_pull_route_follows_the_switch(client, monkeypatch) -> None:
    async def nothing_installed(*_a, **_k):
        return [], ""

    async def no_pull(_name: str) -> None:
        return None

    monkeypatch.setattr(ollama_pull, "installed_models", nothing_installed)
    monkeypatch.setattr(ollama_pull, "_run_pull", no_pull)
    res = client.post("/api/providers/ollama/pull", json={"model": "hf.co/vfy/vfy-GGUF:Q4_K_M"})
    started = res.status_code == 200 and res.json().get("state") == "running"
    claimed = "nothing calls huggingface.co" in _CLI_DOC.read_text(encoding="utf-8")
    assert not (claimed and started), res.text


def test_the_refusal_sentence_covers_voice_model_downloads(client, tmp_path, monkeypatch) -> None:
    off = client.get("/api/providers/ollama/local-models/hf/search?q=x")
    assert off.status_code == 404
    claimed = "no request to huggingface.co" in off.json()["detail"]
    asked: list[str] = []

    def lookup(host, *_a, **_k):
        asked.append(str(host))
        raise socket.gaierror(-2, "refused by the test")

    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    with pytest.raises(OSError):
        voice_models.fetch("smart-turn-v3.2", tmp_path)
    assert not (claimed and "huggingface.co" in asked), "the app does ask huggingface.co"
