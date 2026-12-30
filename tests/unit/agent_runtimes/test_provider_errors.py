"""Provider refusals a retry cannot fix are named as what they are.

Measured live 2026-10-07: an empty OpenAI balance answers 429, OpenRouter 402,
and a stopped local server times out. All of them used to read as "rate limited, try again in 30 s".
"""

from __future__ import annotations

from typing import Any

import pytest

from dodaios.agent_runtimes.provider_errors import classify


class ProviderStatusError(Exception):
    """The shape the openai / anthropic SDKs raise: a status and a parsed body."""

    def __init__(self, status: int, body: Any = None, message: str = "Error") -> None:
        super().__init__(message)
        self.status_code = status
        self.body = body


class APITimeoutError(Exception):
    """Named like the SDKs' transport error; the name is the signal."""


def test_an_empty_openai_balance_is_billing_not_a_rate_limit() -> None:
    exc = ProviderStatusError(
        429,
        {"error": {"message": "You have no credits remaining.", "code": "insufficient_quota"}},
    )
    refusal = classify("openai", exc)
    assert refusal is not None
    assert (refusal.status, refusal.code) == (402, "billing")
    assert "OpenAI" in refusal.message
    assert "no credits remaining" not in refusal.message  # never the provider's body


def test_payment_required_is_billing() -> None:
    refusal = classify("openrouter", ProviderStatusError(402, {"error": {"code": 402}}))
    assert refusal is not None and refusal.status == 402


def test_a_zero_quota_is_billing() -> None:
    body = {"error": {"message": "Quota exceeded for metric: x, limit: 0, model: m"}}
    refusal = classify("gemini", ProviderStatusError(429, body))
    assert refusal is not None and refusal.code == "billing"


def test_an_ordinary_rate_limit_stays_unclassified() -> None:
    body = {"error": {"type": "rate_limit_error", "message": "Error"}}
    assert classify("claude-api", ProviderStatusError(429, body)) is None
    assert classify("openai", ProviderStatusError(500)) is None


class ConnectTimeout(Exception):
    """httpx's connect timeout: nothing accepted the connection."""


class ReadTimeout(Exception):
    """httpx's read timeout: the server was reached and went quiet."""


def _timeout(cause: Exception) -> APITimeoutError:
    """An SDK timeout wrapping the transport error, as openai/anthropic raise it."""
    try:
        raise APITimeoutError("Request timed out.") from cause
    except APITimeoutError as exc:
        return exc


def test_a_stopped_local_server_is_unreachable() -> None:
    # Windows refuses a closed localhost port only after the connect timeout.
    refusal = classify("local-openai", _timeout(ConnectTimeout("connect timed out")))
    assert refusal is not None
    assert (refusal.status, refusal.code) == (503, "provider_unreachable")


def test_a_wrapped_transport_error_is_found_in_the_chain() -> None:
    try:
        try:
            raise ConnectTimeout("timed out")
        except ConnectTimeout as inner:
            raise RuntimeError("stream failed") from inner
    except RuntimeError as outer:
        refusal = classify("ollama", outer)
    assert refusal is not None and refusal.code == "provider_unreachable"


def test_a_model_that_took_too_long_is_a_timeout_not_unreachable() -> None:
    refusal = classify("openai", _timeout(ReadTimeout("read timed out")), "gpt-5.5")
    assert refusal is not None
    assert (refusal.status, refusal.code) == (504, "timeout")
    assert "took too long" in refusal.message and "start it" not in refusal.message


_OVERFLOWS = [
    # OpenAI / OpenRouter
    ProviderStatusError(
        400,
        {"error": {"code": "context_length_exceeded", "type": "invalid_request_error"}},
        "This model's maximum context length is 400000 tokens.",
    ),
    # Anthropic
    ProviderStatusError(
        400,
        {"type": "error", "error": {"type": "invalid_request_error"}},
        "prompt is too long: 210000 tokens > 200000 maximum",
    ),
    # vLLM / local servers
    ProviderStatusError(400, None, "max_tokens is too large: this exceeds max_model_len"),
    # A stream error event without a status
    RuntimeError("Responses API stream failed: Your input exceeds the context window"),
]


@pytest.mark.parametrize("exc", _OVERFLOWS)
def test_a_context_overflow_is_named(exc: Exception) -> None:
    refusal = classify("openai", exc, "gpt-5.5")
    assert (refusal.status, refusal.code) == (400, "context_length_exceeded")
    assert "context length exceeded" in refusal.message.lower()


def test_a_gemini_overflow_is_found_on_the_genai_error_shape() -> None:
    class ClientError(Exception):  # google-genai: ``code`` int, ``status`` name
        def __init__(self) -> None:
            super().__init__("400 INVALID_ARGUMENT. The input token count (1200000) exceeds "
                             "the maximum number of tokens allowed (1048576).")
            self.code = 400
            self.status = "INVALID_ARGUMENT"
            self.details = {"error": {"code": 400, "status": "INVALID_ARGUMENT"}}

    refusal = classify("gemini", ClientError())
    assert refusal.code == "context_length_exceeded"


def test_a_daily_quota_on_a_key_is_a_usage_limit_without_the_providers_body() -> None:
    message = "Quota exceeded for metric: GenerateRequestsPerDayPerProjectPerModel-FreeTier"
    refusal = classify("gemini", ProviderStatusError(429, {"error": {"message": message}}))
    assert refusal is not None and (refusal.status, refusal.code) == (429, "usage_limit")
    assert "GenerateRequests" not in refusal.message
    assert "another connected model" in refusal.message
