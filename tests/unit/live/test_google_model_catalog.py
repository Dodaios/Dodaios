"""Future Google releases are simulated here, never queried from an account."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from dodaios.core import google_genai
from dodaios.live import google_model_catalog as catalog

_KEY = "AIza-fake-studio"
_NEW = "gemini-4.10-live"


def _card(model: str) -> str:
    """Minimal structured facts from the public Live card layout."""
    badges = [
        f'[**{capability}**](/docs/test) {{% badge type="supported" /%}}'
        for capability in ("Audio generation", "Function calling", "Live API")
    ]
    return f"""
    **Fast default mode** (omit `thinking_level` or set `MINIMAL`).
    Supports synchronous (`BLOCKING`) function calls.
    ## Documentation
    Stable: `{model}`
    {" ".join(badges)}
    ## Pricing
    * Feature * Free Tier * Paid Tier, per 1M tokens in USD
    ---
    * Input price * Free of charge * $0.75 (text) $3.00 or $0.005/min (audio)
    $1.00 or $0.002/min (image/video)
    ---
    * Output price (including thinking tokens) * Free of charge * $4.50 (text)
    $12.00 or $0.018/min (audio)
    {{% /table %}}
    **From `gemini-4-live`:** Use `{model}`.
    Omit `thinking_level` to preserve `turnComplete`
    lifecycle and function calling behavior.
    """


def _entry(name: str) -> dict:
    return {"name": f"models/{name}", "supportedGenerationMethods": ["bidiGenerateContent"],
            "inputTokenLimit": 131_072, "outputTokenLimit": 65_536}


@pytest.fixture
def wire(monkeypatch):
    state = SimpleNamespace(
        now=0, status=200, data={"models": [_entry(catalog._BASE)]}, requests=[], docs={},
    )
    client = httpx.AsyncClient

    async def serve(request: httpx.Request) -> httpx.Response:
        state.requests.append(request)
        assert request.method == "GET"
        if request.url.host == "generativelanguage.googleapis.com":
            assert request.headers["x-goog-api-key"] == _KEY
            assert str(request.url) == catalog._LIST + "?pageSize=1000"
            await asyncio.sleep(0)
            return httpx.Response(state.status, json=state.data)
        assert str(request.url).startswith(catalog._CARDS)
        assert "x-goog-api-key" not in request.headers
        slug = request.url.path.split("/")[-1].removesuffix(".md")
        card = state.docs.get(slug, _card(slug))
        return httpx.Response(200, text=card, headers={"content-type": "text/markdown"})

    monkeypatch.setattr(catalog, "time", SimpleNamespace(monotonic=lambda: state.now))
    monkeypatch.setattr(catalog, "_cache", {})
    monkeypatch.setattr(google_genai, "_ROUTE_CACHE", {})
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(**kw, transport=httpx.MockTransport(serve)),
    )
    return state


async def test_new_release_on_refresh_only_for_its_account_and_no_downgrade(wire, caplog):
    await asyncio.gather(*(catalog.refresh_google_models(_KEY) for _ in range(3)))
    wire.data["models"].extend([_entry(_NEW), _entry("gemini-4.9-live")])
    await catalog.refresh_google_models(_KEY)
    assert len(wire.requests) == 1
    assert catalog.latest_google_model(_KEY) == ""
    wire.now += 6 * 3600
    await catalog.refresh_google_models(_KEY)
    assert catalog.latest_google_model(_KEY) == _NEW
    assert catalog.latest_google_model("AIza-other") == ""
    assert len(wire.requests) == 3
    for status in (503, 429):
        wire.status = status
        wire.now += 6 * 3600
        await catalog.refresh_google_models(_KEY)
        assert catalog.latest_google_model(_KEY) == _NEW
    wire.status = 200
    previous = wire.data
    wire.data = {"models": [{"name": _NEW}]}
    wire.now += 6 * 3600
    await catalog.refresh_google_models(_KEY)
    assert catalog.latest_google_model(_KEY) == _NEW
    wire.data = previous
    wire.data["nextPageToken"] = "incomplete"
    wire.now += 6 * 3600
    await catalog.refresh_google_models(_KEY)
    assert catalog.latest_google_model(_KEY) == _NEW
    wire.data = {"models": [_entry("gemini-4.9-live")]}
    wire.now += 6 * 3600
    await catalog.refresh_google_models(_KEY)
    assert catalog.latest_google_model(_KEY) == ""
    assert "no longer available" in caplog.text
    assert _KEY not in caplog.text


async def test_revocation_disallows_a_previously_verified_model(wire, caplog):
    wire.data["models"].append(_entry(_NEW))
    await catalog.refresh_google_models(_KEY)
    assert catalog.latest_google_model(_KEY) == _NEW
    wire.now += 6 * 3600
    wire.status = 403
    await catalog.refresh_google_models(_KEY)
    assert catalog.latest_google_model(_KEY) == ""
    assert "access denied" in caplog.text


async def test_unrelated_or_unconfirmed_releases_never_reach_the_docs_host(wire, monkeypatch):
    monkeypatch.setattr(google_genai, "_configured_mode", lambda: "auto")
    for key in ("", "wrong-provider", "AQ.unknown"):
        await catalog.refresh_google_models(key)
    monkeypatch.setattr(google_genai, "_configured_mode", lambda: "always")
    await catalog.refresh_google_models("AQ.vertex")
    assert not wire.requests
    wire.data["models"].extend([
        _entry("gemini-4.1-live-translate"), _entry("gemini-4.1-live/../../private"),
        _entry("gemini-4.2-live-preview"), _entry("gemini-3.8-live"),
        _entry("gemini-4.3-live") | {"inputTokenLimit": 32_000},
        _entry("gemini-4.4-live") | {"supportedGenerationMethods": ["generateContent"]},
    ])
    await catalog.refresh_google_models(_KEY)
    assert len(wire.requests) == 1
    assert catalog.latest_google_model(_KEY) == ""


@pytest.mark.parametrize(("field", "other"), [
    (_NEW, "gemini-4-live"), ("Stable:", "Preview:"), ("$12.00", "$13.00"),
    ("Free of charge", "Unavailable"), ("Function calling", "File search"),
    ('type="supported"', 'type="not-supported"'), ("turnComplete", "interaction_status"),
    ("(`BLOCKING`)", "(`NON_BLOCKING`)"), ("Supports", "Does not support"),
    ("MINIMAL", "HIGH"), ("## Pricing", "## Pricing deprecated"),
])
def test_require_independent_confirmation_of_compatibility_and_price(field, other):
    assert not catalog._compatible(_NEW, _card(_NEW).replace(field, other))


async def test_invalid_or_oversized_cards_do_not_enable_an_upgrade(wire):
    wire.data["models"].extend([_entry(_NEW), _entry("gemini-4.9-live")])
    wire.docs = {_NEW: " " * 70_000 + _card(_NEW), "gemini-4.9-live": "unavailable"}
    await catalog.refresh_google_models(_KEY)
    assert catalog.latest_google_model(_KEY) == ""
