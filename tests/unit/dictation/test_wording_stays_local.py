"""Words read on this computer stay on it, unless the person picked a cloud model."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from dodaios.core import config as dodaios_config
from dodaios.core.config import DictationConfig
from dodaios.dictation import polish, polish_client
from dodaios.speech.pipeline import SpeechPipeline

RAW = "so my doctor said the blood test came back positive and we should tell nobody"


@pytest.fixture(autouse=True)
def _own_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "dodaios.toml"
    monkeypatch.setattr(dodaios_config, "resolve_config_path", lambda *a, **k: path)
    monkeypatch.setenv("JARVIS_CONFIG", str(path))
    # tests/unit/conftest.py empties the chain for every test; this file is about it.
    monkeypatch.setattr(polish, "resolve_polish_chain", polish_client.resolve_polish_chain)
    polish.reset_polish_state()
    yield path
    polish.reset_polish_state()


async def test_a_dictation_the_stand_in_read_here_is_not_worded_in_the_cloud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default settings, one key saved for chat, no speech key: Parakeet reads."""
    monkeypatch.setattr(
        dodaios_config,
        "get_secret",
        lambda key, env_fallback=None: "made-up" if key == "cerebras_api_key" else None,
    )
    sent: list[str] = []

    async def post(self: Any, url: Any, **_kwargs: Any) -> httpx.Response:
        sent.append(str(url))
        return httpx.Response(503, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._dictation_cfg = DictationConfig(history_enabled=False)

    async def publish(_event: object) -> None:
        return None

    pipe._publish_event = publish  # type: ignore[assignment]
    pipe._dictation_protected_terms = lambda: ()  # type: ignore[assignment]
    pipe._insert_dictation = lambda text: SimpleNamespace(  # type: ignore[assignment]
        status="inserted", detail="", method="")

    await pipe._finish_dictation(
        raw_text=RAW, language="en", duration_s=6.0, target="chat", hung_up=False,
        stt_providers=("parakeet-local",), stt_models=("parakeet",), stt_calls=1,
    )

    assert [url for url in sent if "localhost" not in url and "127.0.0.1" not in url] == []


@pytest.fixture
def _parakeet_chosen(_own_host: Path) -> None:
    _own_host.write_text('[stt]\nprovider = "parakeet-local"\n', encoding="utf-8")


@pytest.mark.usefixtures("_parakeet_chosen")
async def test_local_wording_never_passes_a_configured_http_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dodaios_config, "get_secret", lambda key, env_fallback=None: None)
    seen: list[bytes] = []

    class Proxy(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            seen.append(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            self.send_response(502)
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            return None

    server = HTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name in ("NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy", "http_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{server.server_port}")
    await polish_client.aclose_shared_client()
    try:
        await polish.polish_transcript(
            RAW, language="en", cfg=dodaios_config.load_config().dictation
        )
    finally:
        await polish_client.aclose_shared_client()
        server.shutdown()
        server.server_close()

    assert seen == []
