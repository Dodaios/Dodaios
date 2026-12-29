"""Provider boundaries exercised with SDKs and local, scripted transports."""

import json

import httpx
import pytest
from anthropic import AsyncAnthropic

from dodaios.core.protocols import BrainMessage, BrainRequest
from dodaios.plugins.brain._anthropic_base import stream_complete
from tests.fakes.fake_anthropic_wire import AnthropicWire


async def test_claude_tool_history_uses_the_declared_names_without_mutating_history():
    wire = AnthropicWire()
    blocks = [
        {"type": "tool_use", "id": "one", "name": "github/search", "input": {}},
        {"type": "tool_use", "id": "two", "name": "github_search", "input": {}},
    ]
    request = BrainRequest(messages=(
        BrainMessage("user", "Search"), BrainMessage("assistant", blocks),
        BrainMessage("tool", "first", tool_call_id="one"),
        BrainMessage("tool", "second", tool_call_id="two"),
    ), tools=({"name": "github/search"}, {"name": "github_search"}))
    async with AsyncAnthropic(api_key="test-only", http_client=wire.client()) as client:
        assert [d async for d in stream_complete(client, "claude-sonnet-4-6", request)]
    payload = json.loads(wire.requests[0].content)
    declared = [tool["name"] for tool in payload["tools"]]
    history = [block["name"] for block in payload["messages"][1]["content"]]
    assert history == declared
    assert blocks[0]["name"] == "github/search"


@pytest.mark.parametrize("arguments", ['{"path":', '[]', 'null'])
async def test_claude_never_emits_malformed_executable_tools(arguments):
    wire = AnthropicWire()
    wire.tool_arguments = arguments
    received = []
    async with AsyncAnthropic(api_key="test-only", http_client=wire.client()) as client:
        with pytest.raises(ValueError, match="tool arguments"):
            async for delta in stream_complete(client, "claude-sonnet-4-6",
                BrainRequest(messages=(BrainMessage("user", "Read"),))):
                received.append(delta)
    assert not any(d.tool_call for d in received)


@pytest.mark.parametrize("arguments,finish", [('{"path":', "tool_calls"),
    ('[]', "tool_calls"), ('null', "tool_calls"), ('{"path":"a"}', "length")])
async def test_openai_compatible_streams_never_emit_broken_tool_calls(arguments, finish):
    from openai import AsyncOpenAI

    from dodaios.plugins.brain._openai_base import stream_complete as stream_openai
    from tests.fakes.fake_openai_tool_wire import OpenAIToolWire

    wire = OpenAIToolWire(arguments, finish)
    received = []
    async with AsyncOpenAI(api_key="test-only", http_client=httpx.AsyncClient(
        transport=httpx.MockTransport(wire.handle),
    )) as client:
        if finish == "length":
            received = [delta async for delta in stream_openai(client, "test", BrainRequest(
                messages=(BrainMessage("user", "Read"),),
            ))]
            assert any(delta.finish_reason == "length" for delta in received)
        else:
            with pytest.raises(ValueError, match="tool"):
                async for delta in stream_openai(client, "test", BrainRequest(messages=(
                    BrainMessage("user", "Read"),))):
                    received.append(delta)
    assert not any(delta.tool_call for delta in received)


async def test_ollama_native_calls_forward_resolved_endpoint_auth(monkeypatch, tmp_path):
    from dodaios.brain import ollama_profiles
    from dodaios.brain.model_catalog import ModelCatalog
    from dodaios.core import config
    from dodaios.plugins.brain.ollama import OllamaBrain

    seen = []
    models = [{"name": "test:latest", "size": 100}]
    root = "http://ollama.test/p/ollama"

    def respond(request):
        seen.append(request)
        assert request.headers.get("Authorization") == "Bearer test-proxy-token"
        if request.url.path.endswith("/api/tags"):
            return httpx.Response(200, json={"models": models})
        if request.url.path.endswith("/api/show"):
            return httpx.Response(200, json={"capabilities": ["completion", "tools"],
                "model_info": {"test.context_length": 8192}})
        return httpx.Response(200, json={"status": "success", "done": True})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(
        **{**kwargs, "transport": httpx.MockTransport(respond)}))
    monkeypatch.setattr(config, "resolve_provider_endpoint", lambda *args, **kwargs:
        config.ResolvedEndpoint(base_url=root, credential="test-proxy-token", via_proxy=True))
    monkeypatch.setattr(config, "get_provider_secret", lambda provider: None)
    brain = OllamaBrain()
    assert await brain._resolve_model(need_tools=True) == "test:latest"
    monkeypatch.setattr(brain, "_model_options", lambda model:
        config.OllamaModelOptions(num_ctx=4096, keep_alive="1m"))
    ollama_profiles.reset_process_memo()
    await brain._apply_model_options("test:latest", BrainRequest(messages=()))
    catalog = ModelCatalog(cache_path=tmp_path / "catalog.json")
    rows = await catalog._fetch_raw("ollama")
    assert rows and rows[0].context_length == 8192
    assert {request.url.path.rsplit("/", 1)[-1] for request in seen} >= {
        "tags", "show", "create", "generate",
    }
