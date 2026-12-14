"""OpenRouter — Universal gateway for all top LLMs (OpenAI-compatible).

One API key → access to Claude, GPT, Gemini, Llama, Qwen, DeepSeek, and more.
Model names are namespaced ("anthropic/claude-opus-4.7", "openai/gpt-5").
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from typing import Any

from dodaios.core import config as cfg
from dodaios.core.protocols import BrainDelta, BrainRequest

from ._openai_base import CLIENT_TIMEOUT, stream_complete

log = logging.getLogger(__name__)

# Last-resort default when the brain is built with NO model. OpenRouter is a
# gateway, so this must NEVER be a paid Anthropic id — that silently billed the
# single most expensive model in the catalog on a spend-limited key (live forensic
# 2026-06-29). A free general-purpose model degrades with a clean 404 if retired,
# rather than charging the user (§3/AP-22). The manager passes the user's PICK in
# almost every path; this only bites a genuinely model-less construction.
DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
BASE_URL = "https://openrouter.ai/api/v1"

#: Safe default fallback chain used ONLY when the active model ends with ``:free``
#: and no explicit ``openrouter_fallback_models`` list is configured.
DEFAULT_FREE_FALLBACK_MODELS: tuple[str, ...] = (
    "meta-llama/llama-3.3-70b-instruct:free",
    "google/gemma-3-27b-it:free",
    "qwen/qwen3-32b:free",
)


def _is_free_model(model: str) -> bool:
    return model.strip().lower().endswith(":free")


def _is_rate_limit_error(exc: Exception) -> bool:
    """True when *exc* represents an OpenRouter HTTP 429 / rate-limit failure."""
    if getattr(exc, "status_code", None) == 429:
        return True
    response = getattr(exc, "response", None)
    if getattr(response, "status_code", None) == 429:
        return True
    if type(exc).__name__ == "RateLimitError":
        return True
    text = str(exc).lower()
    return (
        "429" in text
        or "rate limit" in text
        or "rate-limit" in text
        or "too many requests" in text
    )


def _has_output_payload(delta: BrainDelta) -> bool:
    """True once *delta* carries user-visible text or tool calls."""
    return bool(getattr(delta, "content", None) or getattr(delta, "tool_calls", None))


def _read_openrouter_brain_settings() -> tuple[bool, tuple[str, ...]]:
    """Read ZDR and fallback settings from ``[brain]`` config defensively."""
    try:
        loaded = cfg.load_config()
        brain_cfg = loaded.brain
        zdr = bool(brain_cfg.openrouter_zero_data_retention)
        raw_fallbacks = brain_cfg.openrouter_fallback_models
        fallbacks = tuple(
            m.strip() for m in raw_fallbacks if isinstance(m, str) and m.strip()
        )
        return zdr, fallbacks
    except Exception:  # noqa: BLE001 — isolated callers without config use safe defaults
        log.debug("openrouter: failed to read brain settings; using defaults", exc_info=True)
        return False, ()


def _build_extra_body(
    req: BrainRequest,
    *,
    zero_data_retention: bool,
    include_reasoning: bool = True,
) -> dict[str, Any] | None:
    """Construct OpenRouter ``extra_body`` merging reasoning opt-out and ZDR policy."""
    body: dict[str, Any] = {}
    if include_reasoning and getattr(req, "reasoning_effort", None) == "none":
        # OpenRouter's unified ``reasoning`` parameter: ask the gateway to
        # disable internal reasoning for this call. Gatewayed
        # thinking-by-default models (e.g. google/gemini-*-flash) otherwise
        # spend seconds of thought on every tool-loop round — the exact
        # latency the caller opted out of with ``reasoning_effort="none"``.
        body["reasoning"] = {"enabled": False}
    if zero_data_retention:
        # OpenRouter Zero-Data-Retention routing: forbid upstream provider
        # logging/training on prompt and completion payloads.
        body["provider"] = {"data_collection": "deny"}
    return body or None


def _eligible_fallback_models(
    current_model: str,
    configured_fallbacks: Sequence[str],
) -> list[str]:
    """Return ordered fallback models eligible after a 429 on *current_model*.

    Never silently upgrades a ``:free`` model to a paid model.
    """
    current = current_model.strip()
    free_only = _is_free_model(current)
    raw_candidates = (
        list(configured_fallbacks)
        if configured_fallbacks
        else (list(DEFAULT_FREE_FALLBACK_MODELS) if free_only else [])
    )
    out: list[str] = []
    seen = {current}
    for candidate in raw_candidates:
        cleaned = candidate.strip()
        if not cleaned or cleaned in seen:
            continue
        if free_only and not _is_free_model(cleaned):
            log.warning(
                "OpenRouter: skipping paid fallback %s while active model %s is :free",
                cleaned,
                current,
            )
            continue
        seen.add(cleaned)
        out.append(cleaned)
    return out


class OpenRouterBrain:
    name: str = "openrouter"
    context_window: int = 200_000
    # Class-attr DEFAULTS (capable). The instance overrides them per SELECTED model
    # in __init__ — OpenRouter gateways ~325 models and a text-only or non-tool
    # model must not be sent screenshots / a tools payload (the provider 400s).
    supports_tools: bool = True
    supports_vision: bool = True

    def __init__(
        self,
        model: str | None = None,
        *,
        zero_data_retention: bool | None = None,
        fallback_models: Sequence[str] | None = None,
    ) -> None:
        self._model = model or DEFAULT_MODEL
        self._client: Any = None
        self._zero_data_retention_override = zero_data_retention
        self._fallback_models_override = (
            tuple(m.strip() for m in fallback_models if isinstance(m, str) and m.strip())
            if fallback_models is not None
            else None
        )
        # H4/H5: resolve per-model vision/tool capability from the cached catalog.
        # Default to capable when unknown (no cache yet / field absent) → no
        # regression; the CU planner gates on supports_vision and the brain manager
        # on can_call_tools(), so an honest False makes them delegate/skip instead
        # of erroring on an incapable model the user picked.
        try:
            from dodaios.brain.model_catalog import model_capabilities

            caps = model_capabilities("openrouter", self._model)
            self.supports_vision = True if caps["vision"] is None else bool(caps["vision"])
            self.supports_tools = True if caps["tools"] is None else bool(caps["tools"])
        except Exception:  # broad-except: capability probe must never break construction
            log.debug("__init__: capability probe must never break construction", exc_info=True)
            self.supports_vision = True
            self.supports_tools = True

    def can_call_tools(self) -> bool:
        """Runtime tool-capability for the SELECTED model (H5)."""
        return self.supports_tools

    def _resolve_runtime_settings(self) -> tuple[bool, tuple[str, ...]]:
        if (
            self._zero_data_retention_override is not None
            and self._fallback_models_override is not None
        ):
            return self._zero_data_retention_override, self._fallback_models_override
        cfg_zdr, cfg_fallbacks = _read_openrouter_brain_settings()
        zdr = (
            cfg_zdr
            if self._zero_data_retention_override is None
            else bool(self._zero_data_retention_override)
        )
        fallbacks = (
            cfg_fallbacks
            if self._fallback_models_override is None
            else self._fallback_models_override
        )
        return zdr, fallbacks

    def _ensure_client(self) -> Any:
        if self._client is None:
            ep = cfg.resolve_provider_endpoint("openrouter", vendor_default_base_url=BASE_URL)
            if not ep.credential:
                raise RuntimeError("No OpenRouter API key found (openrouter_api_key).")
            from openai import AsyncOpenAI
            self._client = AsyncOpenAI(
                api_key=ep.credential,
                base_url=ep.base_url,
                timeout=CLIENT_TIMEOUT,
                default_headers={
                    "HTTP-Referer": "https://github.com/Dodaios/Dodaios",
                    "X-Title": "Dodaios",
                },
            )
        return self._client

    async def _stream_for_model(
        self,
        client: Any,
        model: str,
        req: BrainRequest,
        *,
        zero_data_retention: bool,
    ) -> AsyncIterator[BrainDelta]:
        extra_body = _build_extra_body(
            req,
            zero_data_retention=zero_data_retention,
            include_reasoning=True,
        )
        has_reasoning_hint = bool(extra_body and "reasoning" in extra_body)
        if extra_body is None:
            async for delta in stream_complete(
                client, model, req, supports_vision=self.supports_vision
            ):
                yield delta
            return

        stream = stream_complete(
            client,
            model,
            req,
            extra_body=extra_body,
            supports_vision=self.supports_vision,
        )
        try:
            first = await anext(stream)
        except StopAsyncIteration:
            return
        except Exception as exc:  # broad-except: inspect, fall back, or re-raise
            # Fail open: a latency hint must never brick a turn. If the model
            # (or an exotic upstream) rejects the reasoning parameter itself,
            # retry once without it while keeping ZDR policy intact; unrelated
            # errors propagate unchanged.
            if not has_reasoning_hint or "reasoning" not in str(exc).lower():
                raise
            retry_extra = _build_extra_body(
                req,
                zero_data_retention=zero_data_retention,
                include_reasoning=False,
            )
            retry_req = replace(req, reasoning_effort=None)
            retry_kwargs: dict[str, Any] = {"supports_vision": self.supports_vision}
            if retry_extra is not None:
                retry_kwargs["extra_body"] = retry_extra
            async for delta in stream_complete(client, model, retry_req, **retry_kwargs):
                yield delta
            return

        yield first
        async for delta in stream:
            yield delta

    async def complete(self, req: BrainRequest) -> AsyncIterator[BrainDelta]:
        client = self._client
        if client is None:
            # First use imports the SDK — seconds on a cold disk, and never on
            # the event loop (BUG-189; see claude_api.py for the measurement).
            client = await asyncio.to_thread(self._ensure_client)

        zdr, configured_fallbacks = self._resolve_runtime_settings()
        candidates = [self._model, *_eligible_fallback_models(self._model, configured_fallbacks)]

        for index, model in enumerate(candidates):
            yielded_payload = False
            try:
                async for delta in self._stream_for_model(
                    client, model, req, zero_data_retention=zdr
                ):
                    if _has_output_payload(delta):
                        yielded_payload = True
                    yield delta
                return
            except Exception as exc:  # broad-except: retry next model only on pre-output 429
                has_next = index + 1 < len(candidates)
                if yielded_payload or not has_next or not _is_rate_limit_error(exc):
                    raise
                next_model = candidates[index + 1]
                log.warning(
                    "OpenRouter model %s hit rate limit (429) before output; falling back to %s",
                    model,
                    next_model,
                )

    def estimate_cost(self, req: BrainRequest) -> float:
        # OpenRouter costs are model-dependent. Conservative dummy estimator.
        in_tokens = sum(len(str(m.content)) for m in req.messages) // 4
        return (in_tokens * 10 + req.max_tokens * 30) / 1_000_000
