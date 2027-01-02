"""A rejected subscription request must not become a retryable server failure."""

from __future__ import annotations

import httpx
import pytest

from dodaios.core.http_pool import HttpClientPool
from dodaios.live.subscription_auth import SubscriptionCredentials
from dodaios.live.subscription_reasoning import SubscriptionReasoning


@pytest.mark.parametrize("body", [b"not JSON", b"x" * 70_000], ids=["invalid", "oversized"])
async def test_invalid_error_bodies_still_report_rejection_without_leaking(body):
    from dodaios.live.subscription_reasoning import SubscriptionReasoningError

    async def credentials(**kwargs):
        return SubscriptionCredentials("fixture-token", "fixture-account")

    client = SubscriptionReasoning(
        credentials,
        http_pool=HttpClientPool(
            transport=httpx.MockTransport(lambda request: httpx.Response(400, content=body))
        ),
    )
    try:
        with pytest.raises(SubscriptionReasoningError, match="HTTP 400") as caught:
            async for _ in client.stream(model="selected", input=[], instructions="", tools=[]):
                pass
        assert caught.value.status == 400
        assert caught.value.code == "invalid_request_error"
        assert body.decode() not in str(caught.value)
    finally:
        await client.aclose()


async def test_broken_error_body_keeps_the_received_http_status():
    from dodaios.live.subscription_reasoning import SubscriptionReasoningError

    class BrokenBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise httpx.ReadError("private transport diagnostics")
            yield b""  # pragma: no cover - async iterator protocol

    async def credentials(**kwargs):
        return SubscriptionCredentials("fixture-token", "fixture-account")

    client = SubscriptionReasoning(
        credentials,
        http_pool=HttpClientPool(
            transport=httpx.MockTransport(lambda request: httpx.Response(400, stream=BrokenBody()))
        ),
    )
    try:
        with pytest.raises(SubscriptionReasoningError, match="HTTP 400") as caught:
            async for _ in client.stream(model="selected", input=[], instructions="", tools=[]):
                pass
        assert caught.value.status == 400
        assert "private" not in str(caught.value)
    finally:
        await client.aclose()
