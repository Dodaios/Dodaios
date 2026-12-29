"""Why a provider refused a model call, in words a person can act on.

A provider's HTTP status alone misleads: OpenAI answers an empty credit
balance with 429 and OpenRouter with 402. Each of those reads as "rate
limited, try again in 30 s" — and no retry will ever succeed. This module
tells them apart:

* **No credits / no quota** on a key -> 402 ``billing``.
* **Usage limit reached** (a plan's allowance, such as a subscription's or a
  daily quota, is used up until it resets) -> 429 ``usage_limit``: never
  "try again in 30 s", but another connected model to use until then.
* **Provider not reachable** (a local model server that is not running, no
  network) -> 503 ``provider_unreachable``.
* **Context too long** -> 400 ``context_length_exceeded``.
* **Took too long** (a read timeout while the model was still working) -> 504
  ``timeout``, never "not reachable".
* **Model not offered**, **tools not supported**, **tool schema refused** ->
  404 ``model_not_found`` / 400 ``tools_unsupported`` / 400
  ``invalid_tool_schema``: deterministic, so nothing retries them.

Messages never copy the provider's response body; the body is only matched.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Final

from dodaios.core.tools_rejection import TOOLS_UNSUPPORTED_PHRASES, tools_rejection_hint

log = logging.getLogger(__name__)

#: Error codes providers use for an empty balance or a spent quota.
_BILLING_CODES: Final[frozenset[str]] = frozenset(
    {
        "insufficient_quota",
        "insufficient_credits",
        "billing_not_active",
        "billing_hard_limit_reached",
        "credit_balance_exhausted",
        "payment_required",
    }
)

#: Wording of the same, for providers that send no structured code. Matched in
#: lower case. Gemini's "limit: 0" means the key has no quota at all for the
#: model (free tier without access), which no wait fixes.
_BILLING_PHRASES: Final[tuple[str, ...]] = (
    "no credits",
    "insufficient credits",
    "insufficient balance",
    "credit balance is too low",
    "out of credits",
    "add more credits",
    "limit: 0,",
)

#: Codes and wording of a plan's spent allowance (a subscription's usage
#: limit, a daily request quota): it comes back when the allowance resets,
#: not after a short wait. Matched on a 429 or a status-less error only.
_USAGE_LIMIT_CODES: Final[frozenset[str]] = frozenset(
    {
        "usage_limit_reached",
        "usage_limit_exceeded",
        "subscription_sharing_usage_limit_exceeded",
    }
)
_USAGE_LIMIT_PHRASES: Final[tuple[str, ...]] = (
    "usage limit",
    "usage_limit",
    "allowance resets",
    "requests per day",
    "perday",
    "daily limit",
    "daily quota",
)

#: Transport failures, by class name across the SDKs (openai, anthropic,
#: httpx): the name is the stable capability signal, a class import is not.
#: A connect failure means nothing answered; it is checked before the
#: timeouts below, because the SDKs wrap a connect timeout in their timeout
#: class.
_UNREACHABLE_ERRORS: Final[frozenset[str]] = frozenset(
    {"APIConnectionError", "ConnectError", "ConnectTimeout"}
)
_CONNECT_ERRORS: Final[frozenset[str]] = frozenset({"ConnectError", "ConnectTimeout"})

#: The model was reached and did not answer in time (a long thinking phase,
#: a slow local prefill): worth another try, never "start the server".
_TIMEOUT_ERRORS: Final[frozenset[str]] = frozenset(
    {
        "APITimeoutError",
        "ReadTimeout",
        "WriteTimeout",
        "PoolTimeout",
        "TimeoutException",
        "TimeoutError",
    }
)

#: A request longer than the model's context window, in each provider's
#: words (OpenAI/OpenRouter/vLLM, Anthropic, Gemini, llama.cpp). Matched in
#: lower case, on a 4xx or a status-less stream error only.
_OVERFLOW_CODES: Final[frozenset[str]] = frozenset(
    {"context_length_exceeded", "string_above_max_length", "request_too_large"}
)
_OVERFLOW_PHRASES: Final[tuple[str, ...]] = (
    "context length",
    "context_length",
    "maximum context",
    "context window",
    "prompt is too long",
    "input is too long",
    "too many tokens",
    "exceeds the maximum number of tokens",
    "input token count",
    "max_model_len",
    "maximum allowed input length",
    "reduce the length of the messages",
)

_MODEL_MISSING_CODES: Final[frozenset[str]] = frozenset({"model_not_found"})
#: One list with the brains' tool-less retry (llama.cpp ``--jinja``, vLLM
#: ``--enable-auto-tool-choice``, Ollama "does not support tools").
_TOOLS_UNSUPPORTED_PHRASES: Final[tuple[str, ...]] = TOOLS_UNSUPPORTED_PHRASES
_TOOL_SCHEMA_CODES: Final[frozenset[str]] = frozenset(
    {"invalid_function_parameters", "invalid_tool_schema"}
)
_TOOL_SCHEMA_PHRASES: Final[tuple[str, ...]] = (
    "invalid schema for function",
    "input_schema",
    "function_declarations",
    "json schema is invalid",
)

@dataclass(frozen=True, slots=True)
class Refusal:
    """HTTP status, machine code and plain message of a refused model call."""

    status: int
    code: str
    message: str


def _status(exc: BaseException) -> int | None:
    for value in (
        getattr(exc, "status_code", None),
        getattr(exc, "status", None),
        # google-genai: ``code`` is the HTTP status, ``status`` its name.
        getattr(exc, "code", None),
        getattr(getattr(exc, "response", None), "status_code", None),
    ):
        if isinstance(value, int) and not isinstance(value, bool) and 100 <= value < 600:
            return value
    return None


def _codes_and_text(exc: BaseException) -> tuple[set[str], str]:
    """The structured error codes and the lower-cased text, for matching only."""
    codes: set[str] = set()
    body = getattr(exc, "body", None)
    if body is None:
        body = getattr(exc, "details", None)  # google-genai
    error = body.get("error", body) if isinstance(body, dict) else None
    for source in (exc, error if isinstance(error, dict) else None):
        if source is None:
            continue
        for field in ("code", "type", "status"):
            value = source.get(field) if isinstance(source, dict) else getattr(source, field, None)
            if isinstance(value, str) and value:
                codes.add(value.lower())
    return codes, f"{exc} {body if body is not None else ''}".lower()


def _chain(exc: BaseException) -> list[BaseException]:
    seen: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and current not in seen and len(seen) < 5:
        seen.append(current)
        current = current.__cause__ or current.__context__
    return seen


#: How providers are named in a message (the id otherwise).
_LABELS: Final[dict[str, str]] = {
    "claude-api": "Anthropic",
    "openai": "OpenAI",
    "openai-codex": "The ChatGPT subscription",
    "grok": "xAI (Grok)",
    "openrouter": "OpenRouter",
    "nvidia": "NVIDIA",
    "gemini": "Google Gemini",
    "vertex": "Google Vertex AI",
    "ollama": "Ollama",
    "local-openai": "The local model server",
}


def _label(provider: str) -> str:
    return _LABELS.get(provider, provider)


def _usage_limit_message(provider: str) -> str:
    """A spent allowance; never a short "try again in N s": waiting a moment does not help."""
    return (
        f"{_label(provider)} reached its usage limit: the plan's allowance is used up "
        "until it resets. Until then, choose another connected model in the agent's "
        "settings. No fallback provider was called."
    )


def _class_names(exc: BaseException) -> set[str]:
    return {cls.__name__ for err in _chain(exc) for cls in type(err).__mro__}


def classify(provider: str, exc: BaseException, model: str = "") -> Refusal | None:
    """The actionable refusal behind ``exc``, or ``None`` for an ordinary error."""
    status = _status(exc)
    codes, text = _codes_and_text(exc)
    if status == 402 or (
        status in (400, 403, 429)
        and (codes & _BILLING_CODES or any(phrase in text for phrase in _BILLING_PHRASES))
    ):
        return Refusal(
            402,
            "billing",
            f"{_label(provider)} has no credits or quota left on this key, so retrying "
            "will not help. Top it up with the provider, or choose another connected "
            "model in the agent's settings.",
        )
    if status in (429, None) and (
        codes & _USAGE_LIMIT_CODES or any(phrase in text for phrase in _USAGE_LIMIT_PHRASES)
    ):
        return Refusal(429, "usage_limit", _usage_limit_message(provider))
    if (status in (400, 413, 422) or status is None) and (
        codes & _OVERFLOW_CODES or any(phrase in text for phrase in _OVERFLOW_PHRASES)
    ):
        return Refusal(
            400,
            "context_length_exceeded",
            "Context length exceeded: the conversation is longer than "
            f"{model or 'the model'}'s context window on {_label(provider)}. Compress "
            "or shorten the conversation and send it again.",
        )
    # llama.cpp answered a tools request without ``--jinja`` with HTTP 500 in
    # older builds; the phrases are specific enough to accept that status too.
    if status in (400, 422, 500, None) and any(
        phrase in text for phrase in _TOOLS_UNSUPPORTED_PHRASES
    ):
        return Refusal(
            400,
            "tools_unsupported",
            f"{model or 'This model'} on {_label(provider)} cannot call tools, which the "
            "agent needs. Choose a model with tool support in the agent's settings. "
            f"{tools_rejection_hint(text) or ''}".rstrip(),
        )
    if status in (400, 422) and (
        codes & _TOOL_SCHEMA_CODES or any(phrase in text for phrase in _TOOL_SCHEMA_PHRASES)
    ):
        return Refusal(
            400,
            "invalid_tool_schema",
            f"{_label(provider)} refused one of the agent's tool definitions, so the "
            "request cannot succeed as it is. Turn off the newest tool or MCP server, or "
            "choose another model.",
        )
    if status == 404 or (status in (400, None) and codes & _MODEL_MISSING_CODES):
        return Refusal(
            404,
            "model_not_found",
            f"{_label(provider)} does not offer the model "
            f"{model or 'selected for this agent'} (or its server address is wrong). "
            "Choose another model in the agent's settings, or pull it first if it is a "
            "local model.",
        )
    if status is None:
        names = _class_names(exc)
        if names & _CONNECT_ERRORS:
            return _unreachable(provider)
        if names & _TIMEOUT_ERRORS:
            return Refusal(
                504,
                "timeout",
                f"{_label(provider)} took too long to answer {model or 'this request'}. "
                "Try again; a long request on a slow or busy model can take minutes.",
            )
        if names & _UNREACHABLE_ERRORS:
            return _unreachable(provider)
    return None


def _unreachable(provider: str) -> Refusal:
    return Refusal(
        503,
        "provider_unreachable",
        f"{_label(provider)} is not reachable. If it is a model server on this "
        "computer, start it; otherwise check the connection, or choose another "
        "model in the agent's settings.",
    )
