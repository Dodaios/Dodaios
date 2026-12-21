"""Only an account listing plus a compatible public model card can enable an update."""

from __future__ import annotations

import asyncio
from functools import partial

import httpx
import pytest

from dodaios.live import model_evidence as evidence

_VOICE = """# Example
Model ID: `gpt-live-1.10`
## Model details
- Input modalities: audio, text
- Output modalities: audio, text
## Pricing
### Live session duration
| Active | $0.05 | minute |
| Standby | $0.02 | minute |
## Endpoints
| Live | `v1/live/sessions` | Supported |
## Supported features
- streaming
- function_calling
"""
_REASONING = """# Example
Model ID: `gpt-6.10-sol`
`reasoning.effort` supports `low`, `medium` (default),
and `high`.
## Model details
- Input modalities: text, image
- Output modalities: text
- Reasoning token support
## Pricing
### Text tokens
| Input | $2.00 | 1M tokens |
| Cached input | $0.1 | 1M tokens |
| Cache writes | $2.5 | 1M tokens |
| Output | $10 | 1M tokens |
## Endpoints
| Responses | `v1/responses` | Supported |
## Supported features
- streaming
- function_calling
- image_input
- web_search
## Supported tools
- web_search
"""


@pytest.fixture
def cards(monkeypatch):
    docs = {}
    seen = []

    async def serve(request):
        assert request.method == "GET"
        assert request.url.host == "developers.openai.com"
        assert request.url.scheme == "https"
        assert not request.url.query
        assert request.url.path.startswith("/api/docs/models/")
        assert request.url.path.endswith(".md")
        assert "Authorization" not in request.headers and "Cookie" not in request.headers
        slug = request.url.path.split("/")[-1].removesuffix(".md")
        seen.append(slug)
        value = docs[slug]
        if isinstance(value, Exception):
            raise value
        if isinstance(value, httpx.Response):
            return value
        if value is None:
            await asyncio.sleep(10)
        return httpx.Response(200, content=value, headers={"content-type": "text/markdown"})

    factory = partial(httpx.AsyncClient, transport=httpx.MockTransport(serve))
    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return docs, seen


async def test_offline_baseline_is_an_intersection_with_the_selected_account(cards):
    _, seen = cards
    available = {"gpt-live-1.1", "gpt-6.2-sol", "gpt-6.3-astra", "gpt-6-luna"}
    result = await evidence.verified_models(available | {"gpt-live-1", "gpt-5.6-sol"})
    assert result.keys() == available
    assert result["gpt-live-1.1"] == ()
    assert "none" not in result["gpt-6.2-sol"]
    assert "max" in result["gpt-6.3-astra"]
    assert "none" in result["gpt-6-luna"]
    assert await evidence.verified_models(set()) == {}
    assert not seen


async def test_no_private_or_specialized_slug_can_be_sent_to_documentation(cards):
    _, seen = cards
    unusable = {
        "gpt-live-1.1-codex", "gpt-live-transcribe", "gpt-realtime-2.1",
        "gpt-live-2-mini", "gpt-live-1.2-2026-09-10", "gpt-6.3-astra-pro",
        "gpt-live-1.10?token=x", "gpt-live-1.10\n", "gpt-6.10-sol/foo",
        "gpt-6.10-sol#private", "ft:gpt-6-astra:account", "gpt-live-10.12345678",
        "gpt-live-１２", "gpt-06.08-luna", "gpt-6.9.4-sol", "",
    }
    assert all(not evidence.model_line(key) and not evidence.version(key) for key in unusable)
    assert await evidence.verified_models(unusable) == {}
    assert not seen


async def test_future_versions_require_public_proof_on_top_of_the_account_listing(cards):
    docs, seen = cards
    docs.update({"gpt-live-1.10": _VOICE, "gpt-6.10-sol": _REASONING})
    assert evidence.version("gpt-live-1.10") > evidence.version("gpt-live-1.9")
    assert evidence.model_line("gpt-6.10-sol") == "sol"
    assert await evidence.verified_models(set(docs)) == {
        "gpt-live-1.10": (),
        "gpt-6.10-sol": ("low", "medium", "high"),
    }
    assert sorted(seen) == sorted(docs)


async def test_an_explicit_list_of_fixed_efforts_is_respected(cards):
    docs, _ = cards
    docs["gpt-6.4-astra"] = (
        _REASONING.replace("gpt-6.10-sol", "gpt-6.4-astra")
        .replace("`reasoning.effort` supports", "For a fixed [reasoning effort](/guide), choose")
        .replace("and `high`.", "or `xhigh`. Omit effort otherwise.")
        .replace("$10", "$40")
        .replace("$2.00", "$8")
        .replace("$2.5", "$10")
        .replace("$0.1", "$0.4")
    )
    result = await evidence.verified_models(set(docs))
    assert result == {"gpt-6.4-astra": ("low", "medium", "xhigh")}


@pytest.mark.parametrize(
    "original,replacement",
    [
        ("gpt-6.10-sol", "gpt-6.9-sol"),
        ("# Example", "Status: Deprecated"),
        ("## Supported features", "## Unsupported features"),
        ("- function_calling", "- function_calling_beta"),
        ("- web_search", "- search"),
        ("## Supported tools", "## Unsupported tools"),
        ("- Reasoning token support", ""),
        ("`reasoning.effort` supports", "`reasoning.effort` rejects"),
        ("`reasoning.effort`", "Do not assume `reasoning.effort`"),
        ("| Supported |", "| Not supported |"),
        ("| Supported |", "| Supported |\n| Responses | `v1/responses` | Not supported |"),
        ("v1/responses", "v1/chat/completions"),
        ("text, image", "text"),
        ("$10", "$40"),
        ("$2.5", "$8"),
        ("$2.00", "$20"),
        ("$0.1", "$0.15"),
    ],
)
async def test_incomplete_or_conflicting_reasoning_evidence_is_not_a_release(
    cards, original, replacement,
):
    docs, _ = cards
    docs["gpt-6.10-sol"] = _REASONING.replace(original, replacement)
    assert await evidence.verified_models(set(docs)) == {}


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("offline"),
        httpx.Response(302, headers={"location": "https://example.org/"}),
        httpx.Response(200, text=_VOICE),
        _VOICE.replace("audio, text", "text"),
        _VOICE.replace("v1/live/sessions", "v1/realtime"),
        _VOICE.replace("$0.05", "$0.10"),
        _VOICE + ("x" * evidence._MAX_BYTES),
        b"\xff",
        None,
    ],
    ids=("offline", "redirect", "mime", "audio", "endpoint", "price", "size", "utf8", "timeout"),
)
async def test_bad_card_never_loses_other_verified_models(cards, monkeypatch, failure):
    docs, _ = cards
    docs.update({"gpt-live-1.10": failure, "gpt-6.10-sol": _REASONING})
    monkeypatch.setattr(evidence, "_TIMEOUT_S", 0.1)
    result = await evidence.verified_models({*docs, "gpt-live-1.1"})
    assert set(result) == {"gpt-live-1.1", "gpt-6.10-sol"}


async def test_lookup_budget_is_bounded_per_line_and_uses_numeric_order(cards):
    docs, seen = cards
    for minor in range(2, 12):
        model = f"gpt-live-1.{minor}"
        docs[model] = _VOICE.replace("gpt-live-1.10", model)
    assert set(await evidence.verified_models(set(docs))) == {"gpt-live-1.10", "gpt-live-1.11"}
    assert len(seen) == 2


async def test_only_transient_card_errors_keep_previously_verified_and_listed_ids(cards):
    docs, _ = cards
    model = "gpt-6.10-sol"
    prior = {model: ("medium",)}
    docs[model] = httpx.ConnectError("offline")
    assert await evidence.verified_models({model}, previous=prior) == prior
    assert await evidence.verified_models(set(), previous=prior) == {}
    docs[model] = _REASONING.replace("$10", "$40")
    assert await evidence.verified_models({model}, previous=prior) == {}
