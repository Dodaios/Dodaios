"""The time a caller gives ``ask_seat`` reaches every seat it can pick, and only that call.

``BrainRequest.timeout_s`` carries the caller's time to the provider: how long a local
server may stay silent (a model on a CPU alone sends nothing while it reads a long
prompt), how long a subscription CLI's turn may run. Connecting keeps the provider's
own short limit. A request without it, as every other caller sends, keeps the
provider's own limits.

The local seats run the real providers against a real local server
(:class:`~tests.fakes.slow_model_server.SlowModelServer`); the subscription seats run
the real CLI brains with only their process (or App Server) replaced. Each provider's
own limit is shrunk (120 s to a fraction of a second) so a test stays silent past it
in about a second.
"""

from __future__ import annotations

import asyncio
import functools
import time
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from dodaios.brain import background_policy
from dodaios.brain.background_policy import BackgroundDeferred
from dodaios.core.protocols import BrainMessage, BrainRequest
from dodaios.plugins.brain import _openai_base, antigravity, claude_cli, codex, opencode
from dodaios.self_build import brain
from tests.fakes.slow_model_server import SlowModelServer

#: The caller's time in these tests: far longer than any seat here needs.
GIVEN_S = 10.0


@pytest.mark.parametrize("provider", ["local-openai", "ollama"])
async def test_a_local_seat_waits_out_a_silence_past_its_providers_own_read_limit(
    monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    seat = brain.Seat(provider, "m", "local")
    with SlowModelServer(silence_s=1.0) as server:
        server.install(monkeypatch, read_s=0.3)
        assert await brain.ask_seat(seat, "s", "p", timeout_s=GIVEN_S) == "answer"
        # The self-build loop's own calls name no time: the provider keeps its limit.
        assert await brain.ask_seat(seat, "s", "p") is None
        monkeypatch.setattr(brain, "seats", lambda config: [seat])
        with pytest.raises(BackgroundDeferred):
            await brain.ask(None, "s", "p")
        assert server.chats == 3


def _request(**given: Any) -> BrainRequest:
    return BrainRequest(messages=(BrainMessage(role="user", content="hi"),), **given)


class _Recorder:
    """An SDK client that records what one call was sent, with its own limits."""

    def __init__(self) -> None:
        self.timeout = httpx.Timeout(connect=2.0, read=120.0, write=30.0, pool=30.0)
        self.sent: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs: Any) -> Any:
        self.sent.append(kwargs)
        raise RuntimeError("recorded")


async def _send(request: BrainRequest) -> dict[str, Any]:
    client = _Recorder()
    with pytest.raises(RuntimeError, match="recorded"):
        async for _ in _openai_base.stream_complete(client, "m", request):
            pass
    return client.sent[0]


async def test_only_the_read_limit_of_that_one_call_grows_and_others_send_what_they_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_openai_base, "_PARAM_ADAPTATION_CACHE", {})
    plain = await _send(_request())
    assert "timeout" not in plain  # the client's own limits, as before
    given = await _send(_request(timeout_s=2_400.0))
    assert given.pop("timeout") == httpx.Timeout(connect=2.0, read=2_400.0, write=30.0, pool=30.0)
    assert given == plain  # nothing else about the call changes


class _Stdin:
    def write(self, data: bytes) -> None:
        del data

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        return None


class _SlowCli:
    """A CLI process that answers ``stdout`` after ``seconds`` of work."""

    pid = None
    returncode = 0

    def __init__(self, stdout: bytes, seconds: float) -> None:
        self.stdin = _Stdin()
        self._stdout = stdout
        self._seconds = seconds

    async def communicate(self, input: bytes | None = None) -> tuple[bytes, bytes]:  # noqa: A002
        del input
        await asyncio.sleep(self._seconds)
        return self._stdout, b""

    def kill(self) -> None:
        return None

    async def wait(self) -> int:
        return 0


class _SlowTurn:
    """The App Server's notifications of one turn: its answer comes after ``seconds``."""

    def __init__(self, seconds: float) -> None:
        self._ready = time.monotonic() + seconds
        turn = {"threadId": "t", "turnId": "u"}
        self._notes = [
            SimpleNamespace(
                method="item/completed",
                params={**turn, "item": {"type": "agentMessage", "text": "answer"}},
            ),
            SimpleNamespace(
                method="turn/completed", params={**turn, "turn": {"id": "u", "status": "completed"}}
            ),
        ]

    async def get(self, timeout_s: float | None = None) -> Any:
        wait = max(0.0, self._ready - time.monotonic())
        if timeout_s is not None and wait > timeout_s:
            await asyncio.sleep(timeout_s)
            raise TimeoutError
        await asyncio.sleep(wait)
        return self._notes.pop(0)

    def close(self) -> None:
        return None


class _SlowAppServer:
    """The App Server of the ChatGPT login, answering one turn after ``seconds``."""

    def __init__(self, seconds: float) -> None:
        self._seconds = seconds

    async def text_thread_start(self, **kwargs: Any) -> dict[str, Any]:
        del kwargs
        return {"thread": {"id": "t"}}

    def subscribe(self, thread_id: str) -> _SlowTurn:
        del thread_id
        return _SlowTurn(self._seconds)

    async def turn_start(self, thread_id: str, prompt: str) -> dict[str, Any]:
        del thread_id, prompt
        return {"turn": {"id": "u"}}

    async def turn_interrupt(self, thread_id: str, turn_id: str) -> dict[str, Any]:
        del thread_id, turn_id
        return {}

    async def thread_unsubscribe(self, thread_id: str) -> dict[str, Any]:
        del thread_id
        return {}

    async def close(self) -> None:
        return None


def _cli_seat(monkeypatch: pytest.MonkeyPatch, provider: str, seconds: float) -> brain.Seat:
    """A subscription seat whose real brain works ``seconds`` with a cap of 0.2 s."""
    from dodaios.brain import provider_registry, resolver
    from dodaios.google_cli.resolver import GoogleCli

    module: Any
    cls: Any
    if provider == "claude-cli":
        module, cls, out = claude_cli, claude_cli.ClaudeCliBrain, b"answer"
        monkeypatch.setattr(claude_cli, "_resolve_claude_binary", lambda: "claude")
        monkeypatch.setattr(claude_cli, "_supported_flags", frozenset())
    elif provider == "antigravity":
        module, cls, out = antigravity, antigravity.AntigravityBrain, b'{"response": "answer"}'
        cli = GoogleCli(kind="gemini", argv_prefix=["gemini"])
        monkeypatch.setattr(antigravity, "resolve_google_cli", lambda: cli)
    elif provider == "opencode":
        module, cls = opencode, opencode.OpenCodeBrain
        out = b'{"type":"text","part":{"text":"answer"}}\n'
        monkeypatch.setattr(opencode, "_argv_prefix", lambda: ["opencode"])
        monkeypatch.setattr(opencode, "_probe_flags", lambda _prefix: frozenset())
        monkeypatch.setattr(opencode, "_in_database", lambda *_args: [])
    elif provider == "codex":
        module, cls, out = codex, codex.CodexBrain, b""
        monkeypatch.setattr(
            "dodaios.codex_app_server.CodexAppServerClient",
            lambda *_a, **_k: _SlowAppServer(seconds),
        )
    else:  # the same seat over ``codex exec``, its text-only path
        module, cls = codex, functools.partial(codex.CodexBrain, subscription_text_only=True)
        out = b'{"type":"item.completed","item":{"type":"agent_message","text":"answer"}}\n'
        monkeypatch.setattr(codex, "_resolve_codex_binary", lambda: "codex")
        monkeypatch.setattr(codex, "_ensure_node_reachable", lambda env, binary: None)

    async def spawn(*_argv: Any, **_kwargs: Any) -> _SlowCli:
        return _SlowCli(out, seconds)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(module, "_CLI_TIMEOUT_S", 0.2)  # stands in for its 90-120 s
    name = provider.split()[0]
    plugins = [SimpleNamespace(name=name, load=lambda: cls)]
    monkeypatch.setattr(provider_registry, "entry_points", lambda group: plugins)
    registry = provider_registry.BrainProviderRegistry()
    monkeypatch.setattr(resolver, "_get_registry", lambda: registry)
    model = "x/y" if name == "opencode" else None
    return brain.Seat(name, model, background_policy._billing(name))


@pytest.mark.parametrize(
    "provider", ["claude-cli", "codex", "codex exec", "antigravity", "opencode"]
)
async def test_a_subscription_seat_runs_past_its_own_cap_when_the_call_allows_it(
    monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    seat = _cli_seat(monkeypatch, provider, seconds=0.8)
    assert await brain.ask_seat(seat, "s", "p", timeout_s=GIVEN_S) == "answer"
    # A call that names no time keeps the CLI's own cap.
    seat = _cli_seat(monkeypatch, provider, seconds=0.8)
    assert await brain.ask_seat(seat, "s", "p") is None


def test_every_seat_ask_seat_can_pick_is_covered_here() -> None:
    """``brain.seats`` returns only subscription and local providers that have a brain
    plugin; each is tested above. A new one fails this until it honours the time."""
    from dodaios.providers.catalog import PROVIDERS, provider_billing

    pyproject = Path(__file__).resolve().parents[3] / "pyproject.toml"
    plugins = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["entry-points"]
    seats = {
        spec.id
        for spec in PROVIDERS
        if spec.tier == "brain"
        and provider_billing(spec) != "api"
        and spec.id in plugins["jarvis.brain"]
    }
    assert seats == {"local-openai", "ollama", "claude-cli", "codex", "antigravity", "opencode"}
