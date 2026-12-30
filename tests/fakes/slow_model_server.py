"""A local model server that, like a model on a CPU alone, says nothing while it reads.

OpenAI-compatible ``POST /v1/chat/completions`` on a real loopback socket, because a
client's read limit only fires on a real connection: the status line and headers go
out at once, then nothing for ``silence_s`` (the model reads the prompt), then the
answer streams. Every other request answers 404, like a server that states no
context window. The real local providers (``LocalOpenAIBrain``, ``OllamaBrain``) talk
to it when their endpoint is pointed at :attr:`SlowModelServer.root`.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace, TracebackType
from typing import Any

from tests.fakes.loopback_http import LoopbackHTTPServer


class SlowModelServer:
    """Answers each chat with ``answer`` after ``silence_s`` seconds of silence."""

    def __init__(self, silence_s: float, answer: str = "answer") -> None:
        self.silence_s = silence_s
        self.answer = answer
        #: How many chat requests arrived.
        self.chats = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                del args  # quiet: the test reads ``chats``, not a log

            def do_GET(self) -> None:
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if not self.path.startswith("/v1/chat/completions"):
                    self.send_response(404)
                    self.end_headers()
                    return
                owner.chats += 1
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.flush()
                time.sleep(owner.silence_s)
                chunk = {
                    "id": "slow",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": "m",
                    "choices": [
                        {"index": 0, "delta": {"content": owner.answer}, "finish_reason": None}
                    ],
                }
                try:
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the client gave up during the silence: nothing left to send

        self._server = LoopbackHTTPServer(("127.0.0.1", 0), Handler)
        self.root = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def install(self, monkeypatch: Any, *, read_s: float) -> None:
        """Point both local providers at this server, built by the real brain registry.

        ``read_s`` stands in for the providers' own read limit (120 s), so a test
        stays silent past it in about a second. Connecting keeps their own limit.
        """
        import httpx

        from dodaios.brain import provider_registry, resolver
        from dodaios.core import config as cfg
        from dodaios.plugins.brain import local_openai, ollama

        for module in (local_openai, ollama):
            own = module.CLIENT_TIMEOUT
            shrunk = httpx.Timeout(connect=own.connect, read=read_s, write=own.write, pool=own.pool)
            monkeypatch.setattr(module, "CLIENT_TIMEOUT", shrunk)
        endpoint = cfg.ResolvedEndpoint(base_url=self.root, credential=None, via_proxy=False)
        monkeypatch.setattr(cfg, "resolve_provider_endpoint", lambda *_a, **_k: endpoint)
        plugins = [
            SimpleNamespace(name="local-openai", load=lambda: local_openai.LocalOpenAIBrain),
            SimpleNamespace(name="ollama", load=lambda: ollama.OllamaBrain),
        ]
        monkeypatch.setattr(provider_registry, "entry_points", lambda group: plugins)
        registry = provider_registry.BrainProviderRegistry()
        monkeypatch.setattr(resolver, "_get_registry", lambda: registry)

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> SlowModelServer:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
